from pathlib import Path
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
import hashlib

from app.core.config import settings
from app.models.entities import Chunk, Document, Enrollment
from tests.backend.conftest import make_encrypted_pdf, make_scanned_pdf, make_text_pdf, upload


def test_successful_upload_extracts_indexes_and_persists_page_text(
    client, db_factory, actors, tokens
):
    response = upload(client, actors["course"], tokens["teacher"], make_text_pdf("First page lesson", "Second page lesson"))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "ready"
    assert body["pages_extracted"] == 2
    assert body["characters_extracted"] > 0
    assert body["status"] == "ready"
    assert Path(settings.upload_dir, body["id"][:2], f"{body['id']}.pdf").is_file()
    listed = client.get(
        f"/api/v1/courses/{actors['course']}/documents",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    listed_document = listed.json()[0]
    assert listed_document["id"] == body["id"]
    assert listed_document["course_id"] == actors["course"]
    assert listed_document["original_name"] == "lesson.pdf"
    assert listed_document["status"] == body["status"] == "ready"
    listed_created_at = datetime.fromisoformat(listed_document["created_at"]).replace(tzinfo=None)
    uploaded_created_at = datetime.fromisoformat(body["created_at"]).replace(tzinfo=None)
    assert listed_created_at == uploaded_created_at
    with db_factory() as db:
        document = db.get(Document, body["id"])
        assert document.sha256 == hashlib.sha256(
            Path(document.stored_path).read_bytes()
        ).hexdigest()
        chunks = db.scalars(select(Chunk).where(Chunk.document_id == body["id"]).order_by(Chunk.chunk_index)).all()
        assert [chunk.page_start for chunk in chunks] == [1, 2]
        assert all(chunk.vector_id for chunk in chunks)
        assert "First page lesson" in chunks[0].text
        assert "Second page lesson" in chunks[1].text


def test_teacher_can_list_only_safe_document_fields_for_owned_course(
    client, db_factory, actors, tokens
):
    with db_factory() as db:
        db.add_all(
            [
                Document(
                    id="ownedmaterial",
                    course_id=actors["course"],
                    uploaded_by=actors["teacher"],
                    original_name="owned.pdf",
                    stored_path="private/path/owned.pdf",
                    sha256="a" * 64,
                    status="processing",
                    error_message="private processing detail",
                ),
                Document(
                    id="ownedreadyone",
                    course_id=actors["course"],
                    uploaded_by=actors["teacher"],
                    original_name="first-ready.pdf",
                    stored_path="private/path/first-ready.pdf",
                    sha256="c" * 64,
                    status="ready",
                ),
                Document(
                    id="ownedreadytwo",
                    course_id=actors["course"],
                    uploaded_by=actors["teacher"],
                    original_name="second-ready.pdf",
                    stored_path="private/path/second-ready.pdf",
                    sha256="d" * 64,
                    status="ready",
                ),
                Document(
                    id="othermaterial",
                    course_id=actors["other_course"],
                    uploaded_by=actors["other_teacher"],
                    original_name="other.pdf",
                    stored_path="private/path/other.pdf",
                    sha256="b" * 64,
                    status="ready",
                ),
            ]
        )
        db.commit()

    response = client.get(
        f"/api/v1/courses/{actors['course']}/documents",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert response.status_code == 200
    listed = response.json()
    assert {document["id"] for document in listed} == {
        "ownedmaterial", "ownedreadyone", "ownedreadytwo",
    }
    assert {document["id"] for document in listed if document["status"] == "ready"} == {
        "ownedreadyone", "ownedreadytwo",
    }
    assert all(document["course_id"] == actors["course"] for document in listed)
    assert set(response.json()[0]) == {"id", "course_id", "original_name", "status", "created_at"}
    assert "private/path" not in response.text
    assert "private processing detail" not in response.text


def test_only_owning_teacher_can_list_course_documents(client, actors, tokens):
    owner_request = client.get(
        f"/api/v1/courses/{actors['course']}/documents",
        headers={"Authorization": f"Bearer {tokens['other_teacher']}"},
    )
    student_request = client.get(
        f"/api/v1/courses/{actors['course']}/documents",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
    )
    assert owner_request.status_code == student_request.status_code == 403


def test_course_document_listing_requires_authentication(client, actors):
    response = client.get(f"/api/v1/courses/{actors['course']}/documents")
    assert response.status_code == 401


def test_teacher_deletes_document_file_chunks_and_only_its_vectors(
    client, db_factory, actors, tokens, ingestion_test_double, retrieval_test_double
):
    # In production ingestion and retrieval share the same persistent index.
    ingestion_test_double[0].vector_store = retrieval_test_double[1]
    first = upload(client, actors["course"], tokens["teacher"], make_text_pdf("First PDF unique content"), "first.pdf")
    second = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Second PDF unique content"), "second.pdf")
    assert first.status_code == second.status_code == 201
    first_id, second_id = first.json()["id"], second.json()["id"]
    with db_factory() as db:
        first_document = db.get(Document, first_id)
        second_document = db.get(Document, second_id)
        first_path = Path(first_document.stored_path)
        second_path = Path(second_document.stored_path)
        first_vector_ids = {
            chunk.vector_id for chunk in db.scalars(select(Chunk).where(Chunk.document_id == first_id))
        }
        second_vector_ids = {
            chunk.vector_id for chunk in db.scalars(select(Chunk).where(Chunk.document_id == second_id))
        }
    before = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
        json={"query": "unique content", "limit": 20},
    )
    assert before.status_code == 200
    assert {item["document_id"] for item in before.json()["results"]} == {first_id, second_id}

    deleted = client.delete(
        f"/api/v1/courses/{actors['course']}/documents/{first_id}",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )

    assert deleted.status_code == 204
    assert not first_path.exists()
    assert second_path.is_file()
    with db_factory() as db:
        assert db.get(Document, first_id) is None
        assert db.scalars(select(Chunk).where(Chunk.document_id == first_id)).all() == []
        assert db.get(Document, second_id) is not None
        assert db.scalars(select(Chunk).where(Chunk.document_id == second_id)).all()
    assert first_vector_ids.isdisjoint(retrieval_test_double[1].records)
    assert second_vector_ids.issubset(retrieval_test_double[1].records)
    after = client.post(
        f"/api/v1/courses/{actors['course']}/search",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
        json={"query": "unique content", "limit": 20},
    )
    assert after.status_code == 200
    assert {item["document_id"] for item in after.json()["results"]} == {second_id}


def test_document_delete_enforces_owner_student_and_existence(
    client, actors, tokens
):
    path = f"/api/v1/courses/{actors['course']}/documents/missing-document"
    other_teacher = client.delete(path, headers={"Authorization": f"Bearer {tokens['other_teacher']}"})
    student = client.delete(path, headers={"Authorization": f"Bearer {tokens['enrolled_student']}"})
    missing = client.delete(path, headers={"Authorization": f"Bearer {tokens['teacher']}"})
    assert other_teacher.status_code == student.status_code == 403
    assert missing.status_code == 404


def test_document_delete_failure_leaves_retryable_deleting_record(
    client, db_factory, actors, tokens, ingestion_test_double
):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Retryable deletion"))
    document_id = uploaded.json()["id"]
    with db_factory() as db:
        path = Path(db.get(Document, document_id).stored_path)
    ingestion_test_double[1].fail_delete = True
    url = f"/api/v1/courses/{actors['course']}/documents/{document_id}"
    failed = client.delete(url, headers={"Authorization": f"Bearer {tokens['teacher']}"})
    assert failed.status_code == 503
    assert path.is_file()
    with db_factory() as db:
        assert db.get(Document, document_id).status == "deleting"

    ingestion_test_double[1].fail_delete = False
    retried = client.delete(url, headers={"Authorization": f"Bearer {tokens['teacher']}"})
    assert retried.status_code == 204
    assert not path.exists()


def test_document_delete_refuses_unsafe_stored_path(
    client, db_factory, actors, tokens, tmp_path
):
    outside_file = tmp_path / "keep-safe.pdf"
    outside_file.write_bytes(b"untouched")
    with db_factory() as db:
        document = Document(
            id="unsafe-path-document",
            course_id=actors["course"],
            uploaded_by=actors["teacher"],
            original_name="unsafe.pdf",
            stored_path=str(outside_file),
            sha256="a" * 64,
            status="ready",
        )
        db.add(document)
        db.commit()
    response = client.delete(
        f"/api/v1/courses/{actors['course']}/documents/unsafe-path-document",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert response.status_code == 409
    assert outside_file.read_bytes() == b"untouched"
    with db_factory() as db:
        assert db.get(Document, "unsafe-path-document").status == "ready"


def test_ingestion_failure_keeps_saved_pdf_and_marks_document_failed(
    client, db_factory, actors, tokens, ingestion_test_double
):
    ingestion_test_double[1].fail = True
    response = upload(client, actors["course"], tokens["teacher"], make_text_pdf("index failure"))

    assert response.status_code == 503
    assert "processing failed" in response.json()["detail"]
    with db_factory() as db:
        document_id = db.scalar(select(Document.id))
        document = db.get(Document, document_id)
        assert document.status == "failed"
        assert Path(document.stored_path).is_file()


def test_api_ingestion_rejects_saved_hash_mismatch_without_ready_status(
    client, db_factory, actors, tokens, ingestion_test_double
):
    service = ingestion_test_double[0]
    real_ingest = service.ingest_document

    def corrupt_hash_then_ingest(db, document_id, pdf_bytes, *, max_pages):
        document = db.get(Document, document_id)
        document.sha256 = "0" * 64
        db.commit()
        return real_ingest(db, document_id, pdf_bytes, max_pages=max_pages)

    service.ingest_document = corrupt_hash_then_ingest
    response = upload(client, actors["course"], tokens["teacher"], make_text_pdf("hash mismatch"))

    assert response.status_code == 409
    with db_factory() as db:
        document = db.scalar(select(Document).order_by(Document.created_at.desc()))
        assert document.status == "queued"
        assert Path(document.stored_path).is_file()


def test_malformed_pdf_is_rejected(client, actors, tokens):
    response = upload(client, actors["course"], tokens["teacher"], b"%PDF-this is not a valid PDF")
    assert response.status_code == 422


def test_encrypted_pdf_is_rejected(client, actors, tokens):
    response = upload(client, actors["course"], tokens["teacher"], make_encrypted_pdf())
    assert response.status_code == 422
    assert "Password-protected" in response.json()["detail"]


def test_scanned_pdf_without_selectable_text_is_rejected(client, actors, tokens):
    response = upload(client, actors["course"], tokens["teacher"], make_scanned_pdf())
    assert response.status_code == 422
    assert "OCR is not implemented" in response.json()["detail"]


def test_file_over_configured_size_returns_413(client, actors, tokens):
    response = upload(client, actors["course"], tokens["teacher"], b"%PDF-" + b"x" * (1024 * 1024))
    assert response.status_code == 413


def test_pdf_over_page_limit_is_rejected(client, actors, tokens, monkeypatch):
    monkeypatch.setattr(settings, "max_pdf_pages", 1)
    response = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Page one", "Page two"))
    assert response.status_code == 422
    assert "page limit" in response.json()["detail"]


def test_unauthenticated_upload_is_rejected(client, actors):
    response = upload(client, actors["course"], None, make_text_pdf("lesson"))
    assert response.status_code == 401


def test_student_cannot_upload(client, actors, tokens):
    response = upload(client, actors["course"], tokens["student"], make_text_pdf("lesson"))
    assert response.status_code == 403


def test_teacher_cannot_upload_to_another_teachers_course(client, actors, tokens):
    response = upload(client, actors["other_course"], tokens["teacher"], make_text_pdf("lesson"))
    assert response.status_code == 403


def test_teacher_can_retrieve_document_text(client, actors, tokens):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Teacher can read this"))
    document_id = uploaded.json()["id"]
    response = client.get(f"/api/v1/documents/{document_id}/text", headers={"Authorization": f"Bearer {tokens['teacher']}"})
    assert response.status_code == 200
    assert response.json()["pages"][0]["text"] == "Teacher can read this"


def test_enrolled_student_can_retrieve_document_text(client, actors, tokens):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Student can read this"))
    response = client.get(
        f"/api/v1/documents/{uploaded.json()['id']}/text",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
    )
    assert response.status_code == 200
    assert "Student can read this" in response.json()["pages"][0]["text"]


def test_archived_course_keeps_document_access_only_for_active_enrollments(
    client, db_factory, actors, tokens
):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Archived course text"))
    archived = client.post(
        f"/api/v1/courses/{actors['course']}/archive",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert archived.status_code == 200

    document_url = f"/api/v1/documents/{uploaded.json()['id']}/text"
    active_student_read = client.get(
        document_url, headers={"Authorization": f"Bearer {tokens['enrolled_student']}"}
    )
    other_student_read = client.get(
        document_url, headers={"Authorization": f"Bearer {tokens['student']}"}
    )
    assert active_student_read.status_code == 200
    assert other_student_read.status_code == 403

    removed = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert removed.status_code == 204
    assert client.get(
        document_url, headers={"Authorization": f"Bearer {tokens['enrolled_student']}"}
    ).status_code == 403
    assert client.post(
        f"/api/v1/courses/{actors['course']}/restore",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    ).status_code == 200
    assert client.get(
        document_url, headers={"Authorization": f"Bearer {tokens['enrolled_student']}"}
    ).status_code == 403
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        assert enrollment.removed_at is not None


def test_non_enrolled_student_cannot_retrieve_document_text(client, actors, tokens):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Private course text"))
    response = client.get(
        f"/api/v1/documents/{uploaded.json()['id']}/text",
        headers={"Authorization": f"Bearer {tokens['student']}"},
    )
    assert response.status_code == 403


def test_removed_student_cannot_retrieve_document_text(client, db_factory, actors, tokens):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Course text"))
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        enrollment.removed_at = datetime.now(UTC)
        db.commit()

    response = client.get(
        f"/api/v1/documents/{uploaded.json()['id']}/text",
        headers={"Authorization": f"Bearer {tokens['enrolled_student']}"},
    )
    assert response.status_code == 403


def test_non_ready_document_returns_409(client, db_factory, actors, tokens):
    with db_factory() as db:
        document = Document(
            id="processingdocument",
            course_id=actors["course"],
            uploaded_by=actors["teacher"],
            original_name="processing.pdf",
            stored_path="unused.pdf",
            sha256="0" * 64,
            status="processing",
        )
        db.add(document)
        db.commit()
    response = client.get(
        "/api/v1/documents/processingdocument/text",
        headers={"Authorization": f"Bearer {tokens['teacher']}"},
    )
    assert response.status_code == 409


def test_database_persistence_failure_cleans_up_saved_file(client, actors, tokens, db_factory, monkeypatch):
    def fail_commit(_self):
        raise RuntimeError("simulated database outage")

    monkeypatch.setattr(Session, "commit", fail_commit)
    response = upload(client, actors["course"], tokens["teacher"], make_text_pdf("temporary file"))

    assert response.status_code == 500
    files = list(Path(settings.upload_dir).rglob("*.pdf")) if Path(settings.upload_dir).exists() else []
    assert files == []
