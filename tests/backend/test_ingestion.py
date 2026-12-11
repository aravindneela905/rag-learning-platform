"""Focused tests for SQLite-backed document ingestion and vector indexing."""

from collections import OrderedDict
import hashlib

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.entities import Chunk, Course, Document, User
from app.services.ingestion import DocumentAlreadyProcessingError, DocumentIngestionService


class FakeEmbeddingService:
    def __init__(self):
        self.calls = []

    def embed_texts(self, texts):
        self.calls.append(list(texts))
        return [[float(len(text)), 1.0] for text in texts]


class FakeVectorStore:
    def __init__(self, *, fail_adds=0):
        self.records = OrderedDict()
        self.add_calls = []
        self.delete_calls = []
        self.fail_adds = fail_adds

    def add_chunks(self, ids, embeddings, metadatas):
        self.add_calls.append((list(ids), [list(vector) for vector in embeddings], [dict(m) for m in metadatas]))
        if self.fail_adds:
            self.fail_adds -= 1
            raise RuntimeError("simulated vector-index failure")
        for vector_id, vector, metadata in zip(ids, embeddings, metadatas, strict=True):
            self.records[vector_id] = (list(vector), dict(metadata))
        return len(ids)

    def delete_chunks(self, ids):
        self.delete_calls.append(list(ids))
        for vector_id in ids:
            self.records.pop(vector_id, None)
        return len(ids)


@pytest.fixture
def document_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    testing_sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with testing_sessions() as db:
        teacher = User(email="teacher@ingestion.test", password_hash="unused", role="teacher")
        db.add(teacher)
        db.flush()
        course = Course(title="Ingestion course", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        document = Document(
            course_id=course.id,
            uploaded_by=teacher.id,
            original_name="lesson.pdf",
            stored_path="unused.pdf",
            sha256=hashlib.sha256(b"pdf bytes").hexdigest(),
            status="queued",
        )
        db.add(document)
        db.commit()
        yield db, document.id, course.id
    engine.dispose()


def test_success_persists_text_and_indexes_metadata_in_batches(document_db):
    db, document_id, course_id = document_db
    embeddings = FakeEmbeddingService()
    vectors = FakeVectorStore()
    service = DocumentIngestionService(
        embedding_service=embeddings,
        vector_store=vectors,
        extractor=lambda _data, _limit: pages,
        embedding_batch_size=2,
    )
    pages = [(number, f"lesson text for page {number}") for number in range(1, 6)]

    result = service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    chunks = db.scalars(
        select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.chunk_index)
    ).all()
    document = db.get(Document, document_id)
    assert result.document_id == document_id
    assert result.chunks_indexed == 5
    assert document.status == "ready"
    assert [chunk.text for chunk in chunks] == [text for _, text in pages]
    assert [(chunk.page_start, chunk.page_end) for chunk in chunks] == [(n, n) for n in range(1, 6)]
    assert [len(batch) for batch in embeddings.calls] == [2, 2, 1]
    assert [len(call[0]) for call in vectors.add_calls] == [5]
    ids, _, metadatas = vectors.add_calls[0]
    assert [chunk.vector_id for chunk in chunks] == ids
    assert all(metadata["course_id"] == course_id for metadata in metadatas)
    assert all(metadata["document_id"] == document_id for metadata in metadatas)
    assert all("text" not in metadata for metadata in metadatas)
    assert all("text" not in metadata for _, metadata in vectors.records.values())


def test_retry_reuses_ids_and_upserts_instead_of_duplicating(document_db):
    db, document_id, _ = document_db
    embeddings = FakeEmbeddingService()
    vectors = FakeVectorStore()
    service = DocumentIngestionService(embedding_service=embeddings, vector_store=vectors)
    extract = lambda _data, _limit: [(1, "a stable passage")]
    service.extractor = extract

    first = service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)
    first_ids = list(vectors.records)
    second = service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert first.chunks_indexed == second.chunks_indexed == 1
    assert vectors.add_calls[0][0] == vectors.add_calls[1][0] == first_ids
    assert list(vectors.records) == first_ids
    assert len(db.scalars(select(Chunk).where(Chunk.document_id == document_id)).all()) == 1


def test_vector_index_failure_leaves_retryable_failed_document_and_retry_succeeds(document_db):
    db, document_id, _ = document_db
    vectors = FakeVectorStore(fail_adds=1)
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(),
        vector_store=vectors,
        extractor=lambda _data, _limit: [(1, "retry this passage")],
    )

    with pytest.raises(RuntimeError, match="simulated vector-index failure"):
        service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)
    saved_chunk = db.scalar(select(Chunk).where(Chunk.document_id == document_id))
    failed_document = db.get(Document, document_id)
    assert saved_chunk is not None
    assert saved_chunk.text == "retry this passage"
    assert failed_document.status == "failed"

    service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert db.get(Document, document_id).status == "ready"
    assert list(vectors.records) == [saved_chunk.vector_id]
    assert vectors.add_calls[0][0] == vectors.add_calls[1][0]


@pytest.mark.parametrize("pages", [[], [(1, "  ")]])
def test_empty_extraction_or_chunking_marks_document_failed(document_db, pages):
    db, document_id, _ = document_db
    vectors = FakeVectorStore()
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(),
        vector_store=vectors,
        extractor=lambda _data, _limit: pages,
    )

    with pytest.raises(ValueError):
        service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert db.get(Document, document_id).status == "failed"
    assert vectors.add_calls == []


def test_invalid_inputs_do_not_start_processing(document_db):
    db, document_id, _ = document_db
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(), vector_store=FakeVectorStore()
    )

    with pytest.raises(ValueError, match="pdf_bytes"):
        service.ingest_document(db, document_id, b"", max_pages=10)

    assert db.get(Document, document_id).status == "queued"


def test_matching_pdf_hash_allows_ingestion(document_db):
    db, document_id, _ = document_db
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(),
        extractor=lambda _data, _limit: [(1, "hash verified passage")],
    )

    result = service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert result.chunks_indexed == 1
    assert db.get(Document, document_id).status == "ready"


def test_mismatching_pdf_hash_is_rejected_without_claiming_document(document_db):
    db, document_id, _ = document_db
    vectors = FakeVectorStore()
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(), vector_store=vectors
    )

    with pytest.raises(ValueError, match="does not match"):
        service.ingest_document(db, document_id, b"different pdf", max_pages=10)

    assert db.get(Document, document_id).status == "queued"
    assert vectors.add_calls == []


def test_competing_attempt_is_rejected_after_first_attempt_claims_document(document_db):
    db, document_id, _ = document_db
    vectors = FakeVectorStore()
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(),
        vector_store=vectors,
        extractor=lambda _data, _limit: [(1, "one valid passage")],
    )
    competing_errors = []

    def attempt_competitor(_data, _limit):
        with pytest.raises(DocumentAlreadyProcessingError) as error:
            service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)
        competing_errors.append(error.value)
        return [(1, "one valid passage")]

    service.extractor = attempt_competitor
    result = service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert result.chunks_indexed == 1
    assert len(competing_errors) == 1
    assert len(vectors.add_calls) == 1
    assert db.get(Document, document_id).status == "ready"


def test_cleanup_skips_a_vector_id_owned_by_another_document(document_db):
    db, document_id, course_id = document_db
    other_document = Document(
        course_id=course_id,
        uploaded_by=db.scalar(select(User.id)),
        original_name="other.pdf",
        stored_path="unused-other.pdf",
        sha256=hashlib.sha256(b"other pdf").hexdigest(),
        status="ready",
    )
    db.add(other_document)
    db.flush()

    foreign_vector_id = DocumentIngestionService._stable_vector_id(other_document.id, 1)
    own_stale_vector_id = DocumentIngestionService._stable_vector_id(document_id, 2)
    db.add_all(
        [
            Chunk(
                document_id=document_id,
                chunk_index=1,
                text="corrupt foreign pointer",
                vector_id=foreign_vector_id,
            ),
            Chunk(
                document_id=document_id,
                chunk_index=2,
                text="own stale chunk",
                vector_id=own_stale_vector_id,
            ),
        ]
    )
    db.commit()

    vectors = FakeVectorStore()
    vectors.records[foreign_vector_id] = ([0.0, 1.0], {"document_id": other_document.id})
    vectors.records[own_stale_vector_id] = ([1.0, 0.0], {"document_id": document_id})
    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(),
        vector_store=vectors,
        extractor=lambda _data, _limit: [(1, "replacement passage")],
    )

    service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert vectors.delete_calls == [[own_stale_vector_id]]
    assert foreign_vector_id in vectors.records
    assert own_stale_vector_id not in vectors.records


def test_failure_does_not_overwrite_ready_status(document_db):
    db, document_id, _ = document_db

    class ReadyThenFailVectorStore(FakeVectorStore):
        def add_chunks(self, ids, embeddings, metadatas):
            document = db.get(Document, document_id)
            document.status = "ready"
            db.commit()
            raise RuntimeError("late failure")

    service = DocumentIngestionService(
        embedding_service=FakeEmbeddingService(),
        vector_store=ReadyThenFailVectorStore(),
        extractor=lambda _data, _limit: [(1, "a passage")],
    )

    with pytest.raises(RuntimeError, match="late failure"):
        service.ingest_document(db, document_id, b"pdf bytes", max_pages=10)

    assert db.get(Document, document_id).status == "ready"


def test_database_rejects_duplicate_chunk_positions(document_db):
    db, document_id, _ = document_db
    db.add_all(
        [
            Chunk(document_id=document_id, chunk_index=0, text="first"),
            Chunk(document_id=document_id, chunk_index=0, text="duplicate"),
        ]
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
