"""Teacher quiz generation and student quiz attempts."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai_services.embeddings import EmbeddingModelLoadError
from app.ai_services.ollama_provider import OllamaLLMProvider
from app.api.dependencies import get_current_user
from app.api.routes.documents import get_retrieval_service
from app.core.config import settings
from app.database.session import get_db
from app.models.entities import (
    AttemptAnswer,
    Course,
    Document,
    Enrollment,
    Question,
    Quiz,
    QuizAttempt,
    User,
    new_id,
    utc_now,
)
from app.schemas.quizzes import (
    QuizAttemptRead,
    QuizAttemptSummaryRead,
    QuizAttemptReviewQuestionRead,
    QuizAttemptSubmitRequest,
    QuizGenerateRequest,
    QuizSummaryRead,
    StudentQuizQuestionRead,
    StudentQuizRead,
    TeacherQuizQuestionRead,
    TeacherQuizRead,
)
from app.services.quiz_generation import (
    InvalidGeneratedQuizError,
    QuizGenerationService,
    QuizSourceUnavailableError,
)
from app.services.chatbot import LLMUnavailableError
from app.services.retrieval import PassageRetrievalService


router = APIRouter(tags=["quizzes"])
logger = logging.getLogger(__name__)
DatabaseSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get(
    "/quiz-attempts",
    response_model=list[QuizAttemptSummaryRead],
    summary="List submitted attempts for the authenticated student",
)
def list_student_quiz_attempts(
    current_user: CurrentUser,
    db: DatabaseSession,
    quiz_id: str | None = Query(default=None, min_length=1, max_length=32),
    course_id: str | None = Query(default=None, min_length=1, max_length=32),
) -> list[QuizAttemptSummaryRead]:
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can list quiz attempts")

    if quiz_id is not None:
        quiz = db.get(Quiz, quiz_id)
        if quiz is None:
            raise HTTPException(status_code=404, detail="Quiz not found")
        _enrolled_student_course(db, quiz.course_id, current_user)
        if course_id is not None and quiz.course_id != course_id:
            raise HTTPException(status_code=404, detail="Quiz not found")
    if course_id is not None:
        _enrolled_student_course(db, course_id, current_user)

    question_count = (
        select(func.count(Question.id))
        .where(Question.quiz_id == Quiz.id)
        .scalar_subquery()
    )
    statement = (
        select(QuizAttempt, Quiz, question_count.label("total_questions"))
        .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
        .join(
            Enrollment,
            and_(
                Enrollment.course_id == Quiz.course_id,
                Enrollment.student_id == current_user.id,
                Enrollment.removed_at.is_(None),
            ),
        )
        .where(
            QuizAttempt.student_id == current_user.id,
            QuizAttempt.submitted_at.is_not(None),
        )
    )
    if quiz_id is not None:
        statement = statement.where(QuizAttempt.quiz_id == quiz_id)
    if course_id is not None:
        statement = statement.where(Quiz.course_id == course_id)

    rows = db.execute(
        statement.order_by(QuizAttempt.submitted_at.desc(), QuizAttempt.id)
    ).all()
    return [
        QuizAttemptSummaryRead(
            id=attempt.id,
            quiz_id=quiz.id,
            quiz_title=quiz.title,
            score=attempt.score or 0.0,
            total_questions=count,
            submitted_at=attempt.submitted_at,
        )
        for attempt, quiz, count in rows
    ]


def get_quiz_generation_service(
    retrieval_service: Annotated[PassageRetrievalService, Depends(get_retrieval_service)],
) -> QuizGenerationService:
    return QuizGenerationService(
        retrieval_service=retrieval_service,
        llm_provider=OllamaLLMProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            timeout_seconds=settings.ollama_timeout_seconds,
        ),
    )


@router.post(
    "/courses/{course_id}/quizzes/generate",
    response_model=TeacherQuizRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a draft quiz from an owned course's PDF materials",
)
def generate_course_quiz(
    course_id: str,
    body: QuizGenerateRequest,
    current_user: CurrentUser,
    db: DatabaseSession,
    quiz_service: Annotated[QuizGenerationService, Depends(get_quiz_generation_service)],
) -> TeacherQuizRead:
    course = _owned_teacher_course(db, course_id, current_user)
    if body.mode == "all":
        document_ids = list(
            db.scalars(
                select(Document.id)
                .where(
                    Document.course_id == course.id,
                    Document.status == "ready",
                )
                .order_by(Document.id)
            ).all()
        )
    else:
        requested_ids = body.document_ids or []
        requested_id_set = set(requested_ids)
        documents = db.scalars(
            select(Document).where(
                Document.course_id == course.id,
                Document.status == "ready",
                Document.uploaded_by == current_user.id,
                Document.id.in_(requested_id_set),
            )
        ).all()
        documents_by_id = {document.id: document for document in documents}
        if set(documents_by_id) != requested_id_set:
            raise HTTPException(
                status_code=422,
                detail="One or more selected documents are not available in this course",
            )
        document_ids = [documents_by_id[document_id].id for document_id in requested_ids]

    try:
        quiz = quiz_service.generate_draft(
            db,
            course=course,
            teacher_id=current_user.id,
            title=body.title,
            question_count=body.question_count,
            document_ids=document_ids,
        )
    except QuizSourceUnavailableError as exc:
        detail = (
            "No eligible chunks were found in the selected PDFs"
            if body.mode != "all"
            else "No ready PDF material is available for this course"
        )
        raise HTTPException(status_code=422, detail=detail) from exc
    except InvalidGeneratedQuizError as exc:
        logger.warning(
            "Ollama quiz validation failed: course_id=%s mode=%s requested_question_count=%d "
            "retrieved_chunk_count=%d selected_document_count=%d category=%s validation_error=%s",
            course.id,
            body.mode,
            body.question_count,
            exc.retrieved_chunk_count,
            exc.selected_document_count,
            exc.category,
            str(exc),
        )
        raise HTTPException(status_code=502, detail="The local model returned an invalid quiz; no draft was saved") from exc
    except LLMUnavailableError as exc:
        logger.warning(
            "Quiz generation unavailable: failure_category=provider_unavailable exception_class=%s",
            type(exc).__name__,
        )
        raise HTTPException(status_code=503, detail="Local quiz generation is temporarily unavailable") from exc
    except EmbeddingModelLoadError as exc:
        logger.warning(
            "Quiz generation unavailable: failure_category=retrieval_unavailable exception_class=%s",
            type(exc).__name__,
        )
        raise HTTPException(status_code=503, detail="Local retrieval is temporarily unavailable") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("Could not generate quiz for course %s", course.id)
        raise HTTPException(status_code=503, detail="Quiz generation is temporarily unavailable") from exc
    return _teacher_quiz_read(db, quiz)


@router.get(
    "/courses/{course_id}/quizzes",
    response_model=list[QuizSummaryRead],
    summary="List quizzes available to the authenticated course member",
)
def list_course_quizzes(
    course_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> list[QuizSummaryRead]:
    if current_user.role == "teacher":
        course = _owned_teacher_course(db, course_id, current_user)
        quiz_filter = (Quiz.course_id == course.id) & (Quiz.created_by == current_user.id)
    elif current_user.role == "student":
        course = _enrolled_student_course(db, course_id, current_user)
        quiz_filter = (Quiz.course_id == course.id) & (Quiz.status == "published")
    else:
        raise HTTPException(status_code=403, detail="This account cannot access course quizzes")

    question_count = (
        select(func.count(Question.id))
        .where(Question.quiz_id == Quiz.id)
        .scalar_subquery()
    )
    rows = db.execute(
        select(Quiz, question_count.label("question_count"))
        .where(quiz_filter)
        .order_by(Quiz.created_at.desc(), Quiz.id)
    ).all()
    return [
        QuizSummaryRead(
            id=quiz.id,
            course_id=quiz.course_id,
            title=quiz.title,
            status=quiz.status,
            created_at=quiz.created_at,
            question_count=count,
        )
        for quiz, count in rows
    ]


@router.get(
    "/quizzes/{quiz_id}",
    response_model=TeacherQuizRead | StudentQuizRead,
    summary="Read an owned teacher quiz or an enrolled student's published quiz",
)
def read_quiz(quiz_id: str, current_user: CurrentUser, db: DatabaseSession):
    quiz = db.get(Quiz, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    questions = _quiz_questions(db, quiz.id)
    if current_user.role == "teacher":
        _owned_teacher_quiz(db, quiz, current_user)
        return _as_teacher_quiz(quiz, questions)
    if current_user.role == "student":
        _enrolled_student_course(db, quiz.course_id, current_user)
        if quiz.status != "published":
            raise HTTPException(status_code=404, detail="Quiz not found")
        return _as_student_quiz(quiz, questions)
    raise HTTPException(status_code=403, detail="This account cannot access quizzes")


@router.post(
    "/quizzes/{quiz_id}/publish",
    response_model=TeacherQuizRead,
    summary="Publish an owned draft quiz",
)
def publish_quiz(quiz_id: str, current_user: CurrentUser, db: DatabaseSession) -> TeacherQuizRead:
    quiz = db.get(Quiz, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    _owned_teacher_quiz(db, quiz, current_user)
    if quiz.status != "draft":
        raise HTTPException(status_code=409, detail="Only draft quizzes can be published")
    questions = _quiz_questions(db, quiz.id)
    if not questions:
        raise HTTPException(status_code=409, detail="An empty quiz cannot be published")
    supplied_chunk_ids = {
        chunk_id
        for question in questions
        if isinstance(question.source_chunk_ids, list)
        for chunk_id in question.source_chunk_ids
        if isinstance(chunk_id, str)
    }
    try:
        if any(question.question_type != "mcq" for question in questions):
            raise InvalidGeneratedQuizError("Generated question has an invalid response shape")
        QuizGenerationService._validate_generated_questions(
            {
                "questions": [
                    {
                        "question_text": question.question_text,
                        "options": question.options,
                        "correct_option_id": question.correct_answer,
                        "explanation": question.explanation,
                        "source_chunk_ids": question.source_chunk_ids,
                    }
                    for question in questions
                ]
            },
            len(questions),
            supplied_chunk_ids,
        )
    except InvalidGeneratedQuizError as exc:
        raise HTTPException(
            status_code=409,
            detail="This quiz is incomplete or invalid and cannot be published",
        ) from exc
    quiz.status = "published"
    try:
        db.commit()
        db.refresh(quiz)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Quiz could not be published") from exc
    return _teacher_quiz_read(db, quiz)


@router.post(
    "/quizzes/{quiz_id}/attempts",
    response_model=QuizAttemptRead,
    status_code=status.HTTP_201_CREATED,
    summary="Submit an attempt for a published course quiz",
)
def submit_quiz_attempt(
    quiz_id: str,
    body: QuizAttemptSubmitRequest,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> QuizAttemptRead:
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can submit quiz attempts")
    quiz = db.get(Quiz, quiz_id)
    if quiz is None or quiz.status != "published":
        raise HTTPException(status_code=404, detail="Published quiz not found")
    _enrolled_student_course(db, quiz.course_id, current_user)
    questions = _quiz_questions(db, quiz.id)
    if not questions:
        raise HTTPException(status_code=409, detail="Quiz has no questions")

    submitted = {answer.question_id: answer.option_id for answer in body.answers}
    expected_question_ids = {question.id for question in questions}
    if len(submitted) != len(body.answers) or set(submitted) != expected_question_ids:
        raise HTTPException(status_code=422, detail="Submit exactly one answer for every quiz question")

    answer_rows = []
    correct_count = 0
    for question in questions:
        option_id = submitted[question.id]
        if not isinstance(question.options, list):
            raise HTTPException(status_code=409, detail="Quiz contains invalid options")
        option_ids = {option.get("id") for option in question.options if isinstance(option, dict)}
        if option_id not in option_ids:
            raise HTTPException(status_code=422, detail="An answer references an invalid option")
        is_correct = option_id == question.correct_answer
        correct_count += int(is_correct)
        answer_rows.append(
            AttemptAnswer(
                id=new_id(),
                question_id=question.id,
                answer=option_id,
                is_correct=is_correct,
                points_awarded=1.0 if is_correct else 0.0,
            )
        )

    submitted_at = utc_now()
    attempt = QuizAttempt(
        id=new_id(),
        quiz_id=quiz.id,
        student_id=current_user.id,
        started_at=submitted_at,
        submitted_at=submitted_at,
        score=correct_count / len(questions) * 100.0,
    )
    db.add(attempt)
    try:
        db.flush()
        for answer_row in answer_rows:
            answer_row.attempt_id = attempt.id
        db.add_all(answer_rows)
        db.commit()
        db.refresh(attempt)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Quiz attempt could not be saved") from exc
    return _attempt_review(attempt, questions, answer_rows, correct_count)


@router.get(
    "/quizzes/{quiz_id}/attempts/{attempt_id}",
    response_model=QuizAttemptRead,
    summary="Read the authenticated student's submitted quiz attempt",
)
def read_quiz_attempt(
    quiz_id: str,
    attempt_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> QuizAttemptRead:
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can read student attempts")
    quiz = db.get(Quiz, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    _enrolled_student_course(db, quiz.course_id, current_user)
    attempt = db.scalar(
        select(QuizAttempt).where(
            QuizAttempt.id == attempt_id,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.student_id == current_user.id,
            QuizAttempt.submitted_at.is_not(None),
        )
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Quiz attempt not found")
    questions = _quiz_questions(db, quiz.id)
    answers = db.scalars(
        select(AttemptAnswer)
        .where(AttemptAnswer.attempt_id == attempt.id)
    ).all()
    correct_count = sum(bool(answer.is_correct) for answer in answers)
    return _attempt_review(attempt, questions, answers, correct_count)


def _owned_teacher_course(db: Session, course_id: str, user: User) -> Course:
    if user.role != "teacher":
        raise HTTPException(status_code=403, detail="Only teachers can manage quizzes")
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")
    return course


def _owned_teacher_quiz(db: Session, quiz: Quiz, user: User) -> Course:
    course = _owned_teacher_course(db, quiz.course_id, user)
    if quiz.created_by != user.id:
        raise HTTPException(status_code=403, detail="You do not own this quiz")
    return course


def _enrolled_student_course(db: Session, course_id: str, user: User) -> Course:
    if user.role != "student":
        raise HTTPException(status_code=403, detail="Only enrolled students can access quizzes")
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    enrollment_id = db.scalar(
        select(Enrollment.id).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == user.id,
            Enrollment.removed_at.is_(None),
        )
    )
    if enrollment_id is None:
        raise HTTPException(status_code=403, detail="You are not enrolled in this course")
    return course


def _quiz_questions(db: Session, quiz_id: str) -> list[Question]:
    return list(
        db.scalars(
            select(Question).where(Question.quiz_id == quiz_id).order_by(Question.position, Question.id)
        ).all()
    )


def _quiz_summary(quiz: Quiz, questions: list[Question]) -> QuizSummaryRead:
    return QuizSummaryRead(
        id=quiz.id,
        course_id=quiz.course_id,
        title=quiz.title,
        status=quiz.status,
        created_at=quiz.created_at,
        question_count=len(questions),
    )


def _as_teacher_quiz(quiz: Quiz, questions: list[Question]) -> TeacherQuizRead:
    return TeacherQuizRead(
        **_quiz_summary(quiz, questions).model_dump(),
        source_document_ids=quiz.source_document_ids or [],
        questions=[
            TeacherQuizQuestionRead(
                id=question.id,
                position=question.position,
                question_text=question.question_text,
                options=question.options,
                correct_option_id=question.correct_answer,
                explanation=question.explanation or "",
                source_chunk_ids=question.source_chunk_ids or [],
            )
            for question in questions
        ],
    )


def _as_student_quiz(quiz: Quiz, questions: list[Question]) -> StudentQuizRead:
    return StudentQuizRead(
        **_quiz_summary(quiz, questions).model_dump(),
        questions=[
            StudentQuizQuestionRead(
                id=question.id,
                position=question.position,
                question_text=question.question_text,
                options=question.options,
            )
            for question in questions
        ],
    )


def _teacher_quiz_read(db: Session, quiz: Quiz) -> TeacherQuizRead:
    return _as_teacher_quiz(quiz, _quiz_questions(db, quiz.id))


def _attempt_review(
    attempt: QuizAttempt,
    questions: list[Question],
    answers: list[AttemptAnswer],
    correct_count: int,
) -> QuizAttemptRead:
    answers_by_question = {answer.question_id: answer for answer in answers}
    review = []
    for question in questions:
        answer = answers_by_question.get(question.id)
        if answer is None:
            continue
        review.append(
            QuizAttemptReviewQuestionRead(
                question_id=question.id,
                position=question.position,
                question_text=question.question_text,
                options=question.options,
                selected_option_id=answer.answer,
                correct_option_id=question.correct_answer,
                is_correct=bool(answer.is_correct),
                explanation=question.explanation or "",
            )
        )
    return QuizAttemptRead(
        id=attempt.id,
        quiz_id=attempt.quiz_id,
        score=attempt.score or 0.0,
        correct_count=correct_count,
        total_questions=len(questions),
        submitted_at=attempt.submitted_at or attempt.started_at,
        questions=review,
    )
