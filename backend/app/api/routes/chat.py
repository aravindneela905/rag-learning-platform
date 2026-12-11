"""Authenticated course-scoped chat sessions and messages."""

import logging
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.ai_services.ollama_provider import OllamaLLMProvider
from app.api.dependencies import get_current_user
from app.core.config import settings
from app.database.session import get_db
from app.models.entities import ChatMessage, ChatSession, Course, Enrollment, User
from app.schemas.chat import (
    ChatAssistantResponse,
    ChatHistoryRead,
    ChatMessageCreateRequest,
    ChatMessageRead,
    ChatSessionCreateRequest,
    ChatSessionListRead,
    ChatSessionRead,
)
from app.services.chatbot import (
    DEFAULT_CHAT_HISTORY_PAGE_SIZE,
    MAX_CHAT_HISTORY_PAGE_SIZE,
    ChatHistoryCursorError,
    ChatbotService,
    LLMUnavailableError,
)


router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger(__name__)
DatabaseSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@lru_cache(maxsize=1)
def get_chatbot_service() -> ChatbotService:
    """Shared chatbot service; tests may override this provider boundary."""
    return ChatbotService(
        llm_provider=OllamaLLMProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            timeout_seconds=settings.ollama_timeout_seconds,
        )
    )


@router.post(
    "/sessions",
    response_model=ChatSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a chat session in an accessible course",
)
def create_chat_session(
    body: ChatSessionCreateRequest,
    current_user: CurrentUser,
    db: DatabaseSession,
    chatbot: Annotated[ChatbotService, Depends(get_chatbot_service)],
) -> ChatSession:
    course = _authorized_course(db, body.course_id, current_user)
    try:
        return chatbot.create_session(db, user_id=current_user.id, course_id=course.id)
    except Exception as exc:
        db.rollback()
        logger.exception("Could not create chat session for course %s", course.id)
        raise HTTPException(status_code=503, detail="Chat session service is temporarily unavailable") from exc


@router.get(
    "/sessions",
    response_model=list[ChatSessionListRead],
    summary="List the authenticated user's authorized chat sessions",
)
def list_chat_sessions(
    current_user: CurrentUser,
    db: DatabaseSession,
    course_id: str | None = Query(default=None, min_length=1, max_length=32),
) -> list[ChatSessionListRead]:
    if course_id is not None:
        course = _authorized_course(db, course_id, current_user)
        course_filter = ChatSession.course_id == course.id
    else:
        course_filter = True

    latest_message_at = (
        select(func.max(ChatMessage.created_at))
        .where(ChatMessage.session_id == ChatSession.id)
        .scalar_subquery()
    )
    last_updated_at = func.coalesce(latest_message_at, ChatSession.created_at)
    rows = db.execute(
        select(ChatSession, last_updated_at.label("last_updated_at"))
        .join(Course, Course.id == ChatSession.course_id)
        .outerjoin(
            Enrollment,
            and_(
                Enrollment.course_id == Course.id,
                Enrollment.student_id == current_user.id,
                Enrollment.removed_at.is_(None),
            ),
        )
        .where(
            ChatSession.student_id == current_user.id,
            course_filter,
            or_(Course.teacher_id == current_user.id, Enrollment.id.is_not(None)),
        )
        .order_by(last_updated_at.desc(), ChatSession.created_at.desc(), ChatSession.id.desc())
    ).all()
    return [
        ChatSessionListRead(
            id=session.id,
            course_id=session.course_id,
            created_at=session.created_at,
            last_updated_at=updated_at,
        )
        for session, updated_at in rows
    ]


@router.post(
    "/courses/{course_id}/sessions/{session_id}/messages",
    response_model=ChatAssistantResponse,
    summary="Send a question to an authorized course chat session",
)
def send_chat_message(
    course_id: str,
    session_id: str,
    body: ChatMessageCreateRequest,
    current_user: CurrentUser,
    db: DatabaseSession,
    chatbot: Annotated[ChatbotService, Depends(get_chatbot_service)],
) -> ChatAssistantResponse:
    course = _authorized_course(db, course_id, current_user)
    session = _authorized_session(db, session_id, course.id, current_user.id)
    try:
        user_message, assistant_message = chatbot.send_message(
            db,
            session=session,
            course_id=course.id,
            question=body.question,
        )
    except LLMUnavailableError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Chat language-model service is not configured",
        ) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("Could not answer chat message in session %s", session.id)
        raise HTTPException(status_code=503, detail="Chat service is temporarily unavailable") from exc

    return ChatAssistantResponse(
        session_id=session.id,
        user_message_id=user_message.id,
        assistant_message_id=assistant_message.id,
        answer=assistant_message.content,
        citations=assistant_message.citations or [],
        created_at=assistant_message.created_at,
    )


@router.get(
    "/courses/{course_id}/sessions/{session_id}/history",
    response_model=ChatHistoryRead,
    summary="Read authorized course chat history",
)
def read_chat_history(
    course_id: str,
    session_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
    chatbot: Annotated[ChatbotService, Depends(get_chatbot_service)],
    page_size: int = Query(
        default=DEFAULT_CHAT_HISTORY_PAGE_SIZE,
        ge=1,
        le=MAX_CHAT_HISTORY_PAGE_SIZE,
    ),
    before_message_id: str | None = Query(default=None, min_length=1, max_length=32),
) -> ChatHistoryRead:
    course = _authorized_course(db, course_id, current_user)
    session = _authorized_session(db, session_id, course.id, current_user.id)
    try:
        history_page = chatbot.get_history(
            db,
            session=session,
            page_size=page_size,
            before_message_id=before_message_id,
        )
    except ChatHistoryCursorError as exc:
        raise HTTPException(status_code=404, detail="History cursor not found") from exc
    except Exception as exc:
        logger.exception("Could not read chat history for session %s", session.id)
        raise HTTPException(status_code=503, detail="Chat history is temporarily unavailable") from exc
    return ChatHistoryRead(
        session_id=session.id,
        course_id=course.id,
        messages=[
            ChatMessageRead(
                id=message.id,
                role=message.role,
                content=message.content,
                citations=message.citations,
                created_at=message.created_at,
            )
            for message in history_page.messages
        ],
        page_size=page_size,
        has_older=history_page.has_older,
        next_cursor=history_page.next_cursor,
    )


def _authorized_course(db: Session, course_id: str, user: User) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id == user.id:
        return course
    enrolled = db.scalar(
        select(Enrollment.id).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == user.id,
            Enrollment.removed_at.is_(None),
        )
    )
    if not enrolled:
        raise HTTPException(status_code=403, detail="You do not have access to this course")
    return course


def _authorized_session(db: Session, session_id: str, course_id: str, user_id: str) -> ChatSession:
    session = db.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.course_id == course_id,
            ChatSession.student_id == user_id,
        )
    )
    if session is None:
        # Same response for missing, cross-course, or another user's session.
        raise HTTPException(status_code=404, detail="Chat session not found")
    return session
