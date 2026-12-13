"""Tests for the persistent SQLite and NumPy vector-store adapter."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from app.ai_services.vector_store import VectorStoreService


def sample_metadata(course_id="course-1", document_id="document-1", chunk_index=0):
    return {
        "course_id": course_id,
        "document_id": document_id,
        "chunk_index": chunk_index,
        "page_start": chunk_index + 1,
        "page_end": chunk_index + 1,
    }


def test_persists_float32_vectors_without_chunk_text_and_filters_by_course(tmp_path):
    service = VectorStoreService(tmp_path / "vector-index")
    assert service.add_chunks(
        ["chunk-close", "chunk-far", "chunk-other-course"],
        [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]],
        [
            sample_metadata(),
            sample_metadata(chunk_index=1),
            sample_metadata(course_id="course-2"),
        ],
    ) == 3

    reopened = VectorStoreService(tmp_path / "vector-index")
    results = reopened.search([1.0, 0.0], course_id="course-1", n_results=5)

    assert [result.id for result in results] == ["chunk-close", "chunk-far"]
    assert results[0].distance == pytest.approx(0.0)
    assert results[1].distance == pytest.approx(1.0)
    assert all(result.metadata["course_id"] == "course-1" for result in results)
    with sqlite3.connect(reopened.database_path) as connection:
        row = connection.execute("SELECT embedding, dimension FROM vectors LIMIT 1").fetchone()
    assert len(row[0]) == row[1] * 4
    assert np.frombuffer(row[0], dtype="<f4").dtype == np.dtype("<f4")
    assert b"canonical text" not in row[0]


def test_upsert_is_idempotent_and_delete_missing_ids_is_safe(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    args = (["stable-id"], [[1.0, 0.0]], [sample_metadata()])

    assert service.add_chunks(*args) == 1
    assert service.add_chunks(["stable-id"], [[0.0, 1.0]], [sample_metadata()]) == 1
    assert service.search([0.0, 1.0], course_id="course-1")[0].distance == pytest.approx(0.0)
    assert service.delete_chunks(["missing-id"]) == 1
    assert service.delete_chunks(["stable-id"]) == 1
    assert service.search([0.0, 1.0], course_id="course-1") == []


def test_counts_vectors_for_exact_course_only(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    service.add_chunks(
        ["course-one-a", "course-one-b", "course-two"],
        [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]],
        [
            sample_metadata(course_id="course-1"),
            sample_metadata(course_id="course-1", chunk_index=1),
            sample_metadata(course_id="course-2"),
        ],
    )

    assert service.count_course_chunks("course-1") == 2
    assert service.count_course_chunks("course-2") == 1
    assert service.count_course_chunks("course-empty") == 0


def test_empty_batch_is_a_safe_no_op(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    assert service.add_chunks([], [], []) == 0


@pytest.mark.parametrize(
    ("ids", "embeddings", "metadatas", "error"),
    [
        (["a", "b"], [[1.0]], [sample_metadata()], ValueError),
        (["a", "a"], [[1.0], [0.0, 1.0]], [sample_metadata(), sample_metadata()], ValueError),
        (["a", "b"], [[1.0], [0.0, 1.0]], [sample_metadata(), sample_metadata()], ValueError),
        (["a"], [[]], [sample_metadata()], ValueError),
        (["a"], [[0.0, 0.0]], [sample_metadata()], ValueError),
        (["a"], [[float("nan")]], [sample_metadata()], ValueError),
        (["a"], [[float("inf")]], [sample_metadata()], ValueError),
        (["a"], [[1.0]], [{"course_id": "course-1"}], ValueError),
        (["a"], [[1.0]], [{**sample_metadata(), "text": "canonical text"}], ValueError),
        (["a"], [[True]], [sample_metadata()], TypeError),
    ],
)
def test_rejects_invalid_vector_batches(tmp_path, ids, embeddings, metadatas, error):
    service = VectorStoreService(tmp_path / "index")
    with pytest.raises(error):
        service.add_chunks(ids, embeddings, metadatas)
    assert service.search([1.0], course_id="course-1") == []


def test_metadata_ranges_and_types_are_validated(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    invalid_metadata = [
        {**sample_metadata(), "chunk_index": True},
        {**sample_metadata(), "page_start": 0},
        {**sample_metadata(), "page_end": 0},
        {**sample_metadata(), "page_start": 2, "page_end": 1},
        {**sample_metadata(), "extra": "field"},
    ]
    for metadata in invalid_metadata:
        with pytest.raises((TypeError, ValueError)):
            service.add_chunks(["id"], [[1.0]], [metadata])


def test_rejects_mismatched_query_dimension_and_bad_stored_vector_format(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    service.add_chunks(["id"], [[1.0, 0.0]], [sample_metadata()])
    with pytest.raises(ValueError, match="dimension"):
        service.search([1.0], course_id="course-1")

    with sqlite3.connect(service.database_path) as connection:
        connection.execute("UPDATE vectors SET embedding = ?", (b"bad",))
    with pytest.raises(RuntimeError, match="float32 vector format"):
        service.search([1.0, 0.0], course_id="course-1")


def test_search_validates_course_query_and_result_count(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    with pytest.raises(ValueError, match="course_id"):
        service.search([1.0], course_id=" ")
    with pytest.raises(ValueError, match="at least 1"):
        service.search([1.0], course_id="course-1", n_results=0)
    with pytest.raises(TypeError, match="integer"):
        service.search([1.0], course_id="course-1", n_results=True)
    with pytest.raises(ValueError, match="all-zero"):
        service.search([0.0], course_id="course-1")


def test_search_keeps_only_top_results_with_stable_tie_order(tmp_path, monkeypatch):
    from app.ai_services import vector_store

    monkeypatch.setattr(vector_store, "FETCH_BATCH_SIZE", 2)
    service = VectorStoreService(tmp_path / "index")
    ids = ["z", "b", "a", "far"]
    vectors = [[1.0, 0.0], [1.0, 0.0], [1.0, 0.0], [0.0, 1.0]]
    metadata = [sample_metadata(chunk_index=i) for i in range(len(ids))]
    service.add_chunks(ids, vectors, metadata)

    results = service.search([1.0, 0.0], course_id="course-1", n_results=2)

    assert [result.id for result in results] == ["a", "b"]


def test_document_filter_is_applied_before_top_k_and_remains_course_scoped(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    service.add_chunks(
        ["unselected-nearest", "selected-far", "selected-nearest-other-course", "selected-second"],
        [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0], [0.8, 0.6]],
        [
            sample_metadata(course_id="course-1", document_id="unselected-document"),
            sample_metadata(course_id="course-1", document_id="selected-document-1"),
            sample_metadata(course_id="course-2", document_id="selected-document-1"),
            sample_metadata(course_id="course-1", document_id="selected-document-2"),
        ],
    )

    one_document = service.search(
        [1.0, 0.0],
        course_id="course-1",
        document_ids=["selected-document-1"],
        n_results=1,
    )
    two_documents = service.search(
        [1.0, 0.0],
        course_id="course-1",
        document_ids=["selected-document-1", "selected-document-2"],
        n_results=5,
    )

    assert [result.id for result in one_document] == ["selected-far"]
    assert {result.metadata["document_id"] for result in two_documents} == {
        "selected-document-1",
        "selected-document-2",
    }
    assert all(result.metadata["course_id"] == "course-1" for result in two_documents)


def test_document_filter_rejects_empty_or_malformed_ids(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    assert service.search([1.0], course_id="course-1", document_ids=[]) == []
    with pytest.raises(ValueError, match="document_id.*empty"):
        service.search([1.0], course_id="course-1", document_ids=[" "])


def test_concurrent_upserts_from_separate_service_instances_are_safe(tmp_path):
    path = tmp_path / "index"
    services = [VectorStoreService(path), VectorStoreService(path)]

    def add(index):
        return services[index % 2].add_chunks(
            [f"id-{index}"], [[1.0, float(index + 1)]], [sample_metadata(chunk_index=index)]
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        counts = list(executor.map(add, range(12)))

    assert counts == [1] * 12
    assert len(services[0].search([1.0, 1.0], course_id="course-1", n_results=20)) == 12
