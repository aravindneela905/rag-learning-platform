"""Request and response schemas for teacher and student quizzes."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


DocumentId = Annotated[
    str,
    StringConstraints(min_length=1, max_length=32, pattern=r"^\S+$"),
]


class QuizGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    question_count: int = Field(strict=True, ge=1, le=20)
    mode: Literal["all", "selected", "single"] = "all"
    document_ids: list[DocumentId] | None = None

    @model_validator(mode="after")
    def validate_document_selection(self):
        document_ids = self.document_ids or []
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("document_ids must not contain duplicates")
        if self.mode == "selected" and not document_ids:
            raise ValueError("document_ids must contain at least one ID for selected mode")
        if self.mode == "single" and len(document_ids) != 1:
            raise ValueError("single mode requires exactly one document ID")
        return self


class QuizOptionRead(BaseModel):
    id: str
    text: str


class QuizSummaryRead(BaseModel):
    id: str
    course_id: str
    title: str
    status: str
    created_at: datetime
    question_count: int


class TeacherQuizQuestionRead(BaseModel):
    id: str
    position: int
    question_text: str
    options: list[QuizOptionRead]
    correct_option_id: str
    explanation: str
    source_chunk_ids: list[str]


class TeacherQuizRead(QuizSummaryRead):
    source_document_ids: list[str]
    questions: list[TeacherQuizQuestionRead]


class StudentQuizQuestionRead(BaseModel):
    id: str
    position: int
    question_text: str
    options: list[QuizOptionRead]


class StudentQuizRead(QuizSummaryRead):
    questions: list[StudentQuizQuestionRead]


class QuizAnswerSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str = Field(min_length=1, max_length=32)
    option_id: str = Field(min_length=1, max_length=1)


class QuizAttemptSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answers: list[QuizAnswerSubmit] = Field(min_length=1, max_length=20)


class QuizAttemptReviewQuestionRead(BaseModel):
    question_id: str
    position: int
    question_text: str
    options: list[QuizOptionRead]
    selected_option_id: str
    correct_option_id: str
    is_correct: bool
    explanation: str


class QuizAttemptRead(BaseModel):
    id: str
    quiz_id: str
    score: float
    correct_count: int
    total_questions: int
    submitted_at: datetime
    questions: list[QuizAttemptReviewQuestionRead]


class QuizAttemptSummaryRead(BaseModel):
    id: str
    quiz_id: str
    quiz_title: str
    score: float
    total_questions: int
    submitted_at: datetime
