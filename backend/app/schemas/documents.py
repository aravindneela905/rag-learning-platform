"""Response schemas for uploaded documents and extracted PDF text."""

from datetime import datetime

from pydantic import BaseModel


class DocumentUploadRead(BaseModel):
    id: str
    course_id: str
    original_name: str
    status: str
    pages_extracted: int
    characters_extracted: int
    created_at: datetime


class CourseDocumentRead(BaseModel):
    id: str
    course_id: str
    original_name: str
    status: str
    created_at: datetime


class ExtractedPageRead(BaseModel):
    page_number: int
    text: str


class ExtractedDocumentTextRead(BaseModel):
    document_id: str
    original_name: str
    pages: list[ExtractedPageRead]
