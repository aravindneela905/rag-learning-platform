from collections.abc import Generator

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.documents import router as documents_router
from app.api.routes.courses import router as courses_router
from app.core.config import settings
from app.core.security import create_access_token
from app.core.upload_limits import PdfUploadBodyLimitMiddleware
from app.database.base import Base
from app.database.session import get_db
from app.models.entities import Course, Enrollment, User, new_id
from app.services.ingestion import DocumentIngestionService
from app.api.routes.documents import get_ingestion_service
from app.api.routes.documents import get_retrieval_service
from app.api.routes.chat import get_chatbot_service
from app.api.routes.chat import router as chat_router
from app.api.routes.quizzes import get_quiz_generation_service
from app.api.routes.quizzes import router as quizzes_router
from app.ai_services.vector_store import VectorSearchResult
from app.services.retrieval import PassageRetrievalService
from app.services.chatbot import ChatbotService, LLMProviderResponse
from app.services.quiz_generation import QuizGenerationService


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


class FakeApiEmbeddingService:
    def embed_text(self, text):
        return [float(len(text)), 1.0]

    def embed_texts(self, texts):
        return [[float(len(text)), 1.0] for text in texts]


class FakeApiVectorStore:
    def __init__(self):
        self.records = {}
        self.fail = False
        self.fail_delete = False
        self.search_calls = []

    def add_chunks(self, ids, embeddings, metadatas):
        if self.fail:
            raise RuntimeError("simulated vector index failure")
        self.records.update({vector_id: dict(metadata) for vector_id, metadata in zip(ids, metadatas, strict=True)})
        return len(ids)

    def delete_chunks(self, ids):
        for vector_id in ids:
            self.records.pop(vector_id, None)
        return len(ids)

    def delete_document_chunks(self, *, document_id, course_id):
        if self.fail_delete:
            raise RuntimeError("simulated vector delete failure")
        ids = [
            vector_id
            for vector_id, metadata in self.records.items()
            if metadata.get("document_id") == document_id
            and metadata.get("course_id") == course_id
        ]
        for vector_id in ids:
            self.records.pop(vector_id, None)
        return len(ids)

    def count_course_chunks(self, course_id):
        return sum(metadata.get("course_id") == course_id for metadata in self.records.values())

    def search(self, query_embedding, *, course_id, document_ids=None, n_results=5):
        self.search_calls.append((list(query_embedding), course_id, document_ids, n_results))
        matches = [
            VectorSearchResult(id=vector_id, distance=0.1, metadata=metadata)
            for vector_id, metadata in self.records.items()
            if metadata.get("course_id") == course_id
            and (document_ids is None or metadata.get("document_id") in document_ids)
        ]
        return matches[:n_results]


class FakeApiChatRetrievalService:
    def __init__(self):
        self.passages = []
        self.search_calls = []
        self.fail = False

    def search_course(self, db, query, *, course_id, limit=5):
        self.search_calls.append((query, course_id, limit))
        if self.fail:
            raise RuntimeError("simulated retrieval failure")
        return list(self.passages[:limit])


class FakeApiLLMProvider:
    def __init__(self):
        self.calls = []
        self.answer = "The supplied notes support this answer. [S1]"
        self.source_ids = ("S1",)
        self.fail = False

    def generate_answer(self, *, question, instructions, passages):
        self.calls.append((question, instructions, list(passages)))
        if self.fail:
            from app.services.chatbot import LLMUnavailableError

            raise LLMUnavailableError("simulated unavailable provider")
        return LLMProviderResponse(answer=self.answer, source_ids=self.source_ids)


class FakeApiQuizProvider:
    def __init__(self):
        self.calls = []
        self.response = None
        self.fail = False

    def generate_quiz(self, *, title, question_count, passages):
        self.calls.append((title, question_count, list(passages)))
        if self.fail:
            from app.services.chatbot import LLMUnavailableError

            raise LLMUnavailableError("simulated unavailable quiz provider")
        if self.response is not None:
            return self.response
        source_id = passages[0]["chunk_id"]
        return {
            "questions": [
                {
                    "question_text": f"Generated question {index + 1}?",
                    "options": [
                        {"id": option, "text": f"Choice {option}"}
                        for option in ("A", "B", "C", "D")
                    ],
                    "correct_option_id": "B",
                    "explanation": "The course passage explains why choice B is correct.",
                    "source_chunk_ids": [source_id],
                }
                for index in range(question_count)
            ]
        }


@pytest.fixture
def chatbot_test_double():
    retrieval = FakeApiChatRetrievalService()
    provider = FakeApiLLMProvider()
    service = ChatbotService(retrieval_service=retrieval, llm_provider=provider)
    return service, retrieval, provider


@pytest.fixture
def quiz_generation_test_double(retrieval_test_double):
    provider = FakeApiQuizProvider()
    service = QuizGenerationService(
        retrieval_service=retrieval_test_double[0],
        llm_provider=provider,
    )
    return service, provider


@pytest.fixture
def ingestion_test_double():
    vector_store = FakeApiVectorStore()
    service = DocumentIngestionService(
        embedding_service=FakeApiEmbeddingService(), vector_store=vector_store
    )
    return service, vector_store


@pytest.fixture
def retrieval_test_double():
    vector_store = FakeApiVectorStore()
    service = PassageRetrievalService(
        embedding_service=FakeApiEmbeddingService(), vector_store=vector_store
    )
    return service, vector_store


@pytest.fixture
def client(
    db_factory,
    ingestion_test_double,
    retrieval_test_double,
    chatbot_test_double,
    quiz_generation_test_double,
) -> Generator[TestClient, None, None]:
    app = FastAPI()
    app.add_middleware(
        PdfUploadBodyLimitMiddleware,
        max_file_bytes=1024 * 1024,
        overhead_bytes=64 * 1024,
    )
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(courses_router, prefix="/api/v1")
    app.include_router(quizzes_router, prefix="/api/v1")

    def override_get_db():
        with db_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_ingestion_service] = lambda: ingestion_test_double[0]
    app.dependency_overrides[get_retrieval_service] = lambda: retrieval_test_double[0]
    app.dependency_overrides[get_chatbot_service] = lambda: chatbot_test_double[0]
    app.dependency_overrides[get_quiz_generation_service] = lambda: quiz_generation_test_double[0]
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
