"""Coordinate PDF extraction, chunk persistence, embeddings, and vector indexing."""

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import hmac
import logging

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai_services.embeddings import EmbeddingService
from app.ai_services.vector_store import VectorStoreService
from app.models.entities import Chunk, Document
from app.services.chunking import TextChunk, chunk_extracted_pages
from app.services.pdf_extractor import extract_pdf_pages


logger = logging.getLogger(__name__)
DEFAULT_EMBEDDING_BATCH_SIZE = 32


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Counts produced by one successful document ingestion attempt."""

    document_id: str
    chunks_indexed: int
    pages_extracted: int
    characters_extracted: int


class DocumentAlreadyProcessingError(RuntimeError):
    """Raised when another ingestion attempt currently owns the document."""


class DocumentHashMismatchError(ValueError):
    """Raised when supplied PDF bytes do not match the document record."""


class DocumentIngestionService:
    """Build and index document chunks while keeping canonical text in SQLite."""

    def __init__(
        self,
        *,
        embedding_service: EmbeddingService | None = None,
        vector_store: VectorStoreService | None = None,
        extractor: Callable = extract_pdf_pages,
        chunker: Callable = chunk_extracted_pages,
        embedding_batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    ) -> None:
        if isinstance(embedding_batch_size, bool) or not isinstance(embedding_batch_size, int):
            raise TypeError("embedding_batch_size must be an integer")
        if embedding_batch_size < 1:
            raise ValueError("embedding_batch_size must be at least 1")
        self.embedding_service = embedding_service if embedding_service is not None else EmbeddingService()
        self.vector_store = vector_store if vector_store is not None else VectorStoreService()
        self.extractor = extractor
        self.chunker = chunker
        self.embedding_batch_size = embedding_batch_size

    def ingest_document(
        self,
        db: Session,
        document_id: str,
        pdf_bytes: bytes,
        *,
        max_pages: int,
    ) -> IngestionResult:
        """Extract and index a document, allowing a failed attempt to be retried.

        Chunk rows are committed before vector-index writes, so SQLite remains the
        source of truth. Repeating the same ingestion updates deterministic
        vector IDs through idempotent upserts instead of creating duplicate vectors.
        """
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("document_id must be a non-empty string")
        if not isinstance(pdf_bytes, bytes) or not pdf_bytes:
            raise ValueError("pdf_bytes must be non-empty bytes")
        if isinstance(max_pages, bool) or not isinstance(max_pages, int):
            raise TypeError("max_pages must be an integer")
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")

        document = db.get(Document, document_id)
        if document is None:
            raise LookupError(f"Document {document_id!r} was not found")
        supplied_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
        if not hmac.compare_digest(supplied_sha256, document.sha256):
            raise DocumentHashMismatchError("PDF content does not match the stored document hash")

        claim = db.execute(
            update(Document)
            .where(
                Document.id == document_id,
                Document.status.in_(("queued", "failed", "ready")),
            )
            .values(status="processing", error_message=None)
        )
        if claim.rowcount != 1:
            db.rollback()
            current_status = db.scalar(
                select(Document.status).where(Document.id == document_id)
            )
            if current_status is None:
                raise LookupError(f"Document {document_id!r} was not found")
            if current_status == "processing":
                raise DocumentAlreadyProcessingError(
                    f"Document {document_id!r} is already being processed"
                )
            if current_status == "deleting":
                raise ValueError("A document being deleted cannot be ingested")
            raise RuntimeError(
                f"Document {document_id!r} cannot be claimed from status {current_status!r}"
            )
        db.commit()

        try:
            document = db.get(Document, document_id)
            if document is None:
                raise LookupError(f"Document {document_id!r} disappeared after being claimed")
            pages = self.extractor(pdf_bytes, max_pages)
            if not pages:
                raise ValueError("PDF extraction produced no text pages")

            text_chunks: list[TextChunk] = self.chunker(document.id, pages)
            if not text_chunks:
                raise ValueError("PDF text did not produce any chunks")

            embeddings: list[list[float]] = []
            for start in range(0, len(text_chunks), self.embedding_batch_size):
                batch = text_chunks[start : start + self.embedding_batch_size]
                batch_vectors = self.embedding_service.embed_texts([chunk.text for chunk in batch])
                if len(batch_vectors) != len(batch):
                    raise RuntimeError("Embedding service returned a different number of vectors than chunks")
                embeddings.extend(batch_vectors)

            existing_chunks = db.scalars(
                select(Chunk).where(Chunk.document_id == document.id)
            ).all()
            existing_by_index: dict[int, Chunk] = {}
            for existing in existing_chunks:
                if existing.chunk_index in existing_by_index:
                    raise RuntimeError(
                        f"Document {document.id!r} has duplicate chunk index {existing.chunk_index}"
                    )
                existing_by_index[existing.chunk_index] = existing

            vector_ids: list[str] = []
            metadatas: list[dict[str, str | int]] = []
            for text_chunk in text_chunks:
                vector_id = self._stable_vector_id(document.id, text_chunk.chunk_index)
                vector_ids.append(vector_id)
                metadatas.append(
                    {
                        "course_id": document.course_id,
                        "document_id": document.id,
                        "chunk_index": text_chunk.chunk_index,
                        "page_start": text_chunk.page_start,
                        "page_end": text_chunk.page_end,
                    }
                )
                row = existing_by_index.get(text_chunk.chunk_index)
                if row is None:
                    row = Chunk(document_id=document.id, chunk_index=text_chunk.chunk_index)
                    db.add(row)
                    existing_by_index[text_chunk.chunk_index] = row
                row.page_start = text_chunk.page_start
                row.page_end = text_chunk.page_end
                row.text = text_chunk.text
                row.token_count = text_chunk.word_count
                row.vector_id = vector_id

            obsolete_chunks = [
                row for index, row in existing_by_index.items()
                if index >= len(text_chunks)
            ]
            obsolete_vector_ids = []
            for row in obsolete_chunks:
                if not row.vector_id:
                    continue
                expected_id = self._stable_vector_id(document.id, row.chunk_index)
                if row.vector_id == expected_id:
                    obsolete_vector_ids.append(expected_id)
                else:
                    # A stale row may contain a foreign or corrupted pointer.
                    # Leave that vector untouched rather than risk cross-document deletion.
                    logger.warning(
                        "Skipping stale vector cleanup for document %s chunk %s: "
                        "stored vector ID does not match its deterministic ID",
                        document.id,
                        row.chunk_index,
                    )

            # Persist source text and stable IDs first. If vector indexing fails, the
            # failed document can be retried from the same authoritative rows.
            db.commit()

            indexed = self.vector_store.add_chunks(vector_ids, embeddings, metadatas)
            if indexed != len(text_chunks):
                raise RuntimeError("Vector store did not index every document chunk")
            if obsolete_vector_ids:
                self.vector_store.delete_chunks(obsolete_vector_ids)

            for row in obsolete_chunks:
                db.delete(row)
            document.status = "ready"
            document.error_message = None
            db.commit()
            return IngestionResult(
                document_id=document.id,
                chunks_indexed=indexed,
                pages_extracted=len(pages),
                characters_extracted=sum(len(text) for _, text in pages),
            )
        except Exception as exc:
            db.rollback()
            try:
                db.execute(
                    update(Document)
                    .where(
                        Document.id == document_id,
                        Document.status == "processing",
                    )
                    .values(status="failed", error_message=str(exc))
                )
                db.commit()
            except Exception:
                db.rollback()
                logger.exception("Could not record ingestion failure for document %s", document_id)
            raise

    @staticmethod
    def _stable_vector_id(document_id: str, chunk_index: int) -> str:
        """Return a deterministic ID for a document chunk slot."""
        digest = hashlib.sha256(f"{document_id}:{chunk_index}".encode("utf-8")).hexdigest()
        return f"chunk-{digest}"
