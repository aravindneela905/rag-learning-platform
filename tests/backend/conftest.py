from collections.abc import Generator

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.documents import router as documents_router
from app.core.config import settings
from app.core.security import create_access_token
from app.core.upload_limits import PdfUploadBodyLimitMiddleware
from app.database.base import Base
from app.database.session import get_db
from app.models.entities import Course, Enrollment, User, new_id


@pytest.fixture
def db_factory(tmp_path, monkeypatch) -> Generator[sessionmaker[Session], None, None]:
    database_path = tmp_path / "test.sqlite3"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    testing_sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(settings, "jwt_secret_key", "test-only-secret-key-that-is-never-used-outside-tests")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(settings, "max_pdf_size_mb", 1)
    monkeypatch.setattr(settings, "max_pdf_pages", 3)
    yield testing_sessions
    engine.dispose()


@pytest.fixture
def actors(db_factory):
    with db_factory() as db:
        teacher = User(id=new_id(), email="teacher@example.test", password_hash="unused", role="teacher")
        other_teacher = User(id=new_id(), email="other@example.test", password_hash="unused", role="teacher")
        student = User(id=new_id(), email="student@example.test", password_hash="unused", role="student")
        enrolled_student = User(
            id=new_id(), email="enrolled@example.test", password_hash="unused", role="student"
        )
        course = Course(id=new_id(), title="Test course", teacher_id=teacher.id)
        other_course = Course(id=new_id(), title="Other course", teacher_id=other_teacher.id)
        db.add_all([teacher, other_teacher, student, enrolled_student, course, other_course])
        db.add(Enrollment(course_id=course.id, student_id=enrolled_student.id))
        db.commit()
        ids = {
            "teacher": teacher.id,
            "other_teacher": other_teacher.id,
            "student": student.id,
            "enrolled_student": enrolled_student.id,
            "course": course.id,
            "other_course": other_course.id,
        }
    return ids


@pytest.fixture
def client(db_factory) -> Generator[TestClient, None, None]:
    app = FastAPI()
    app.add_middleware(
        PdfUploadBodyLimitMiddleware,
        max_file_bytes=1024 * 1024,
        overhead_bytes=64 * 1024,
    )
    app.include_router(documents_router, prefix="/api/v1")

    def override_get_db():
        with db_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def tokens(actors):
    return {role: create_access_token(user_id) for role, user_id in actors.items() if role in {
        "teacher", "other_teacher", "student", "enrolled_student"
    }}


def make_text_pdf(*page_texts: str) -> bytes:
    pdf = pymupdf.open()
    for text in page_texts:
        page = pdf.new_page()
        page.insert_text((72, 72), text)
    data = pdf.tobytes()
    pdf.close()
    return data


def make_encrypted_pdf() -> bytes:
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Secret lesson")
    data = pdf.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-password",
        user_pw="user-password",
    )
    pdf.close()
    return data


def make_scanned_pdf() -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 32, 32), 0)
    pixmap.clear_with(255)
    page.insert_image(page.rect, pixmap=pixmap)
    data = pdf.tobytes()
    pdf.close()
    return data


def upload(client: TestClient, course_id: str, token: str | None, data: bytes, filename: str = "lesson.pdf"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(
        f"/api/v1/courses/{course_id}/documents",
        headers=headers,
        files={"file": (filename, data, "application/pdf")},
    )
