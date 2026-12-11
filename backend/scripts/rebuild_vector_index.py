"""Rebuild the local vector index from ready canonical SQLite chunks."""

from sqlalchemy import select

from app.ai_services.embeddings import EmbeddingService
from app.ai_services.vector_store import VectorStoreService
from app.database.session import SessionLocal
from app.models.entities import Chunk, Document
from app.services.ingestion import DEFAULT_EMBEDDING_BATCH_SIZE, DocumentIngestionService


def main() -> int:
    db = SessionLocal()
    try:
        vector_store = VectorStoreService()
        embedding_service = EmbeddingService()
        statement = (
            select(Chunk, Document)
            .join(Document, Chunk.document_id == Document.id)
            .where(Document.status == "ready")
            .order_by(Document.id, Chunk.chunk_index)
            .execution_options(yield_per=DEFAULT_EMBEDDING_BATCH_SIZE)
        )

        indexed = 0
        result = db.execute(statement)
        while rows := result.fetchmany(DEFAULT_EMBEDDING_BATCH_SIZE):
            ids = []
            texts = []
            metadatas = []
            for chunk, document in rows:
                if chunk.page_start is None or chunk.page_end is None:
                    raise ValueError(f"Ready chunk {chunk.id!r} has no page range")
                ids.append(DocumentIngestionService._stable_vector_id(document.id, chunk.chunk_index))
                texts.append(chunk.text)
                metadatas.append(
                    {
                        "course_id": document.course_id,
                        "document_id": document.id,
                        "chunk_index": chunk.chunk_index,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                    }
                )
            vectors = embedding_service.embed_texts(texts)
            indexed += vector_store.add_chunks(ids, vectors, metadatas)
        result.close()

        canonical_id_statement = (
            select(Chunk.document_id, Chunk.chunk_index)
            .join(Document, Chunk.document_id == Document.id)
            .where(Document.status == "ready")
            .order_by(Document.id, Chunk.chunk_index)
            .execution_options(yield_per=DEFAULT_EMBEDDING_BATCH_SIZE)
        )
        canonical_ids = (
            DocumentIngestionService._stable_vector_id(document_id, chunk_index)
            for document_id, chunk_index in db.execute(canonical_id_statement)
        )
        removed = vector_store.reconcile_ids(canonical_ids)
        print(f"Vector index rebuilt: {indexed} vectors indexed; {removed} stale vectors removed.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
