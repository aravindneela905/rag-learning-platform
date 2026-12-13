"""Request and response schemas for course management."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CourseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)

    @field_validator("title")
    @classmethod
    def title_must_contain_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title must not be empty or whitespace-only")
        return value

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class CourseUpdateRequest(BaseModel):
    """Partial course update; omitted fields remain unchanged, null clears description."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)

    @field_validator("title")
    @classmethod
    def title_must_contain_text(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("title must not be empty or whitespace-only")
        return value

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def validate_patch_fields(self) -> "CourseUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one course field must be provided")
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("title cannot be null")
        return self


class CourseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str | None
    created_at: datetime


class CourseLifecycleRead(CourseRead):
    archived_at: datetime | None


class TeacherCourseRead(CourseRead):
    archived_at: datetime | None


class AvailableCourseRead(CourseRead):
    is_enrolled: bool


class CourseStudentPerformanceRead(BaseModel):
    student_id: str
    full_name: str | None
    email: str
    enrollment_status: str
    enrolled_at: datetime
    published_quizzes_attempted: int
    submitted_attempts: int
    latest_score: float | None
    average_score: float | None
    most_recent_submission: datetime | None


class CourseQuizAttemptRead(BaseModel):
    student_id: str
    student_full_name: str | None
    student_email: str
    quiz_id: str
    quiz_title: str
    course_title: str
    score: float
    total_marks: int
    submitted_at: datetime


class CourseAnalyticsRead(BaseModel):
    course_id: str
    total_enrolled_students: int
    unique_students_attempted: int
    students_without_attempts: int
    total_published_quizzes: int
    total_submitted_attempts: int
    average_latest_student_score: float | None
    students: list[CourseStudentPerformanceRead]
    attempts: list[CourseQuizAttemptRead]
