"""FastAPI application entry point."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.auth import router as auth_router
from app.api.routes.chat import router as chat_router
from app.api.routes.courses import router as courses_router
from app.api.routes.documents import router as documents_router
from app.api.routes.health import router as health_router
from app.api.routes.quizzes import router as quizzes_router
from app.core.config import settings
from app.core.upload_limits import PdfUploadBodyLimitMiddleware
from app.database.base import Base
from app.database.session import engine
from app.models import entities  # noqa: F401 - register tables before create_all


# Uvicorn configures its own loggers but leaves application loggers to Python's
# root logger. Configure one root handler so app.* INFO diagnostics reach stderr.
# Uvicorn's loggers do not propagate to root, so their output is not duplicated.
logging.basicConfig(level=logging.INFO)


def initialize_database() -> None:
    """Create the SQLite file and any tables registered with the shared Base."""
    Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    initialize_database()
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Backend foundation for the RAG Learning Platform.",
    lifespan=lifespan,
)
app.add_middleware(
    PdfUploadBodyLimitMiddleware,
    max_file_bytes=settings.max_pdf_size_mb * 1024 * 1024,
    overhead_bytes=settings.max_upload_overhead_bytes,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(health_router)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(chat_router, prefix="/api/v1")
app.include_router(courses_router, prefix="/api/v1")
app.include_router(quizzes_router, prefix="/api/v1")
