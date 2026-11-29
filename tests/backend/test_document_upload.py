from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import Chunk, Document
from tests.backend.conftest import make_encrypted_pdf, make_scanned_pdf, make_text_pdf, upload


def test_successful_upload_extracts_and_persists_page_text(client, db_factory, actors, tokens):
    response = upload(client, actors["course"], tokens["teacher"], make_text_pdf("First page lesson", "Second page lesson"))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "ready"
    assert body["pages_extracted"] == 2
    assert body["characters_extracted"] > 0
    assert Path(settings.upload_dir, body["id"][:2], f"{body['id']}.pdf").is_file()
    with db_factory() as db:
        chunks = db.scalars(select(Chunk).where(Chunk.document_id == body["id"]).order_by(Chunk.chunk_index)).all()
        assert [chunk.page_start for chunk in chunks] == [1, 2]
        assert "First page lesson" in chunks[0].text
        assert "Second page lesson" in chunks[1].text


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


def test_non_enrolled_student_cannot_retrieve_document_text(client, actors, tokens):
    uploaded = upload(client, actors["course"], tokens["teacher"], make_text_pdf("Private course text"))
    response = client.get(
        f"/api/v1/documents/{uploaded.json()['id']}/text",
        headers={"Authorization": f"Bearer {tokens['student']}"},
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
