"""Request and response models for course-scoped RAG chat."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ChatSessionCreateRequest(BaseModel):
    course_id: str = Field(min_length=1, max_length=32)


class ChatMessageCreateRequest(BaseModel):
    question: str = Field(min_length=1, max_length=5000)

    @field_validator("question")
    @classmethod
    def question_must_contain_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be empty or whitespace-only")
        return value


class ChatCitationRead(BaseModel):
    source_id: str
    document_id: str
    original_filename: str
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)

    @model_validator(mode="after")
    def page_range_is_valid(self):
        if self.page_end < self.page_start:
            raise ValueError("page_end must be greater than or equal to page_start")
        return self


class ChatSessionRead(BaseModel):
    id: str
    course_id: str
    created_at: datetime


class ChatSessionListRead(ChatSessionRead):
    last_updated_at: datetime


class ChatAssistantResponse(BaseModel):
    session_id: str
    user_message_id: str
    assistant_message_id: str
    answer: str
    citations: list[ChatCitationRead]
    created_at: datetime


class ChatMessageRead(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[ChatCitationRead] | None = None
    created_at: datetime


class ChatHistoryRead(BaseModel):
    session_id: str
    course_id: str
    messages: list[ChatMessageRead]
    page_size: int
    has_older: bool
    next_cursor: str | None = None
