"""Course authorization and response checks for semantic passage search."""

import hashlib

from sqlalchemy import select

from app.models.entities import Chunk, Document


def test_enrolled_student_searches_only_verified_course_and_gets_sqlite_text(
    client, db_factory, actors, tokens, retrieval_test_double
):
    with db_factory() as db:
        document = Document(
            course_id=actors["course"],
            uploaded_by=actors["teacher"],
            original_name="lesson.pdf",
            stored_path="unused.pdf",
            sha256=hashlib.sha256(b"lesson").hexdigest(),
            status="ready",
        )
        other_document = Document(
            course_id=actors["other_course"],
            uploaded_by=actors["other_teacher"],
            original_name="private.pdf",
            stored_path="unused-private.pdf",
            sha256=hashlib.sha256(b"private").hexdigest(),
            status="ready",
        )
        db.add_all([document, other_document])
        db.flush()
        chunk = Chunk(
            document_id=document.id,
            chunk_index=0,
            page_start=1,
            page_end=2,
            text="Authorized SQLite passage",
            vector_id="authorized-vector",
        )
        other_chunk = Chunk(
            document_id=other_document.id,
            chunk_index=0,
            page_start=1,
            page_end=1,
            text="Private course passage",
            vector_id="private-vector",
        )
        db.add_all([chunk, other_chunk])
        db.commit()

    vector_store = retrieval_test_double[1]
    vector_store.records.update(
        {
            "authorized-vector": {
                "course_id": actors["course"],
                "document_id": document.id,
                "chunk_index": 0,
                "page_start": 1,
                "page_end": 2,
            },
            "private-vector": {
                "course_id": actors["other_course"],
                "document_id": other_document.id,
                "chunk_index": 0,
                "page_start": 1,
                "page_end": 1,
            },
        }
    )

    response = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
        json={"query": "lesson", "limit": 5, "course_id": actors["other_course"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["course_id"] == actors["course"]
    assert len(body["results"]) == 1
    assert body["results"][0]["text"] == "Authorized SQLite passage"
    assert body["results"][0]["document_id"] == document.id
    assert body["results"][0]["page_start"] == 1
    assert body["results"][0]["page_end"] == 2
    assert body["results"][0]["distance"] == 0.1
    assert vector_store.search_calls[0][1] == actors["course"]
    assert "text" not in body["results"][0]["metadata"]


def test_archived_course_keeps_rag_access_for_active_students_only(
    client, db_factory, actors, tokens, retrieval_test_double
):
    with db_factory() as db:
        document = Document(
            course_id=actors["course"], uploaded_by=actors["teacher"],
            original_name="archived-lesson.pdf", stored_path="unused.pdf",
            sha256=hashlib.sha256(b"archived lesson").hexdigest(), status="ready",
        )
        db.add(document)
        db.flush()
        chunk = Chunk(
            document_id=document.id, chunk_index=0, page_start=1, page_end=1,
            text="The archived course remains available to current students.",
            vector_id="archived-course-vector",
        )
        db.add(chunk)
        db.commit()

    retrieval_test_double[1].records["archived-course-vector"] = {
        "course_id": actors["course"], "document_id": document.id,
        "chunk_index": 0, "page_start": 1, "page_end": 1,
    }
    archive = client.post(
        f"/api/v1/courses/{actors['course']}/archive", headers={"Authorization": f"Bearer {tokens['teacher']}"}
    )
    assert archive.status_code == 200

    active_search = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
        json={"query": "archived lesson"},
    )
    outside_search = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['student']}"},
        json={"query": "archived lesson"},
    )
    assert active_search.status_code == 200
    assert active_search.json()["results"][0]["text"] == chunk.text
    assert outside_search.status_code == 403

    removed = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert removed.status_code == 204
    assert client.post(
        f"/api/v1/courses/{actors['course']}/restore", headers={"Authorization": f"Bearer {tokens['teacher']}"}
    ).status_code == 200
    removed_search = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
        json={"query": "archived lesson"},
    )
    assert removed_search.status_code == 403


def test_non_enrolled_student_cannot_search_or_call_vector_store(
    client, actors, tokens, retrieval_test_double
):
    response = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['student']}"},
        json={"query": "private"},
    )

    assert response.status_code == 403
    assert retrieval_test_double[1].search_calls == []


def test_teacher_owner_can_search_course(
    client, db_factory, actors, tokens, retrieval_test_double
):
    with db_factory() as db:
        document = Document(
            course_id=actors["course"],
            uploaded_by=actors["teacher"],
            original_name="teacher-course.pdf",
            stored_path="unused.pdf",
            sha256=hashlib.sha256(b"teacher lesson").hexdigest(),
            status="ready",
        )
        db.add(document)
        db.flush()
        chunk = Chunk(
            document_id=document.id,
            chunk_index=0,
            page_start=1,
            page_end=1,
            text="Teacher can retrieve this passage",
            vector_id="teacher-vector",
        )
        db.add(chunk)
        db.commit()

    retrieval_test_double[1].records["teacher-vector"] = {
        "course_id": actors["course"],
        "document_id": document.id,
        "chunk_index": 0,
        "page_start": 1,
        "page_end": 1,
    }
    response = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
        json={"query": "passage"},
    )

    assert response.status_code == 200
    assert response.json()["results"][0]["text"] == "Teacher can retrieve this passage"


def test_unenrolled_student_cannot_change_course_id_in_url(
    client, actors, tokens, retrieval_test_double
):
    response = client.post(
        f"/api/v1/courses/{actors['other_course']}/search",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
        json={"query": "foreign course"},
    )

    assert response.status_code == 403
    assert retrieval_test_double[1].search_calls == []


def test_missing_course_returns_404(client, tokens, retrieval_test_double):
    response = client.post(
        "/api/v1/courses/missing-course/search",
        headers={"Authorization": f"Bearer {tokens['student']}"},
        json={"query": "query"},
    )

    assert response.status_code == 404
    assert retrieval_test_double[1].search_calls == []


def test_empty_search_results_are_returned_safely(client, actors, tokens, retrieval_test_double):
    response = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
        json={"query": "no matching passages"},
    )

    assert response.status_code == 200
    assert response.json()["results"] == []
