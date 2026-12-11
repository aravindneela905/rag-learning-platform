"""Application settings loaded from environment variables."""

from pathlib import Path
from secrets import token_urlsafe

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "database" / "learning_platform.db"
DEFAULT_UPLOAD_DIR = PROJECT_ROOT / "database" / "uploads"


class Settings(BaseSettings):
    """Settings can be overridden with environment variables prefixed by RAG_."""

    app_name: str = "RAG Learning Platform API"
    database_url: str = f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}"
    upload_dir: Path = DEFAULT_UPLOAD_DIR
    max_pdf_size_mb: int = Field(default=20, gt=0, le=100)
    max_pdf_pages: int = Field(default=300, gt=0, le=2000)
    max_upload_overhead_bytes: int = Field(default=64 * 1024, gt=0, le=1024 * 1024)
    jwt_secret_key: str = Field(default_factory=lambda: token_urlsafe(32))
    access_token_expire_minutes: int = Field(default=30, gt=0, le=1440)
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:1.7b"
    ollama_timeout_seconds: float = Field(default=300.0, gt=0, le=600)

    model_config = SettingsConfigDict(
        env_prefix="RAG_",
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",
    )


settings = Settings()
