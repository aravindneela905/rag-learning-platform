"""Semantic passage retrieval with SQLite-backed canonical text."""

from dataclasses import dataclass
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_services.embeddings import EmbeddingService
from app.ai_services.vector_store import VectorStoreService
from app.models.entities import Chunk, Document


@dataclass(frozen=True, slots=True)
class RetrievedPassage:
    chunk_id: str
    document_id: str
    text: str
    page_start: int
    page_end: int
    distance: float
    metadata: dict[str, Any]


class PassageRetrievalService:
    """Embed a query, search the vector index, then load authorized text in SQLite."""

    def __init__(
        self,
        *,
        embedding_service: EmbeddingService | None = None,
        vector_store: VectorStoreService | None = None,
    ) -> None:
        self.embedding_service = embedding_service if embedding_service is not None else EmbeddingService()
        self.vector_store = vector_store if vector_store is not None else VectorStoreService()

    def search_course(
        self,
        db: Session,
        query: str,
        *,
        course_id: str,
        limit: int = 5,
        document_ids: Sequence[str] | None = None,
    ) -> list[RetrievedPassage]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must not be empty or whitespace-only")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        clean_document_ids = None
        if document_ids is not None:
            if isinstance(document_ids, (str, bytes)) or not isinstance(document_ids, Sequence):
                raise TypeError("document_ids must be a sequence of strings")
            clean_document_ids = []
            for index, document_id in enumerate(document_ids):
                if not isinstance(document_id, str) or not document_id.strip():
                    raise ValueError(f"document_ids[{index}] must be a non-empty string")
                clean_document_ids.append(document_id.strip())
            if not clean_document_ids:
                return []
            if len(clean_document_ids) != len(set(clean_document_ids)):
                raise ValueError("document_ids must not contain duplicates")

        query_embedding = self.embedding_service.embed_text(query.strip())
        matches = self.vector_store.search(
            query_embedding,
            course_id=course_id,
            document_ids=clean_document_ids,
            n_results=limit,
        )
        if not matches:
            return []

        ids = list(dict.fromkeys(match.id for match in matches))
        chunk_filters = [
            Chunk.vector_id.in_(ids),
            Document.course_id == course_id,
            Document.status == "ready",
        ]
        if clean_document_ids is not None:
            chunk_filters.append(Document.id.in_(clean_document_ids))
        rows = db.execute(
            select(Chunk, Document)
            .join(Document, Chunk.document_id == Document.id)
            .where(*chunk_filters)
        ).all()
        chunks_by_vector_id = {chunk.vector_id: (chunk, document) for chunk, document in rows}

        results = []
        returned_ids: set[str] = set()
        for match in matches:
            if match.id in returned_ids:
                continue
            stored = chunks_by_vector_id.get(match.id)
            if stored is None:
                continue
            chunk, document = stored
            # Index metadata is only a locator/filter hint; SQLite owns identity
            # and content, so reject stale or mismatched metadata before returning.
            if not isinstance(match.metadata, Mapping):
                continue
            if match.metadata.get("document_id") != document.id:
                continue
            if clean_document_ids is not None and document.id not in clean_document_ids:
                continue
            if match.metadata.get("course_id") != document.course_id:
                continue
            if type(match.metadata.get("chunk_index")) is not int:
                continue
            if match.metadata["chunk_index"] != chunk.chunk_index:
                continue
            if chunk.page_start is None or chunk.page_end is None:
                continue
            if chunk.page_end < chunk.page_start:
                continue
            if type(match.metadata.get("page_start")) is not int:
                continue
            if type(match.metadata.get("page_end")) is not int:
                continue
            if match.metadata["page_start"] != chunk.page_start:
                continue
            if match.metadata["page_end"] != chunk.page_end:
                continue
            returned_ids.add(match.id)
            results.append(
                RetrievedPassage(
                    chunk_id=chunk.id,
                    document_id=document.id,
                    text=chunk.text,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    distance=match.distance,
                    metadata={
                        "course_id": document.course_id,
                        "document_id": document.id,
                        "chunk_index": chunk.chunk_index,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                    },
                )
            )
        return results
