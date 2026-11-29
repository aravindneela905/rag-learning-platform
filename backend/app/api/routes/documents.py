"""Course PDF uploads and access-controlled extracted text."""

import hashlib
import logging
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.database.session import get_db
from app.models.entities import Chunk, Course, Document, Enrollment, User, new_id
from app.schemas.documents import (
    DocumentUploadRead,
    ExtractedDocumentTextRead,
    ExtractedPageRead,
)
from app.services.pdf_extractor import PdfExtractionError, extract_pdf_pages


router = APIRouter(tags=["documents"])
logger = logging.getLogger(__name__)
DatabaseSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.post(
    "/courses/{course_id}/documents",
    response_model=DocumentUploadRead,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a PDF to a teacher-owned course",
)
def upload_course_pdf(
    course_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
    file: Annotated[UploadFile, File(description="A text-based PDF document")],
) -> DocumentUploadRead:
    if current_user.role != "teacher":
        raise HTTPException(status_code=403, detail="Only teachers can upload course documents")

    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")

    original_name = _safe_original_name(file.filename)
    if Path(original_name).suffix.lower() != ".pdf":
        raise HTTPException(status_code=415, detail="Only PDF files are accepted")

    max_bytes = settings.max_pdf_size_mb * 1024 * 1024
    pdf_bytes = file.file.read(max_bytes + 1)
    file.file.close()
    if len(pdf_bytes) > max_bytes:
        raise HTTPException(status_code=413, detail=f"PDF exceeds the {settings.max_pdf_size_mb} MB limit")
    if b"%PDF-" not in pdf_bytes[:1024]:
        raise HTTPException(status_code=415, detail="The uploaded file does not have a valid PDF signature")

    try:
        extracted_pages = extract_pdf_pages(pdf_bytes, settings.max_pdf_pages)
    except PdfExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    document_id = new_id()
    storage_path = settings.upload_dir / document_id[:2] / f"{document_id}.pdf"
    document = Document(
        id=document_id,
        course_id=course_id,
        uploaded_by=current_user.id,
        original_name=original_name,
        stored_path=str(storage_path),
        sha256=hashlib.sha256(pdf_bytes).hexdigest(),
        status="ready",
    )

    try:
        storage_path.parent.mkdir(parents=True, exist_ok=True)
        storage_path.write_bytes(pdf_bytes)
        db.add(document)
        for chunk_index, (page_number, text) in enumerate(extracted_pages):
            db.add(
                Chunk(
                    document_id=document_id,
                    chunk_index=chunk_index,
                    page_start=page_number,
                    page_end=page_number,
                    text=text,
                )
            )
        db.commit()
    except Exception as exc:
        db.rollback()
        try:
            storage_path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not clean up failed PDF upload %s", document_id)
        logger.exception("Could not persist PDF upload %s", document_id)
        raise HTTPException(status_code=500, detail="The document could not be saved") from exc

    return DocumentUploadRead(
        id=document.id,
        course_id=document.course_id,
        original_name=document.original_name,
        status=document.status,
        pages_extracted=len(extracted_pages),
        characters_extracted=sum(len(text) for _, text in extracted_pages),
        created_at=document.created_at,
    )


@router.get(
    "/documents/{document_id}/text",
    response_model=ExtractedDocumentTextRead,
    summary="Read extracted PDF text for an accessible course",
)
def read_extracted_text(
    document_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> ExtractedDocumentTextRead:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.status != "ready":
        raise HTTPException(status_code=409, detail="Document text is not ready")

    course = db.get(Course, document.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if course.teacher_id != current_user.id:
        is_enrolled = db.scalar(
            select(Enrollment.id).where(
                Enrollment.course_id == course.id,
                Enrollment.student_id == current_user.id,
            )
        )
        if not is_enrolled:
            raise HTTPException(status_code=403, detail="You do not have access to this course")

    chunks = db.scalars(
        select(Chunk)
        .where(Chunk.document_id == document.id)
        .order_by(Chunk.chunk_index)
    ).all()
    return ExtractedDocumentTextRead(
        document_id=document.id,
        original_name=document.original_name,
        pages=[
            ExtractedPageRead(page_number=chunk.page_start, text=chunk.text)
            for chunk in chunks
            if chunk.page_start is not None
        ],
    )


def _safe_original_name(filename: str | None) -> str:
    """Keep a display name only; never use a client-provided name as a path."""
    normalized = (filename or "document.pdf").replace("\\", "/")
    name = normalized.rsplit("/", maxsplit=1)[-1].strip()
    if not name or name in {".", ".."}:
        name = "document.pdf"
    name = "".join(character for character in name if character.isprintable())
    if not name:
        name = "document.pdf"
    return name[:255]
