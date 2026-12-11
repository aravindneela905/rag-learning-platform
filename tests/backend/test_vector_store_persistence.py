"""Integration checks for persistent local vector-index recovery."""

import sqlite3

import pytest

from app.ai_services.vector_store import VectorStoreService


def metadata(chunk_index):
    return {
        "course_id": "course-a",
        "document_id": "document-1",
        "chunk_index": chunk_index,
        "page_start": chunk_index + 1,
        "page_end": chunk_index + 1,
    }


def test_reopens_persistent_index_and_reconciles_stale_vectors(tmp_path):
    index_directory = tmp_path / "numpy-vector-index"
    first = VectorStoreService(index_directory, collection_name="integration")
    first.add_chunks(
        ["canonical-0", "canonical-1", "stale"],
        [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]],
        [metadata(0), metadata(1), metadata(2)],
    )

    reopened = VectorStoreService(index_directory, collection_name="integration")
    assert reopened.search([1.0, 0.0], course_id="course-a", n_results=3)[0].id == "canonical-0"
    assert reopened.reconcile_ids(iter(["canonical-0", "canonical-1"])) == 1
    assert [
        result.id for result in reopened.search([1.0, 0.0], course_id="course-a", n_results=5)
    ] == ["canonical-0", "canonical-1"]

    with sqlite3.connect(reopened.database_path) as connection:
        stored = connection.execute("SELECT id, typeof(embedding) FROM vectors ORDER BY id").fetchall()
    assert stored == [("canonical-0", "blob"), ("canonical-1", "blob")]


def test_reconciliation_rolls_back_if_canonical_id_stream_is_invalid(tmp_path):
    service = VectorStoreService(tmp_path / "index")
    service.add_chunks(["keep", "remove-me"], [[1.0], [2.0]], [metadata(0), metadata(1)])

    def invalid_ids():
        yield "keep"
        yield " "

    with pytest.raises(ValueError, match="must not be empty"):
        service.reconcile_ids(invalid_ids())
    assert len(service.search([1.0], course_id="course-a", n_results=5)) == 2
