"""Course PDF uploads and access-controlled extracted text."""

import hashlib
import logging
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.database.session import get_db
from app.models.entities import Chunk, Course, Document, Enrollment, User, new_id
from app.schemas.documents import (
    CourseDocumentRead,
    DocumentUploadRead,
    ExtractedDocumentTextRead,
    ExtractedPageRead,
)
from app.schemas.search import PassageSearchRequest, PassageSearchResponse, PassageSearchResultRead
from app.ai_services.embeddings import EmbeddingModelLoadError
from app.services.ingestion import (
    DocumentAlreadyProcessingError,
    DocumentHashMismatchError,
    DocumentIngestionService,
)
from app.services.pdf_extractor import PdfExtractionError
from app.services.retrieval import PassageRetrievalService


router = APIRouter(tags=["documents"])
logger = logging.getLogger(__name__)
DatabaseSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@lru_cache(maxsize=1)
def get_ingestion_service() -> DocumentIngestionService:
    """Return the shared ingestion service; tests can override this dependency."""
    return DocumentIngestionService()


@lru_cache(maxsize=1)
def get_retrieval_service() -> PassageRetrievalService:
    """Return the shared retrieval service; tests can override this dependency."""
    return PassageRetrievalService()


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
    ingestion_service: Annotated[DocumentIngestionService, Depends(get_ingestion_service)],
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

    document_id = new_id()
    storage_path = settings.upload_dir / document_id[:2] / f"{document_id}.pdf"
    document = Document(
        id=document_id,
        course_id=course_id,
        uploaded_by=current_user.id,
        original_name=original_name,
        stored_path=str(storage_path),
        sha256=hashlib.sha256(pdf_bytes).hexdigest(),
        status="queued",
    )

    try:
        storage_path.parent.mkdir(parents=True, exist_ok=True)
        storage_path.write_bytes(pdf_bytes)
        db.add(document)
        db.commit()
    except Exception as exc:
        db.rollback()
        try:
            storage_path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not clean up failed PDF upload %s", document_id)
        logger.exception("Could not persist PDF upload %s", document_id)
        raise HTTPException(status_code=500, detail="The document could not be saved") from exc

    try:
        result = ingestion_service.ingest_document(
            db,
            document_id,
            pdf_bytes,
            max_pages=settings.max_pdf_pages,
        )
    except DocumentAlreadyProcessingError as exc:
        raise HTTPException(status_code=409, detail="This document is already being processed") from exc
    except DocumentHashMismatchError as exc:
        raise HTTPException(status_code=409, detail="The saved PDF failed its integrity check") from exc
    except PdfExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not ingest uploaded PDF %s", document_id)
        raise HTTPException(
            status_code=503,
            detail="The PDF was saved, but processing failed. Retry the document ingestion.",
        ) from exc

    return DocumentUploadRead(
        id=document.id,
        course_id=document.course_id,
        original_name=document.original_name,
        status="ready",
        pages_extracted=result.pages_extracted,
        characters_extracted=result.characters_extracted,
        created_at=document.created_at,
    )


@router.get(
    "/courses/{course_id}/documents",
    response_model=list[CourseDocumentRead],
    summary="List documents for a teacher-owned course",
)
def list_course_documents(
    course_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> list[CourseDocumentRead]:
    if current_user.role != "teacher":
        raise HTTPException(status_code=403, detail="Only teachers can list course documents")

    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")

    documents = db.scalars(
        select(Document)
        .where(Document.course_id == course.id)
        .order_by(Document.created_at.desc(), Document.id)
    ).all()
    return [
        CourseDocumentRead(
            id=document.id,
            course_id=document.course_id,
            original_name=document.original_name,
            status=document.status,
            created_at=document.created_at,
        )
        for document in documents
    ]


@router.delete(
    "/courses/{course_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a PDF from a teacher-owned course",
)
def delete_course_document(
    course_id: str,
    document_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
    ingestion_service: Annotated[DocumentIngestionService, Depends(get_ingestion_service)],
) -> Response:
    if current_user.role != "teacher":
        raise HTTPException(status_code=403, detail="Only teachers can delete course documents")

    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")

    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.course_id == course.id,
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.status == "processing":
        raise HTTPException(status_code=409, detail="Wait for document processing to finish before deleting")
    if document.status not in {"queued", "ready", "failed", "deleting"}:
        raise HTTPException(status_code=409, detail="Document cannot be deleted in its current state")

    try:
        storage_path = _managed_document_path(document.id, document.stored_path)
    except ValueError as exc:
        logger.error("Refusing unsafe stored path for document %s", document.id)
        raise HTTPException(status_code=409, detail="Document storage path is invalid; contact support") from exc

    # Commit the deleting state first. Retrieval ignores non-ready documents, and
    # a later retry can finish cleanup if vector, file, or final DB cleanup fails.
    try:
        claim = db.execute(
            update(Document)
            .where(
                Document.id == document.id,
                Document.course_id == course.id,
                Document.status.in_(("queued", "ready", "failed", "deleting")),
            )
            .values(status="deleting", error_message=None)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="Document state changed; refresh and retry")
        db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Could not start deletion for document %s", document.id)
        raise HTTPException(status_code=503, detail="Document deletion could not be started") from exc

    try:
        ingestion_service.vector_store.delete_document_chunks(
            document_id=document.id,
            course_id=course.id,
        )
        storage_path.unlink(missing_ok=True)

        db.execute(delete(Chunk).where(Chunk.document_id == document.id))
        db.execute(delete(Document).where(Document.id == document.id, Document.course_id == course.id))
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Document %s is marked for deletion; cleanup can be retried", document.id)
        raise HTTPException(
            status_code=503,
            detail="Document deletion is pending cleanup. Refresh and retry the deletion.",
        ) from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
    course = db.get(Course, document.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if course.teacher_id != current_user.id:
        is_enrolled = db.scalar(
            select(Enrollment.id).where(
                Enrollment.course_id == course.id,
                Enrollment.student_id == current_user.id,
                Enrollment.removed_at.is_(None),
            )
        )
        if not is_enrolled:
            raise HTTPException(status_code=403, detail="You do not have access to this course")

    if document.status == "failed":
        raise HTTPException(status_code=409, detail="Document processing failed; retry is required")
    if document.status != "ready":
        raise HTTPException(status_code=409, detail="Document processing is not complete")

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


@router.post(
    "/courses/{course_id}/search",
    response_model=PassageSearchResponse,
    summary="Search relevant passages in an accessible course",
)
def search_course_passages(
    course_id: str,
    body: PassageSearchRequest,
    current_user: CurrentUser,
    db: DatabaseSession,
    retrieval_service: Annotated[PassageRetrievalService, Depends(get_retrieval_service)],
) -> PassageSearchResponse:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        is_enrolled = db.scalar(
            select(Enrollment.id).where(
                Enrollment.course_id == course.id,
                Enrollment.student_id == current_user.id,
                Enrollment.removed_at.is_(None),
            )
        )
        if not is_enrolled:
            raise HTTPException(status_code=403, detail="You do not have access to this course")

    try:
        passages = retrieval_service.search_course(
            db,
            body.query,
            course_id=course.id,
            limit=body.limit,
        )
    except EmbeddingModelLoadError as exc:
        raise HTTPException(
            status_code=503,
            detail="Local embedding service is unavailable",
        ) from exc
    except Exception as exc:
        logger.exception("Could not search course %s", course.id)
        raise HTTPException(status_code=503, detail="Passage search is temporarily unavailable") from exc

    return PassageSearchResponse(
        course_id=course.id,
        results=[
            PassageSearchResultRead(
                chunk_id=passage.chunk_id,
                document_id=passage.document_id,
                text=passage.text,
                page_start=passage.page_start,
                page_end=passage.page_end,
                distance=passage.distance,
                metadata=passage.metadata,
            )
            for passage in passages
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


def _managed_document_path(document_id: str, stored_path: str) -> Path:
    """Resolve only the server-generated document path inside the upload root."""
    if not isinstance(document_id, str) or len(document_id) != 32 or not isinstance(stored_path, str):
        raise ValueError("invalid document ID")
    root = settings.upload_dir.resolve()
    expected_name = f"{document_id}.pdf"
    expected_parent = (root / document_id[:2]).resolve()
    try:
        expected_parent.relative_to(root)
    except ValueError as exc:
        raise ValueError("generated document directory is outside upload storage") from exc
    candidate = Path(stored_path)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.name != expected_name or candidate.parent.resolve() != expected_parent:
        raise ValueError("stored path does not match the generated document path")
    # Keep the final path component unresolved so unlink removes a symlink itself
    # instead of following it to another file.
    return expected_parent / expected_name
