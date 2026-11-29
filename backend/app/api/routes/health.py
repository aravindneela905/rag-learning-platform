"""Application and database readiness endpoint."""

from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database.session import SessionLocal


router = APIRouter(tags=["health"])


@router.get("/health", summary="Check API and database readiness")
def health_check() -> dict[str, str]:
    """Return healthy only when the API can run a simple database query."""
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable") from exc

    return {"status": "ok", "database": "connected"}
