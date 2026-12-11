"""Request and response models for semantic passage search."""

from pydantic import BaseModel, Field, field_validator


class PassageSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=5000)
    limit: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def query_must_contain_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be empty or whitespace-only")
        return value


class PassageSearchResultRead(BaseModel):
    chunk_id: str
    document_id: str
    text: str
    page_start: int
    page_end: int
    distance: float
    metadata: dict[str, str | int]


class PassageSearchResponse(BaseModel):
    course_id: str
    results: list[PassageSearchResultRead]
