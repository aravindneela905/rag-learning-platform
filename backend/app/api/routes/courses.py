"""Course creation, discovery, and student enrollment endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.api.routes.documents import get_ingestion_service
from app.database.session import get_db
from app.models.entities import (
    AttemptAnswer,
    ChatMessage,
    ChatSession,
    Chunk,
    Course,
    Document,
    Enrollment,
    Question,
    Quiz,
    QuizAttempt,
    User,
    utc_now,
)
from app.schemas.courses import (
    AvailableCourseRead,
    CourseAnalyticsRead,
    CourseCreateRequest,
    CourseLifecycleRead,
    CourseQuizAttemptRead,
    CourseRead,
    CourseStudentPerformanceRead,
    TeacherCourseRead,
    CourseUpdateRequest,
)
from app.services.ingestion import DocumentIngestionService


router = APIRouter(prefix="/courses", tags=["courses"])
DatabaseSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.post("", response_model=CourseRead, status_code=status.HTTP_201_CREATED)
def create_course(body: CourseCreateRequest, current_user: CurrentUser, db: DatabaseSession) -> Course:
    _require_role(current_user, "teacher", "Only teachers can create courses")
    course = Course(
        title=body.title,
        description=body.description,
        teacher_id=current_user.id,
    )
    db.add(course)
    try:
        db.commit()
        db.refresh(course)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Course service is temporarily unavailable") from exc
    return course


@router.patch("/{course_id}", response_model=CourseRead)
def update_course(
    course_id: str,
    body: CourseUpdateRequest,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> Course:
    course = _owned_teacher_course(db, course_id, current_user)
    if "title" in body.model_fields_set:
        course.title = body.title
    if "description" in body.model_fields_set:
        course.description = body.description
    try:
        db.commit()
        db.refresh(course)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Course service is temporarily unavailable") from exc
    return course


@router.post("/{course_id}/archive", response_model=CourseLifecycleRead)
def archive_course(course_id: str, current_user: CurrentUser, db: DatabaseSession) -> Course:
    course = _owned_teacher_course(db, course_id, current_user)
    if course.archived_at is not None:
        raise HTTPException(status_code=409, detail="Course is already archived")
    try:
        result = db.execute(
            update(Course)
            .where(
                Course.id == course.id,
                Course.teacher_id == current_user.id,
                Course.archived_at.is_(None),
            )
            .values(archived_at=utc_now())
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="Course is already archived")
        db.commit()
        db.refresh(course)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Course service is temporarily unavailable") from exc
    return course


@router.post("/{course_id}/restore", response_model=CourseLifecycleRead)
def restore_course(course_id: str, current_user: CurrentUser, db: DatabaseSession) -> Course:
    course = _owned_teacher_course(db, course_id, current_user)
    if course.archived_at is None:
        raise HTTPException(status_code=409, detail="Course is already active")
    try:
        result = db.execute(
            update(Course)
            .where(
                Course.id == course.id,
                Course.teacher_id == current_user.id,
                Course.archived_at.is_not(None),
            )
            .values(archived_at=None)
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="Course is already active")
        db.commit()
        db.refresh(course)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Course service is temporarily unavailable") from exc
    return course


@router.delete("/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def permanently_delete_course(
    course_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
    ingestion_service: Annotated[DocumentIngestionService, Depends(get_ingestion_service)],
) -> Response:
    """Delete only an empty course; refuse to cascade-delete learning history."""
    _require_role(current_user, "teacher", "Only teachers can delete courses")

    # Take a SQLite write reservation before checking related rows, preventing a
    # concurrent upload/enrollment from racing the empty-course check.
    try:
        db.execute(text("BEGIN IMMEDIATE"))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Course service is temporarily unavailable") from exc

    course = db.get(Course, course_id)
    if course is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        db.rollback()
        raise HTTPException(status_code=403, detail="You do not own this course")

    related_records = (
        (Enrollment, Enrollment.course_id == course.id),
        (Document, Document.course_id == course.id),
        (Chunk, Chunk.document_id.in_(select(Document.id).where(Document.course_id == course.id))),
        (Quiz, Quiz.course_id == course.id),
        (Question, Question.quiz_id.in_(select(Quiz.id).where(Quiz.course_id == course.id))),
        (QuizAttempt, QuizAttempt.quiz_id.in_(select(Quiz.id).where(Quiz.course_id == course.id))),
        (
            AttemptAnswer,
            AttemptAnswer.attempt_id.in_(
                select(QuizAttempt.id)
                .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
                .where(Quiz.course_id == course.id)
            ),
        ),
        (ChatSession, ChatSession.course_id == course.id),
        (
            ChatMessage,
            ChatMessage.session_id.in_(
                select(ChatSession.id).where(ChatSession.course_id == course.id)
            ),
        ),
    )
    try:
        has_related_records = any(
            db.scalar(select(model.id).where(predicate).limit(1)) is not None
            for model, predicate in related_records
        )
        vector_count = ingestion_service.vector_store.count_course_chunks(course.id)
        if has_related_records or vector_count:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail="This course has learning history or indexed content and cannot be permanently deleted. Archive it instead.",
            )

        db.delete(course)
        db.commit()
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Course deletion could not be verified or completed; no course data was intentionally removed.",
        ) from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/mine", response_model=list[TeacherCourseRead])
def list_my_courses(current_user: CurrentUser, db: DatabaseSession) -> list[Course]:
    _require_role(current_user, "teacher", "Only teachers can view their courses")
    return list(
        db.scalars(
            select(Course)
            .where(Course.teacher_id == current_user.id)
            .order_by(Course.created_at.desc(), Course.id)
        ).all()
    )


@router.get("/available", response_model=list[AvailableCourseRead])
def list_available_courses(current_user: CurrentUser, db: DatabaseSession) -> list[AvailableCourseRead]:
    _require_role(current_user, "student", "Only students can browse courses")
    rows = db.execute(
        select(Course, Enrollment.id)
        .outerjoin(
            Enrollment,
            and_(
                Enrollment.course_id == Course.id,
                Enrollment.student_id == current_user.id,
                Enrollment.removed_at.is_(None),
            ),
        )
        # The shared catalog also supplies a student's existing course list.
        # Archived courses remain present only for students with active enrollment.
        .where(or_(Course.archived_at.is_(None), Enrollment.id.is_not(None)))
        .order_by(Course.created_at.desc(), Course.id)
    ).all()
    return [
        AvailableCourseRead(
            id=course.id,
            title=course.title,
            description=course.description,
            created_at=course.created_at,
            is_enrolled=enrollment_id is not None,
        )
        for course, enrollment_id in rows
    ]


@router.get("/{course_id}/analytics", response_model=CourseAnalyticsRead)
def get_course_analytics(
    course_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
    quiz_id: str | None = Query(default=None, min_length=1, max_length=32),
    student_id: str | None = Query(default=None, min_length=1, max_length=32),
) -> CourseAnalyticsRead:
    """Return submitted-quiz performance summaries for an owned course.

    Student averages weight each submitted attempt equally. The course average
    weights each enrolled student's latest submitted score equally; students
    without a scored submission are included in the roster but excluded from
    that average. Equal submission timestamps use attempt ID as a stable tie-breaker.
    """
    _require_role(current_user, "teacher", "Only teachers can view course analytics")
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")

    if quiz_id is not None and db.scalar(
        select(Quiz.id).where(
            Quiz.id == quiz_id,
            Quiz.course_id == course.id,
            Quiz.status == "published",
        )
    ) is None:
        raise HTTPException(status_code=404, detail="Published quiz not found in this course")
    if student_id is not None and db.scalar(
        select(Enrollment.id).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == student_id,
        )
    ) is None:
        raise HTTPException(status_code=404, detail="Enrolled student not found in this course")

    submitted_attempts = (
        select(
            QuizAttempt.student_id.label("student_id"),
            QuizAttempt.quiz_id.label("quiz_id"),
            QuizAttempt.score.label("score"),
            QuizAttempt.submitted_at.label("submitted_at"),
            func.row_number()
            .over(
                partition_by=QuizAttempt.student_id,
                order_by=(QuizAttempt.submitted_at.desc(), QuizAttempt.id.desc()),
            )
            .label("attempt_rank"),
        )
        .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
        .join(User, User.id == QuizAttempt.student_id)
        # Keep removed enrollments in the historical aggregates; the active
        # roster below applies the removed_at IS NULL condition separately.
        .join(
            Enrollment,
            and_(
                Enrollment.course_id == Quiz.course_id,
                Enrollment.student_id == QuizAttempt.student_id,
            ),
        )
        .where(
            Quiz.course_id == course.id,
            Quiz.status == "published",
            QuizAttempt.submitted_at.is_not(None),
            User.role == "student",
        )
        .cte("submitted_attempts")
    )
    student_stats = (
        select(
            submitted_attempts.c.student_id,
            func.count(func.distinct(submitted_attempts.c.quiz_id)).label(
                "published_quizzes_attempted"
            ),
            func.count().label("submitted_attempt_count"),
            func.avg(submitted_attempts.c.score).label("average_score"),
            func.max(submitted_attempts.c.submitted_at).label("most_recent_submission"),
        )
        .group_by(submitted_attempts.c.student_id)
        .subquery()
    )
    latest_attempt = (
        select(submitted_attempts.c.student_id, submitted_attempts.c.score)
        .where(submitted_attempts.c.attempt_rank == 1)
        .subquery()
    )
    student_rows = db.execute(
        select(
            User.id.label("student_id"),
            User.full_name,
            User.email,
            Enrollment.created_at.label("enrolled_at"),
            student_stats.c.published_quizzes_attempted,
            student_stats.c.submitted_attempt_count,
            student_stats.c.average_score,
            student_stats.c.most_recent_submission,
            latest_attempt.c.score.label("latest_score"),
        )
        .join(Enrollment, Enrollment.student_id == User.id)
        .outerjoin(student_stats, student_stats.c.student_id == User.id)
        .outerjoin(latest_attempt, latest_attempt.c.student_id == User.id)
        .where(
            Enrollment.course_id == course.id,
            Enrollment.removed_at.is_(None),
            User.role == "student",
        )
        .order_by(User.email, User.id)
    ).all()

    answer_totals = (
        select(
            AttemptAnswer.attempt_id.label("attempt_id"),
            func.coalesce(func.sum(AttemptAnswer.points_awarded), 0).label("score"),
        )
        .join(QuizAttempt, QuizAttempt.id == AttemptAnswer.attempt_id)
        .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
        .where(
            Quiz.course_id == course.id,
            Quiz.status == "published",
            QuizAttempt.submitted_at.is_not(None),
        )
        .group_by(AttemptAnswer.attempt_id)
        .subquery()
    )
    question_count = (
        select(func.count(Question.id))
        .where(Question.quiz_id == Quiz.id)
        .scalar_subquery()
    )
    # Attempt history includes every retained enrollment, including soft-removed
    # students. Do not apply removed_at IS NULL to this history query.
    attempt_statement = (
        select(
            QuizAttempt.student_id,
            User.full_name,
            User.email,
            Quiz.id.label("quiz_id"),
            Quiz.title.label("quiz_title"),
            Course.title.label("course_title"),
            func.coalesce(answer_totals.c.score, 0).label("score"),
            question_count.label("total_marks"),
            QuizAttempt.submitted_at,
        )
        .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
        .join(Course, Course.id == Quiz.course_id)
        .join(
            Enrollment,
            and_(
                Enrollment.course_id == Quiz.course_id,
                Enrollment.student_id == QuizAttempt.student_id,
            ),
        )
        .join(User, User.id == QuizAttempt.student_id)
        .outerjoin(answer_totals, answer_totals.c.attempt_id == QuizAttempt.id)
        .where(
            Quiz.course_id == course.id,
            Quiz.status == "published",
            QuizAttempt.submitted_at.is_not(None),
            User.role == "student",
        )
    )
    if quiz_id is not None:
        attempt_statement = attempt_statement.where(Quiz.id == quiz_id)
    if student_id is not None:
        attempt_statement = attempt_statement.where(QuizAttempt.student_id == student_id)
    attempt_rows = db.execute(
        attempt_statement.order_by(QuizAttempt.submitted_at.desc(), QuizAttempt.id.desc())
    ).all()

    students = [
        CourseStudentPerformanceRead(
            student_id=row.student_id,
            full_name=row.full_name,
            email=row.email,
            enrollment_status="enrolled",
            enrolled_at=row.enrolled_at,
            published_quizzes_attempted=row.published_quizzes_attempted or 0,
            submitted_attempts=row.submitted_attempt_count or 0,
            latest_score=row.latest_score,
            average_score=row.average_score,
            most_recent_submission=row.most_recent_submission,
        )
        for row in student_rows
    ]
    latest_scores = [student.latest_score for student in students if student.latest_score is not None]
    historical_student_count = db.scalar(
        select(func.count(func.distinct(submitted_attempts.c.student_id)))
    ) or 0
    historical_attempt_count = db.scalar(
        select(func.count()).select_from(submitted_attempts)
    ) or 0
    return CourseAnalyticsRead(
        course_id=course.id,
        total_enrolled_students=len(students),
        unique_students_attempted=historical_student_count,
        students_without_attempts=sum(student.submitted_attempts == 0 for student in students),
        total_published_quizzes=db.scalar(
            select(func.count(Quiz.id)).where(
                Quiz.course_id == course.id,
                Quiz.status == "published",
            )
        ) or 0,
        total_submitted_attempts=historical_attempt_count,
        average_latest_student_score=(
            sum(latest_scores) / len(latest_scores) if latest_scores else None
        ),
        students=students,
        attempts=[
            CourseQuizAttemptRead(
                student_id=row.student_id,
                student_full_name=row.full_name,
                student_email=row.email,
                quiz_id=row.quiz_id,
                quiz_title=row.quiz_title,
                course_title=row.course_title,
                score=float(row.score),
                total_marks=row.total_marks,
                submitted_at=row.submitted_at,
            )
            for row in attempt_rows
        ],
    )


@router.delete(
    "/{course_id}/enrollments/{student_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a student from an owned course while preserving history",
)
def remove_student_from_course(
    course_id: str,
    student_id: str,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> None:
    _require_role(current_user, "teacher", "Only teachers can remove students from courses")
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != current_user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")

    enrollment = db.scalar(
        select(Enrollment).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == student_id,
        )
    )
    if enrollment is None:
        raise HTTPException(status_code=404, detail="Enrollment not found")
    if enrollment.removed_at is not None:
        raise HTTPException(status_code=409, detail="Student is already removed from this course")

    enrollment.removed_at = utc_now()
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Enrollment service is temporarily unavailable") from exc


@router.post(
    "/{course_id}/enroll",
    response_model=AvailableCourseRead,
    status_code=status.HTTP_201_CREATED,
)
def enroll_in_course(course_id: str, current_user: CurrentUser, db: DatabaseSession) -> AvailableCourseRead:
    _require_role(current_user, "student", "Only students can enroll in courses")
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.archived_at is not None:
        raise HTTPException(status_code=409, detail="Archived courses are not accepting new enrollments")

    enrollment = db.scalar(
        select(Enrollment).where(
            Enrollment.course_id == course.id,
            Enrollment.student_id == current_user.id,
        )
    )
    if enrollment is not None:
        if enrollment.removed_at is None:
            raise HTTPException(status_code=409, detail="You are already enrolled in this course")
        enrollment.removed_at = None
        try:
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise HTTPException(status_code=503, detail="Enrollment service is temporarily unavailable") from exc
        return AvailableCourseRead(
            id=course.id,
            title=course.title,
            description=course.description,
            created_at=course.created_at,
            is_enrolled=True,
        )

    db.add(Enrollment(course_id=course.id, student_id=current_user.id))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # A competing enrollment may have committed after the initial lookup.
        if db.scalar(
            select(Enrollment.id).where(
                Enrollment.course_id == course.id,
                Enrollment.student_id == current_user.id,
            )
        ) is not None:
            raise HTTPException(status_code=409, detail="You are already enrolled in this course") from exc
        if db.get(Course, course.id) is None:
            raise HTTPException(status_code=404, detail="Course not found") from exc
        raise HTTPException(status_code=503, detail="Enrollment service is temporarily unavailable") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Enrollment service is temporarily unavailable") from exc

    return AvailableCourseRead(
        id=course.id,
        title=course.title,
        description=course.description,
        created_at=course.created_at,
        is_enrolled=True,
    )


def _require_role(user: User, role: str, detail: str) -> None:
    if user.role != role:
        raise HTTPException(status_code=403, detail=detail)


def _owned_teacher_course(db: Session, course_id: str, user: User) -> Course:
    _require_role(user, "teacher", "Only teachers can manage courses")
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found")
    if course.teacher_id != user.id:
        raise HTTPException(status_code=403, detail="You do not own this course")
    return course
