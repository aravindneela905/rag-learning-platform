"""Tests that semantic results resolve to authorized canonical SQLite text."""

import hashlib

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai_services.vector_store import VectorSearchResult
from app.database.base import Base
from app.models.entities import Chunk, Course, Document, User
from app.services.retrieval import PassageRetrievalService


def valid_metadata(course_id, document_id):
    return {
        "course_id": course_id,
        "document_id": document_id,
        "chunk_index": 0,
        "page_start": 2,
        "page_end": 3,
    }


class FakeEmbeddingService:
    def __init__(self):
        self.queries = []

    def embed_text(self, query):
        self.queries.append(query)
        return [1.0, 0.0]


class FakeVectorStore:
    def __init__(self, results):
        self.results = results
        self.calls = []

    def search(self, vector, *, course_id, document_ids=None, n_results):
        self.calls.append((vector, course_id, document_ids, n_results))
        candidates = [
            result for result in self.results
            if result.metadata.get("course_id") == course_id
            and (document_ids is None or result.metadata.get("document_id") in document_ids)
        ]
        return candidates[:n_results]


@pytest.fixture
def retrieval_db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        teacher = User(email="retrieval-teacher@test", password_hash="unused", role="teacher")
        db.add(teacher)
        db.flush()
        course = Course(title="Search course", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        document = Document(
            course_id=course.id,
            uploaded_by=teacher.id,
            original_name="search.pdf",
            stored_path="unused.pdf",
            sha256=hashlib.sha256(b"pdf").hexdigest(),
            status="ready",
        )
        db.add(document)
        db.flush()
        chunk = Chunk(
            document_id=document.id,
            chunk_index=0,
            page_start=2,
            page_end=3,
            text="SQLite holds the canonical passage.",
            vector_id="vector-good",
        )
        db.add(chunk)
        db.commit()
        yield db, course.id, document.id, chunk.id
    engine.dispose()


def test_search_embeds_query_and_returns_sqlite_text_with_distance(retrieval_db):
    db, course_id, document_id, chunk_id = retrieval_db
    embedding = FakeEmbeddingService()
    vector = FakeVectorStore(
        [
            VectorSearchResult(
                "vector-good",
                0.125,
                {**valid_metadata(course_id, document_id), "text": "untrusted"},
            )
        ]
    )
    service = PassageRetrievalService(embedding_service=embedding, vector_store=vector)

    results = service.search_course(db, "  photosynthesis  ", course_id=course_id, limit=4)

    assert embedding.queries == ["photosynthesis"]
    assert vector.calls == [([1.0, 0.0], course_id, None, 4)]
    assert len(results) == 1
    assert results[0].chunk_id == chunk_id
    assert results[0].document_id == document_id
    assert results[0].text == "SQLite holds the canonical passage."
    assert (results[0].page_start, results[0].page_end) == (2, 3)
    assert results[0].distance == 0.125
    assert "text" not in results[0].metadata


@pytest.mark.parametrize("query", ["", "  "])
def test_empty_query_is_rejected_before_embedding(retrieval_db, query):
    db, course_id, _, _ = retrieval_db
    embedding = FakeEmbeddingService()
    service = PassageRetrievalService(
        embedding_service=embedding,
        vector_store=FakeVectorStore([]),
    )

    with pytest.raises(ValueError, match="query"):
        service.search_course(db, query, course_id=course_id)
    assert embedding.queries == []


def test_missing_or_not_ready_sqlite_chunk_is_omitted(retrieval_db):
    db, course_id, _, _ = retrieval_db
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(
            [VectorSearchResult("missing-vector", 0.1, {"course_id": course_id, "document_id": "gone"})]
        ),
    )

    assert service.search_course(db, "query", course_id=course_id) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("document_id", "foreign-document"),
        ("course_id", "foreign-course"),
        ("chunk_index", 9),
        ("page_start", 99),
        ("page_end", 100),
    ],
)
def test_metadata_inconsistent_with_sqlite_is_rejected(retrieval_db, field, value):
    db, course_id, document_id, _ = retrieval_db
    metadata = valid_metadata(course_id, document_id)
    metadata[field] = value
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore([VectorSearchResult("vector-good", 0.1, metadata)]),
    )

    assert service.search_course(db, "query", course_id=course_id) == []


@pytest.mark.parametrize("status", ["processing", "failed"])
def test_non_ready_document_status_is_excluded(retrieval_db, status):
    db, course_id, document_id, _ = retrieval_db
    db.get(Document, document_id).status = status
    db.commit()
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(
            [VectorSearchResult("vector-good", 0.1, valid_metadata(course_id, document_id))]
        ),
    )

    assert service.search_course(db, "query", course_id=course_id) == []


def test_selected_non_ready_document_is_excluded_from_canonical_results(retrieval_db):
    db, course_id, document_id, _ = retrieval_db
    document = db.get(Document, document_id)
    document.status = "failed"
    db.commit()
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(
            [VectorSearchResult("vector-good", 0.1, valid_metadata(course_id, document_id))]
        ),
    )

    assert service.search_course(
        db, "query", course_id=course_id, document_ids=[document_id]
    ) == []


def test_corrupted_sqlite_page_range_is_excluded(retrieval_db):
    db, course_id, document_id, chunk_id = retrieval_db
    chunk = db.get(Chunk, chunk_id)
    chunk.page_start = 5
    chunk.page_end = 4
    db.commit()
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(
            [VectorSearchResult("vector-good", 0.1, valid_metadata(course_id, document_id))]
        ),
    )

    assert service.search_course(db, "query", course_id=course_id) == []


def test_duplicate_vector_ids_return_a_passage_only_once(retrieval_db):
    db, course_id, document_id, _ = retrieval_db
    match = VectorSearchResult("vector-good", 0.1, valid_metadata(course_id, document_id))
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore([match, match]),
    )

    results = service.search_course(db, "query", course_id=course_id)

    assert len(results) == 1


def add_document_chunk(db, *, course_id, teacher_id, document_id, chunk_id, vector_id, status="ready"):
    document = Document(
        id=document_id,
        course_id=course_id,
        uploaded_by=teacher_id,
        original_name=f"{document_id}.pdf",
        stored_path="unused.pdf",
        sha256=hashlib.sha256(document_id.encode()).hexdigest(),
        status=status,
    )
    chunk = Chunk(
        id=chunk_id,
        document_id=document_id,
        chunk_index=0,
        page_start=2,
        page_end=3,
        text=f"Canonical text from {document_id}.",
        vector_id=vector_id,
    )
    db.add_all([document, chunk])
    db.commit()
    return document, chunk


def test_retrieval_from_one_selected_document_excludes_other_documents(retrieval_db):
    db, course_id, selected_document_id, _ = retrieval_db
    teacher_id = db.get(Course, course_id).teacher_id
    _, unselected_chunk = add_document_chunk(
        db,
        course_id=course_id,
        teacher_id=teacher_id,
        document_id="unselected-document",
        chunk_id="unselected-chunk",
        vector_id="unselected-vector",
    )
    matches = [
        VectorSearchResult(
            unselected_chunk.vector_id,
            0.0,
            valid_metadata(course_id, unselected_chunk.document_id),
        ),
        VectorSearchResult(
            "vector-good",
            0.5,
            valid_metadata(course_id, selected_document_id),
        ),
    ]
    vector = FakeVectorStore(matches)
    service = PassageRetrievalService(embedding_service=FakeEmbeddingService(), vector_store=vector)

    results = service.search_course(
        db, "query", course_id=course_id, document_ids=[selected_document_id], limit=1
    )

    assert vector.calls == [([1.0, 0.0], course_id, [selected_document_id], 1)]
    assert [passage.document_id for passage in results] == [selected_document_id]


def test_retrieval_from_multiple_selected_documents(retrieval_db):
    db, course_id, first_document_id, _ = retrieval_db
    teacher_id = db.get(Course, course_id).teacher_id
    second_document, _ = add_document_chunk(
        db,
        course_id=course_id,
        teacher_id=teacher_id,
        document_id="second-selected-document",
        chunk_id="second-selected-chunk",
        vector_id="second-selected-vector",
    )
    results_data = [
        VectorSearchResult("vector-good", 0.1, valid_metadata(course_id, first_document_id)),
        VectorSearchResult(
            "second-selected-vector", 0.2, valid_metadata(course_id, second_document.id)
        ),
    ]
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(), vector_store=FakeVectorStore(results_data)
    )

    results = service.search_course(
        db,
        "query",
        course_id=course_id,
        document_ids=[first_document_id, second_document.id],
        limit=5,
    )

    assert {passage.document_id for passage in results} == {first_document_id, second_document.id}


def test_retrieval_rejects_vector_from_another_course(retrieval_db):
    db, course_id, document_id, _ = retrieval_db
    metadata = valid_metadata(course_id, document_id)
    metadata["course_id"] = "another-course"
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore([VectorSearchResult("vector-good", 0.1, metadata)]),
    )

    assert service.search_course(db, "query", course_id=course_id) == []


def test_retrieval_sqlite_query_rejects_chunk_canonicalized_to_another_course(retrieval_db):
    db, course_id, document_id, _ = retrieval_db
    teacher_id = db.get(Course, course_id).teacher_id
    foreign_course = Course(title="Foreign course", teacher_id=teacher_id)
    db.add(foreign_course)
    db.flush()
    _, foreign_chunk = add_document_chunk(
        db,
        course_id=foreign_course.id,
        teacher_id=teacher_id,
        document_id="foreign-canonical-document",
        chunk_id="foreign-canonical-chunk",
        vector_id="foreign-canonical-vector",
    )
    # Index metadata claims the vector belongs to the requested course/document.
    forged_metadata = valid_metadata(course_id, document_id)
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(
            [VectorSearchResult(foreign_chunk.vector_id, 0.1, forged_metadata)]
        ),
    )

    assert service.search_course(db, "query", course_id=course_id) == []


def test_retrieval_sqlite_query_rejects_chunk_from_unselected_document(retrieval_db):
    db, course_id, selected_document_id, _ = retrieval_db
    teacher_id = db.get(Course, course_id).teacher_id
    _, other_chunk = add_document_chunk(
        db,
        course_id=course_id,
        teacher_id=teacher_id,
        document_id="canonical-unselected-document",
        chunk_id="canonical-unselected-chunk",
        vector_id="canonical-unselected-vector",
    )
    # The index falsely labels this vector as selected. Canonical SQLite must win.
    forged_metadata = valid_metadata(course_id, selected_document_id)
    service = PassageRetrievalService(
        embedding_service=FakeEmbeddingService(),
        vector_store=FakeVectorStore(
            [VectorSearchResult(other_chunk.vector_id, 0.1, forged_metadata)]
        ),
    )

    assert service.search_course(
        db, "query", course_id=course_id, document_ids=[selected_document_id]
    ) == []
