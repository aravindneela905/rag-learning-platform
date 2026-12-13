"""Authorization and persistence tests for course management endpoints."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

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
    new_id,
    utc_now,
)


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_teacher_can_create_course_owned_by_authenticated_user(client, tokens, actors, db_factory):
    response = client.post(
        "/api/v1/courses",
        headers=_headers(tokens["teacher"]),
        json={"title": "  Biology  ", "description": "  Cell structure  "},
    )

    assert response.status_code == 201
    assert response.json()["title"] == "Biology"
    assert response.json()["description"] == "Cell structure"
    assert "teacher_id" not in response.json()
    with db_factory() as db:
        course = db.get(Course, response.json()["id"])
        assert course.teacher_id == actors["teacher"]


def test_client_cannot_supply_course_owner(client, tokens):
    response = client.post(
        "/api/v1/courses",
        headers=_headers(tokens["teacher"]),
        json={"title": "Biology", "teacher_id": "another-user"},
    )
    assert response.status_code == 422


def test_owner_can_patch_course_and_omitted_fields_remain_unchanged(
    client, db_factory, tokens, actors
):
    with db_factory() as db:
        course = db.get(Course, actors["course"])
        original_id = course.id
        original_teacher_id = course.teacher_id
        original_created_at = course.created_at
        original_description = course.description = "Existing description"
        db.commit()

    response = client.patch(
        f"/api/v1/courses/{actors['course']}",
        headers=_headers(tokens["teacher"]),
        json={"title": "  Updated title  "},
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Updated title"
    assert response.json()["description"] == original_description
    assert response.json()["id"] == original_id
    with db_factory() as db:
        updated = db.get(Course, actors["course"])
        assert updated.teacher_id == original_teacher_id
        assert updated.created_at == original_created_at


def test_owner_can_patch_description_and_explicit_null_clears_it(client, tokens, actors):
    response = client.patch(
        f"/api/v1/courses/{actors['course']}",
        headers=_headers(tokens["teacher"]),
        json={"description": "  New description  "},
    )
    assert response.status_code == 200
    assert response.json()["description"] == "New description"

    response = client.patch(
        f"/api/v1/courses/{actors['course']}",
        headers=_headers(tokens["teacher"]),
        json={"description": None},
    )
    assert response.status_code == 200
    assert response.json()["description"] is None


@pytest.mark.parametrize("body", [{}, {"title": None}, {"title": "  "}, {"other": "value"}])
def test_course_patch_rejects_invalid_or_empty_updates(client, tokens, actors, body):
    response = client.patch(
        f"/api/v1/courses/{actors['course']}",
        headers=_headers(tokens["teacher"]),
        json=body,
    )
    assert response.status_code == 422


def test_owner_can_archive_and_restore_without_changing_student_history_or_analytics(
    client, db_factory, tokens, actors
):
    submitted_at = datetime.now(UTC)
    with db_factory() as db:
        quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="History quiz", status="published",
        )
        question = Question(
            id=new_id(), quiz_id=quiz.id, position=1, question_text="Question?",
            question_type="multiple_choice", options=[{"id": "A", "text": "Answer"}],
            correct_answer="A",
        )
        attempt = QuizAttempt(
            id=new_id(), quiz_id=quiz.id, student_id=actors["enrolled_student"],
            started_at=submitted_at, submitted_at=submitted_at, score=1,
        )
        answer = AttemptAnswer(
            id=new_id(), attempt_id=attempt.id, question_id=question.id,
            answer="A", is_correct=True, points_awarded=1,
        )
        db.add_all([quiz, question, attempt, answer])
        db.commit()

    analytics_before = client.get(
        f"/api/v1/courses/{actors['course']}/analytics", headers=_headers(tokens["teacher"])
    )
    assert analytics_before.status_code == 200
    before_data = analytics_before.json()
    with db_factory() as db:
        enrollment_before = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        enrollment_snapshot = (enrollment_before.id, enrollment_before.removed_at)
        counts_before = {
            "quizzes": db.scalar(select(func.count()).select_from(Quiz).where(Quiz.course_id == actors["course"])),
            "attempts": db.scalar(
                select(func.count()).select_from(QuizAttempt).where(QuizAttempt.quiz_id == quiz.id)
            ),
            "answers": db.scalar(
                select(func.count()).select_from(AttemptAnswer).where(AttemptAnswer.attempt_id == attempt.id)
            ),
        }

    archived = client.post(
        f"/api/v1/courses/{actors['course']}/archive", headers=_headers(tokens["teacher"])
    )
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    analytics_after = client.get(
        f"/api/v1/courses/{actors['course']}/analytics", headers=_headers(tokens["teacher"])
    )
    assert analytics_after.status_code == 200
    assert analytics_after.json() == before_data

    with db_factory() as db:
        enrollment_after = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        assert (enrollment_after.id, enrollment_after.removed_at) == enrollment_snapshot
        assert db.scalar(select(func.count()).select_from(Quiz).where(Quiz.course_id == actors["course"])) == counts_before["quizzes"]
        assert db.scalar(select(func.count()).select_from(QuizAttempt).where(QuizAttempt.quiz_id == quiz.id)) == counts_before["attempts"]
        assert db.scalar(select(func.count()).select_from(AttemptAnswer).where(AttemptAnswer.attempt_id == attempt.id)) == counts_before["answers"]

    restored = client.post(
        f"/api/v1/courses/{actors['course']}/restore", headers=_headers(tokens["teacher"])
    )
    assert restored.status_code == 200
    assert restored.json()["archived_at"] is None


def test_repeated_archive_and_restore_return_conflict(client, tokens, actors):
    path = f"/api/v1/courses/{actors['course']}"
    assert client.post(f"{path}/archive", headers=_headers(tokens["teacher"])).status_code == 200
    assert client.post(f"{path}/archive", headers=_headers(tokens["teacher"])).status_code == 409
    assert client.post(f"{path}/restore", headers=_headers(tokens["teacher"])).status_code == 200
    assert client.post(f"{path}/restore", headers=_headers(tokens["teacher"])).status_code == 409


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PATCH", "", {"title": "Forbidden"}),
        ("POST", "/archive", None),
        ("POST", "/restore", None),
        ("DELETE", "", None),
    ],
)
@pytest.mark.parametrize(
    ("actor", "expected"), [("student", 403), ("other_teacher", 403), (None, 401)]
)
def test_course_lifecycle_operations_enforce_role_and_ownership(
    client, actors, tokens, method, suffix, body, actor, expected
):
    headers = _headers(tokens[actor]) if actor is not None else {}
    response = client.request(
        method,
        f"/api/v1/courses/{actors['course']}{suffix}",
        headers=headers,
        json=body,
    )
    assert response.status_code == expected


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PATCH", "", {"title": "Missing"}),
        ("POST", "/archive", None),
        ("POST", "/restore", None),
        ("DELETE", "", None),
    ],
)
def test_course_lifecycle_operations_return_404_for_missing_course(
    client, tokens, method, suffix, body
):
    response = client.request(
        method,
        f"/api/v1/courses/missing-course{suffix}",
        headers=_headers(tokens["teacher"]),
        json=body,
    )
    assert response.status_code == 404


def test_permanent_delete_succeeds_for_genuinely_empty_course(client, db_factory, tokens, actors):
    with db_factory() as db:
        course = Course(id=new_id(), title="Empty course", teacher_id=actors["teacher"])
        db.add(course)
        db.commit()
        course_id = course.id

    response = client.delete(
        f"/api/v1/courses/{course_id}", headers=_headers(tokens["teacher"])
    )
    assert response.status_code == 204
    with db_factory() as db:
        assert db.get(Course, course_id) is None


@pytest.mark.parametrize("removed", [False, True], ids=["active-enrollment", "soft-removed-enrollment"])
def test_permanent_delete_rejects_all_enrollment_rows(client, db_factory, tokens, actors, removed):
    if removed:
        with db_factory() as db:
            enrollment = db.scalar(
                select(Enrollment).where(
                    Enrollment.course_id == actors["course"],
                    Enrollment.student_id == actors["enrolled_student"],
                )
            )
            enrollment.removed_at = utc_now()
            db.commit()

    response = client.delete(
        f"/api/v1/courses/{actors['course']}", headers=_headers(tokens["teacher"])
    )
    assert response.status_code == 409
    assert "Archive" in response.json()["detail"]


@pytest.mark.parametrize("history_type", [
    "document", "chunk", "quiz", "question", "attempt", "answer",
    "chat_session", "chat_message", "vector",
])
def test_permanent_delete_rejects_course_learning_history(
    client, db_factory, tokens, actors, ingestion_test_double, history_type
):
    with db_factory() as db:
        course = Course(id=new_id(), title=f"Course with {history_type}", teacher_id=actors["teacher"])
        db.add(course)
        db.flush()
        course_id = course.id
        if history_type in {"document", "chunk"}:
            document = Document(
                id=new_id(), course_id=course_id, uploaded_by=actors["teacher"],
                original_name="lesson.pdf", stored_path="unused.pdf", sha256="0" * 64,
                status="ready",
            )
            db.add(document)
            db.flush()
            if history_type == "chunk":
                db.add(Chunk(
                    id=new_id(), document_id=document.id, chunk_index=0,
                    text="Course text", vector_id="chunk-vector",
                ))
        if history_type in {"quiz", "question", "attempt", "answer"}:
            quiz = Quiz(
                id=new_id(), course_id=course_id, created_by=actors["teacher"],
                title="History quiz", status="draft",
            )
            db.add(quiz)
            db.flush()
            if history_type in {"question", "attempt", "answer"}:
                question = Question(
                    id=new_id(), quiz_id=quiz.id, position=1, question_text="Question?",
                    question_type="short_answer",
                )
                db.add(question)
                db.flush()
            if history_type in {"attempt", "answer"}:
                attempt = QuizAttempt(id=new_id(), quiz_id=quiz.id, student_id=actors["enrolled_student"])
                db.add(attempt)
                db.flush()
                if history_type == "answer":
                    db.add(AttemptAnswer(id=new_id(), attempt_id=attempt.id, question_id=question.id))
        if history_type in {"chat_session", "chat_message"}:
            session = ChatSession(id=new_id(), student_id=actors["enrolled_student"], course_id=course_id)
            db.add(session)
            db.flush()
            if history_type == "chat_message":
                db.add(ChatMessage(id=new_id(), session_id=session.id, role="user", content="Help"))
        db.commit()

    if history_type == "vector":
        ingestion_test_double[1].records["orphan-vector"] = {
            "course_id": course_id, "document_id": "missing-document",
            "chunk_index": 0, "page_start": 1, "page_end": 1,
        }

    response = client.delete(
        f"/api/v1/courses/{course_id}", headers=_headers(tokens["teacher"])
    )
    assert response.status_code == 409
    assert "Archive" in response.json()["detail"]
    with db_factory() as db:
        assert db.get(Course, course_id) is not None


def test_course_creation_validates_title_and_description(client, tokens):
    empty_title = client.post(
        "/api/v1/courses", headers=_headers(tokens["teacher"]), json={"title": "  "}
    )
    too_long_title = client.post(
        "/api/v1/courses", headers=_headers(tokens["teacher"]), json={"title": "x" * 201}
    )
    too_long_description = client.post(
        "/api/v1/courses",
        headers=_headers(tokens["teacher"]),
        json={"title": "Valid", "description": "x" * 5001},
    )
    assert empty_title.status_code == 422
    assert too_long_title.status_code == 422
    assert too_long_description.status_code == 422


def test_student_cannot_create_course(client, tokens):
    response = client.post(
        "/api/v1/courses", headers=_headers(tokens["student"]), json={"title": "Not allowed"}
    )
    assert response.status_code == 403


def test_teacher_lists_only_their_courses(client, tokens, actors):
    response = client.get("/api/v1/courses/mine", headers=_headers(tokens["teacher"]))
    assert response.status_code == 200
    assert [course["id"] for course in response.json()] == [actors["course"]]
    assert response.json()[0]["archived_at"] is None


def test_teacher_course_list_reports_archived_state_and_restored_state(client, tokens, actors):
    course_url = f"/api/v1/courses/{actors['course']}"
    assert client.post(f"{course_url}/archive", headers=_headers(tokens["teacher"])).status_code == 200

    archived_list = client.get("/api/v1/courses/mine", headers=_headers(tokens["teacher"]))
    archived_course = next(item for item in archived_list.json() if item["id"] == actors["course"])
    assert archived_course["archived_at"] is not None

    assert client.post(f"{course_url}/restore", headers=_headers(tokens["teacher"])).status_code == 200
    restored_list = client.get("/api/v1/courses/mine", headers=_headers(tokens["teacher"]))
    restored_course = next(item for item in restored_list.json() if item["id"] == actors["course"])
    assert restored_course["archived_at"] is None


def test_teacher_can_read_owned_course_analytics_with_attempt_aggregates(
    client, db_factory, tokens, actors
):
    submitted_at = datetime.now(UTC)
    first_submitted_at = submitted_at - timedelta(days=3)
    second_submitted_at = submitted_at - timedelta(days=2)
    latest_submitted_at = submitted_at - timedelta(days=1)
    with db_factory() as db:
        no_attempt_student = User(
            id=new_id(), email="no-attempt@example.test", password_hash="unused", role="student"
        )
        un_enrolled_student = User(
            id=new_id(), email="not-enrolled@example.test", password_hash="unused", role="student"
        )
        db.add_all([
            no_attempt_student,
            un_enrolled_student,
            Enrollment(course_id=actors["course"], student_id=actors["student"]),
            Enrollment(course_id=actors["course"], student_id=no_attempt_student.id),
        ])
        db.get(User, actors["enrolled_student"]).full_name = "Enrolled Student"
        first_quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Published one", status="published",
        )
        second_quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Published two", status="published",
        )
        draft_quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Draft", status="draft",
        )
        db.add_all([first_quiz, second_quiz, draft_quiz])
        db.flush()

        def attempt(student_id, quiz_id, score, started_at, submitted):
            return QuizAttempt(
                id=new_id(),
                quiz_id=quiz_id,
                student_id=student_id,
                started_at=started_at,
                submitted_at=submitted,
                score=score,
            )

        db.add_all([
            attempt(actors["enrolled_student"], first_quiz.id, 60.0, first_submitted_at, first_submitted_at),
            attempt(actors["enrolled_student"], first_quiz.id, 80.0, second_submitted_at, second_submitted_at),
            attempt(actors["enrolled_student"], second_quiz.id, 90.0, latest_submitted_at, latest_submitted_at),
            attempt(actors["enrolled_student"], second_quiz.id, 100.0, submitted_at, None),
            attempt(actors["enrolled_student"], draft_quiz.id, 100.0, submitted_at, submitted_at),
            attempt(actors["student"], first_quiz.id, 70.0, second_submitted_at, second_submitted_at),
            attempt(un_enrolled_student.id, first_quiz.id, 100.0, submitted_at, submitted_at),
        ])
        db.commit()

    response = client.get(
        f"/api/v1/courses/{actors['course']}/analytics",
        headers=_headers(tokens["teacher"]),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["course_id"] == actors["course"]
    assert body["total_enrolled_students"] == 3
    assert body["unique_students_attempted"] == 2
    assert body["students_without_attempts"] == 1
    assert body["total_published_quizzes"] == 2
    assert body["total_submitted_attempts"] == 4
    assert body["average_latest_student_score"] == 80.0
    enrolled_attempt = next(
        attempt for attempt in body["attempts"]
        if attempt["student_id"] == actors["enrolled_student"]
    )
    assert enrolled_attempt["student_full_name"] == "Enrolled Student"
    students = {student["email"]: student for student in body["students"]}
    enrolled = students["enrolled@example.test"]
    assert enrolled["full_name"] == "Enrolled Student"
    assert enrolled["published_quizzes_attempted"] == 2
    assert enrolled["submitted_attempts"] == 3
    assert enrolled["enrollment_status"] == "enrolled"
    assert enrolled["enrolled_at"]
    assert enrolled["latest_score"] == 90.0
    assert enrolled["average_score"] == pytest.approx(230.0 / 3.0)
    assert datetime.fromisoformat(enrolled["most_recent_submission"]) == latest_submitted_at.replace(
        tzinfo=None
    )
    assert students["student@example.test"]["latest_score"] == 70.0
    no_attempt = students["no-attempt@example.test"]
    assert no_attempt["published_quizzes_attempted"] == 0
    assert no_attempt["latest_score"] is None
    assert no_attempt["average_score"] is None
    assert no_attempt["most_recent_submission"] is None
    assert "not-enrolled@example.test" not in students
    assert all(
        set(student) == {
            "student_id", "full_name", "email", "published_quizzes_attempted", "latest_score",
            "enrollment_status", "enrolled_at", "submitted_attempts", "average_score",
            "most_recent_submission",
        }
        for student in body["students"]
    )


def test_empty_owned_course_analytics_returns_zero_counts(client, db_factory, tokens, actors):
    with db_factory() as db:
        course = Course(id=new_id(), title="Empty course", teacher_id=actors["teacher"])
        db.add(course)
        db.commit()

    response = client.get(
        f"/api/v1/courses/{course.id}/analytics",
        headers=_headers(tokens["teacher"]),
    )

    assert response.status_code == 200
    assert response.json() == {
        "course_id": course.id,
        "total_enrolled_students": 0,
        "unique_students_attempted": 0,
        "students_without_attempts": 0,
        "total_published_quizzes": 0,
        "total_submitted_attempts": 0,
        "average_latest_student_score": None,
        "students": [],
        "attempts": [],
    }


def test_course_analytics_lists_submitted_retake_summaries_and_filters(client, db_factory, tokens, actors):
    early = datetime.now(UTC) - timedelta(days=2)
    latest = early + timedelta(days=1)
    with db_factory() as db:
        other_student = User(
            id=new_id(), email="another-enrolled@example.test", password_hash="unused", role="student"
        )
        db.add_all([
            other_student,
            Enrollment(course_id=actors["course"], student_id=other_student.id),
        ])
        published = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Published quiz", status="published",
        )
        draft = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Draft quiz", status="draft",
        )
        second_published = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Second published quiz", status="published",
        )
        db.add_all([published, draft, second_published])
        db.flush()
        questions = [
            Question(
                id=new_id(), quiz_id=published.id, position=position,
                question_text=f"Question {position}", question_type="mcq",
                options=[{"id": "A", "text": "A"}], correct_answer="A",
                explanation="Explanation",
            )
            for position in (1, 2)
        ]
        db.add_all(questions)
        second_question = Question(
            id=new_id(), quiz_id=second_published.id, position=1,
            question_text="Another question", question_type="mcq",
            options=[{"id": "A", "text": "A"}], correct_answer="A",
            explanation="Explanation",
        )
        db.add(second_question)
        db.flush()
        first = QuizAttempt(
            id=new_id(), quiz_id=published.id, student_id=actors["enrolled_student"],
            started_at=early, submitted_at=early, score=50,
        )
        retake = QuizAttempt(
            id=new_id(), quiz_id=published.id, student_id=actors["enrolled_student"],
            started_at=latest, submitted_at=latest, score=100,
        )
        other_attempt = QuizAttempt(
            id=new_id(), quiz_id=second_published.id, student_id=other_student.id,
            started_at=latest, submitted_at=latest, score=100,
        )
        db.add_all([
            first,
            retake,
            other_attempt,
            QuizAttempt(
                id=new_id(), quiz_id=published.id, student_id=actors["enrolled_student"],
                started_at=latest, submitted_at=None, score=None,
            ),
            QuizAttempt(
                id=new_id(), quiz_id=draft.id, student_id=actors["enrolled_student"],
                started_at=latest, submitted_at=latest, score=100,
            ),
        ])
        db.flush()
        db.add_all([
            AttemptAnswer(
                id=new_id(), attempt_id=first.id, question_id=questions[0].id,
                answer="A", is_correct=True, points_awarded=1,
            ),
            AttemptAnswer(
                id=new_id(), attempt_id=retake.id, question_id=questions[0].id,
                answer="A", is_correct=True, points_awarded=1,
            ),
            AttemptAnswer(
                id=new_id(), attempt_id=retake.id, question_id=questions[1].id,
                answer="A", is_correct=True, points_awarded=1,
            ),
            AttemptAnswer(
                id=new_id(), attempt_id=other_attempt.id, question_id=second_question.id,
                answer="A", is_correct=True, points_awarded=1,
            ),
        ])
        db.commit()

    url = f"/api/v1/courses/{actors['course']}/analytics"
    response = client.get(url, headers=_headers(tokens["teacher"]))
    filtered = client.get(
        f"{url}?quiz_id={published.id}&student_id={actors['enrolled_student']}",
        headers=_headers(tokens["teacher"]),
    )
    student_history = client.get(
        f"{url}?student_id={other_student.id}", headers=_headers(tokens["teacher"])
    )
    quiz_history = client.get(
        f"{url}?quiz_id={second_published.id}", headers=_headers(tokens["teacher"])
    )

    assert response.status_code == filtered.status_code == student_history.status_code == quiz_history.status_code == 200
    attempts = response.json()["attempts"]
    assert len(attempts) == 3
    attempt_times = [datetime.fromisoformat(attempt["submitted_at"]) for attempt in attempts]
    assert attempt_times == sorted(attempt_times, reverse=True)
    first_student_attempts = [
        attempt for attempt in attempts if attempt["student_id"] == actors["enrolled_student"]
    ]
    latest_attempt = first_student_attempts[0]
    assert latest_attempt["quiz_title"] == "Published quiz"
    assert latest_attempt["course_title"] == "Test course"
    assert latest_attempt["student_email"] == "enrolled@example.test"
    assert latest_attempt["score"] == 2
    assert latest_attempt["total_marks"] == 2
    assert all(
        not ({"answer", "answers", "is_correct", "correct_answer"} & set(attempt))
        for attempt in attempts
    )
    assert len(filtered.json()["attempts"]) == 2
    assert len(student_history.json()["attempts"]) == 1
    assert student_history.json()["attempts"][0]["student_id"] == other_student.id
    assert len(quiz_history.json()["attempts"]) == 1
    assert quiz_history.json()["attempts"][0]["quiz_id"] == second_published.id


def test_course_analytics_does_not_accept_draft_or_foreign_quiz_filters(client, db_factory, tokens, actors):
    with db_factory() as db:
        draft = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Draft", status="draft",
        )
        db.add(draft)
        db.commit()

    url = f"/api/v1/courses/{actors['course']}/analytics"
    draft_response = client.get(
        f"{url}?quiz_id={draft.id}", headers=_headers(tokens["teacher"])
    )
    foreign_response = client.get(
        f"{url}?quiz_id=unknown-quiz", headers=_headers(tokens["teacher"])
    )
    un_enrolled_response = client.get(
        f"{url}?student_id=unknown-student", headers=_headers(tokens["teacher"])
    )

    assert draft_response.status_code == 404
    assert foreign_response.status_code == 404
    assert un_enrolled_response.status_code == 404


@pytest.mark.parametrize("role", ["other_teacher", "student", "enrolled_student"])
def test_only_owning_teacher_can_read_course_analytics(client, tokens, actors, role):
    response = client.get(
        f"/api/v1/courses/{actors['course']}/analytics",
        headers=_headers(tokens[role]),
    )
    assert response.status_code == 403


def test_course_analytics_requires_authentication(client, actors):
    response = client.get(f"/api/v1/courses/{actors['course']}/analytics")
    assert response.status_code == 401


def test_student_cannot_view_teacher_course_list(client, tokens):
    response = client.get("/api/v1/courses/mine", headers=_headers(tokens["student"]))
    assert response.status_code == 403


def test_student_sees_catalog_and_own_enrollment_status(client, tokens, actors):
    response = client.get("/api/v1/courses/available", headers=_headers(tokens["enrolled_student"]))
    assert response.status_code == 200
    courses = {course["id"]: course for course in response.json()}
    assert courses[actors["course"]]["is_enrolled"] is True
    assert courses[actors["other_course"]]["is_enrolled"] is False
    assert all("email" not in course and "teacher_id" not in course for course in courses.values())


def test_archived_course_is_hidden_from_catalog_but_remains_for_active_students(
    client, tokens, actors
):
    path = f"/api/v1/courses/{actors['course']}"
    assert client.post(f"{path}/archive", headers=_headers(tokens["teacher"])).status_code == 200

    discovery = client.get("/api/v1/courses/available", headers=_headers(tokens["student"]))
    active_student_courses = client.get(
        "/api/v1/courses/available", headers=_headers(tokens["enrolled_student"])
    )
    assert discovery.status_code == active_student_courses.status_code == 200
    assert actors["course"] not in {item["id"] for item in discovery.json()}
    retained = {item["id"]: item for item in active_student_courses.json()}
    assert retained[actors["course"]]["is_enrolled"] is True


def test_archived_course_blocks_new_and_removed_student_enrollment_without_changing_history(
    client, db_factory, tokens, actors
):
    enrollment_path = (
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}"
    )
    removed = client.delete(enrollment_path, headers=_headers(tokens["teacher"]))
    assert removed.status_code == 204
    assert client.post(
        f"/api/v1/courses/{actors['course']}/archive", headers=_headers(tokens["teacher"])
    ).status_code == 200

    stale_enrollment = client.post(
        f"/api/v1/courses/{actors['course']}/enroll",
        headers=_headers(tokens["enrolled_student"]),
    )
    assert stale_enrollment.status_code == 409
    assert "archived" in stale_enrollment.json()["detail"].lower()
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        assert enrollment is not None
        assert enrollment.removed_at is not None


def test_restore_returns_course_to_discovery_and_enables_enrollment(
    client, tokens, actors, db_factory
):
    path = f"/api/v1/courses/{actors['course']}"
    assert client.post(f"{path}/archive", headers=_headers(tokens["teacher"])).status_code == 200
    assert client.post(f"{path}/restore", headers=_headers(tokens["teacher"])).status_code == 200

    discovery = client.get("/api/v1/courses/available", headers=_headers(tokens["student"]))
    assert actors["course"] in {item["id"] for item in discovery.json()}
    enrolled = client.post(f"{path}/enroll", headers=_headers(tokens["student"]))
    assert enrolled.status_code == 201
    with db_factory() as db:
        assert db.scalar(
            select(Enrollment.id).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["student"],
                Enrollment.removed_at.is_(None),
            )
        ) is not None


def test_teachers_keep_owned_archived_course_management_and_analytics_access(
    client, tokens, actors
):
    assert client.post(
        f"/api/v1/courses/{actors['course']}/archive", headers=_headers(tokens["teacher"])
    ).status_code == 200

    mine = client.get("/api/v1/courses/mine", headers=_headers(tokens["teacher"]))
    analytics = client.get(
        f"/api/v1/courses/{actors['course']}/analytics", headers=_headers(tokens["teacher"])
    )
    other_teacher_analytics = client.get(
        f"/api/v1/courses/{actors['course']}/analytics",
        headers=_headers(tokens["other_teacher"]),
    )
    assert actors["course"] in {item["id"] for item in mine.json()}
    assert analytics.status_code == 200
    assert other_teacher_analytics.status_code == 403


def test_teacher_cannot_browse_student_course_catalog(client, tokens):
    response = client.get("/api/v1/courses/available", headers=_headers(tokens["teacher"]))
    assert response.status_code == 403


def test_student_can_enroll_using_authenticated_identity(client, tokens, actors, db_factory):
    response = client.post(
        f"/api/v1/courses/{actors['other_course']}/enroll",
        headers=_headers(tokens["student"]),
    )
    assert response.status_code == 201
    assert response.json()["is_enrolled"] is True
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["other_course"],
                Enrollment.student_id == actors["student"],
            )
        )
        assert enrollment is not None


def test_duplicate_enrollment_returns_conflict_without_duplicate_row(client, tokens, actors, db_factory):
    response = client.post(
        f"/api/v1/courses/{actors['course']}/enroll",
        headers=_headers(tokens["enrolled_student"]),
    )
    assert response.status_code == 409
    with db_factory() as db:
        count = db.scalar(
            select(func.count(Enrollment.id)).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        assert count == 1


def test_reenrollment_reactivates_existing_enrollment_row(client, tokens, actors, db_factory):
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        original_id = enrollment.id
        original_created_at = enrollment.created_at
        enrollment.removed_at = datetime.now(UTC)
        db.commit()

    catalog = client.get(
        "/api/v1/courses/available", headers=_headers(tokens["enrolled_student"])
    )
    assert {item["id"]: item["is_enrolled"] for item in catalog.json()}[actors["course"]] is False
    rejoined = client.post(
        f"/api/v1/courses/{actors['course']}/enroll",
        headers=_headers(tokens["enrolled_student"]),
    )

    assert rejoined.status_code == 201
    assert rejoined.json()["is_enrolled"] is True
    with db_factory() as db:
        rows = db.scalars(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].id == original_id
        assert rows[0].created_at == original_created_at
        assert rows[0].removed_at is None


def test_removed_student_is_excluded_from_active_roster_but_history_is_preserved(
    client, db_factory, tokens, actors
):
    submitted_at = datetime.now(UTC)
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Historical quiz", status="published",
        )
        db.add(quiz)
        db.flush()
        question = Question(
            id=new_id(), quiz_id=quiz.id, position=1, question_text="Question?",
            question_type="mcq", options=[{"id": "A", "text": "Choice"}],
            correct_answer="A", explanation="Explanation",
        )
        attempt = QuizAttempt(
            id=new_id(), quiz_id=quiz.id, student_id=actors["enrolled_student"],
            started_at=submitted_at, submitted_at=submitted_at, score=100,
        )
        db.add_all([question, attempt])
        db.flush()
        answer = AttemptAnswer(
            id=new_id(), attempt_id=attempt.id, question_id=question.id,
            answer="A", is_correct=True, points_awarded=1,
        )
        db.add(answer)
        enrollment.removed_at = submitted_at
        db.commit()
        attempt_id, answer_id = attempt.id, answer.id

    response = client.get(
        f"/api/v1/courses/{actors['course']}/analytics",
        headers=_headers(tokens["teacher"]),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total_enrolled_students"] == 0
    assert body["students"] == []
    assert body["total_submitted_attempts"] == 1
    assert body["unique_students_attempted"] == 1
    assert len(body["attempts"]) == 1
    assert body["attempts"][0]["student_id"] == actors["enrolled_student"]
    assert body["attempts"][0]["quiz_title"] == "Historical quiz"
    assert body["attempts"][0]["score"] == 1
    assert datetime.fromisoformat(body["attempts"][0]["submitted_at"]) == submitted_at.replace(
        tzinfo=None
    )
    with db_factory() as db:
        assert db.get(QuizAttempt, attempt_id).score == 100
        persisted_answer = db.get(AttemptAnswer, answer_id)
        assert persisted_answer.answer == "A"
        assert persisted_answer.points_awarded == 1


def test_course_owner_removes_student_and_preserves_quiz_history(
    client, db_factory, tokens, actors
):
    submitted_at = datetime.now(UTC)
    with db_factory() as db:
        quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Saved attempt", status="published",
        )
        db.add(quiz)
        db.flush()
        question = Question(
            id=new_id(), quiz_id=quiz.id, position=1, question_text="Question?",
            question_type="mcq", options=[{"id": "A", "text": "Choice"}],
            correct_answer="A", explanation="Explanation",
        )
        attempt = QuizAttempt(
            id=new_id(), quiz_id=quiz.id, student_id=actors["enrolled_student"],
            started_at=submitted_at, submitted_at=submitted_at, score=100,
        )
        db.add_all([question, attempt])
        db.flush()
        answer = AttemptAnswer(
            id=new_id(), attempt_id=attempt.id, question_id=question.id,
            answer="A", is_correct=True, points_awarded=1,
        )
        db.add(answer)
        attempt_id, answer_id = attempt.id, answer.id
        db.commit()

    removed = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers=_headers(tokens["teacher"]),
    )

    assert removed.status_code == 204
    assert removed.content == b""
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        assert enrollment.removed_at is not None
        assert db.get(QuizAttempt, attempt_id).submitted_at == submitted_at.replace(tzinfo=None)
        persisted_answer = db.get(AttemptAnswer, answer_id)
        assert (persisted_answer.answer, persisted_answer.is_correct, persisted_answer.points_awarded) == (
            "A", True, 1,
        )

    analytics = client.get(
        f"/api/v1/courses/{actors['course']}/analytics",
        headers=_headers(tokens["teacher"]),
    )
    assert analytics.status_code == 200
    body = analytics.json()
    assert body["total_enrolled_students"] == 0
    assert body["students"] == []
    assert body["total_submitted_attempts"] == 1
    assert len(body["attempts"]) == 1
    assert body["attempts"][0]["student_id"] == actors["enrolled_student"]


def test_removed_student_retakes_remain_visible_through_teacher_history_filters(
    client, db_factory, tokens, actors
):
    older_time = datetime.now(UTC) - timedelta(days=2)
    newer_time = older_time + timedelta(days=1)
    with db_factory() as db:
        db.get(User, actors["enrolled_student"]).full_name = "Historical Student"
        quiz = Quiz(
            id=new_id(), course_id=actors["course"], created_by=actors["teacher"],
            title="Retake History Quiz", status="published",
        )
        db.add(quiz)
        db.flush()
        questions = [
            Question(
                id=new_id(), quiz_id=quiz.id, position=position,
                question_text=f"Question {position}?", question_type="mcq",
                options=[{"id": "A", "text": "Choice"}],
                correct_answer="A", explanation="Explanation",
            )
            for position in (1,)
        ]
        db.add_all(questions)
        db.flush()
        attempts = [
            QuizAttempt(
                id=new_id(), quiz_id=quiz.id, student_id=actors["enrolled_student"],
                started_at=submitted_at, submitted_at=submitted_at, score=score,
            )
            for submitted_at, score in ((older_time, 50), (newer_time, 100))
        ]
        db.add_all(attempts)
        db.flush()
        answers = [
            AttemptAnswer(
                id=new_id(), attempt_id=attempt.id, question_id=question.id,
                answer="A", is_correct=True, points_awarded=points,
            )
            for attempt, points in zip(attempts, (0, 1), strict=True)
            for question in questions
        ]
        db.add_all(answers)
        db.commit()

    removed = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers=_headers(tokens["teacher"]),
    )
    overall_history = client.get(
        f"/api/v1/courses/{actors['course']}/analytics",
        headers=_headers(tokens["teacher"]),
    )
    filtered_history = client.get(
        f"/api/v1/courses/{actors['course']}/analytics"
        f"?quiz_id={quiz.id}&student_id={actors['enrolled_student']}",
        headers=_headers(tokens["teacher"]),
    )

    assert removed.status_code == 204
    assert overall_history.status_code == 200
    assert len(overall_history.json()["attempts"]) == 2
    assert filtered_history.status_code == 200
    body = filtered_history.json()
    assert body["total_enrolled_students"] == 0
    assert body["students"] == []
    assert len(body["attempts"]) == 2
    assert [attempt["score"] for attempt in body["attempts"]] == [1, 0]
    assert [attempt["student_full_name"] for attempt in body["attempts"]] == [
        "Historical Student", "Historical Student",
    ]
    assert [attempt["student_email"] for attempt in body["attempts"]] == [
        "enrolled@example.test", "enrolled@example.test",
    ]
    assert [attempt["quiz_title"] for attempt in body["attempts"]] == [
        "Retake History Quiz", "Retake History Quiz",
    ]
    assert [datetime.fromisoformat(attempt["submitted_at"]) for attempt in body["attempts"]] == [
        newer_time.replace(tzinfo=None), older_time.replace(tzinfo=None),
    ]


@pytest.mark.parametrize("role", ["other_teacher", "student"])
def test_only_course_owner_can_read_individual_student_history(client, tokens, actors, role):
    response = client.get(
        f"/api/v1/courses/{actors['course']}/analytics?student_id={actors['enrolled_student']}",
        headers=_headers(tokens[role]),
    )
    assert response.status_code == 403


@pytest.mark.parametrize("role", ["other_teacher", "student"])
def test_only_course_owner_teacher_can_remove_student(client, tokens, actors, role):
    response = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers=_headers(tokens[role]),
    )
    assert response.status_code == 403


def test_remove_student_requires_authentication(client, actors):
    response = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}"
    )
    assert response.status_code == 401


def test_removing_already_removed_enrollment_returns_conflict(client, db_factory, tokens, actors):
    with db_factory() as db:
        enrollment = db.scalar(
            select(Enrollment).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["enrolled_student"],
            )
        )
        enrollment.removed_at = datetime.now(UTC)
        db.commit()

    response = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers=_headers(tokens["teacher"]),
    )
    assert response.status_code == 409


@pytest.mark.parametrize("student_id", ["not-enrolled", "missing-student"])
def test_removing_missing_enrollment_returns_not_found(client, tokens, actors, student_id):
    response = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{student_id}",
        headers=_headers(tokens["teacher"]),
    )
    assert response.status_code == 404


def test_concurrent_enrollment_uniqueness_conflict_returns_conflict(client, tokens, actors, monkeypatch):
    original_commit = Session.commit
    original_scalar = Session.scalar
    conflict = {"triggered": False}

    def simulate_unique_race(db):
        if any(isinstance(item, Enrollment) for item in db.new):
            conflict["triggered"] = True
            raise IntegrityError("insert enrollment", {}, RuntimeError("unique constraint"))
        return original_commit(db)

    def report_competing_enrollment(db, statement, *args, **kwargs):
        if conflict["triggered"]:
            return "existing-enrollment"
        return original_scalar(db, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "commit", simulate_unique_race)
    monkeypatch.setattr(Session, "scalar", report_competing_enrollment)
    response = client.post(
        f"/api/v1/courses/{actors['other_course']}/enroll",
        headers=_headers(tokens["student"]),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "You are already enrolled in this course"


def test_missing_course_cannot_be_enrolled_in(client, tokens):
    response = client.post("/api/v1/courses/missing-course/enroll", headers=_headers(tokens["student"]))
    assert response.status_code == 404


def test_teacher_cannot_enroll_as_a_student(client, tokens, actors, db_factory):
    response = client.post(
        f"/api/v1/courses/{actors['course']}/enroll",
        headers=_headers(tokens["teacher"]),
    )
    assert response.status_code == 403
    with db_factory() as db:
        assert db.scalar(
            select(Enrollment.id).where(
                Enrollment.course_id == actors["course"],
                Enrollment.student_id == actors["teacher"],
            )
        ) is None


def test_course_endpoints_require_authentication(client, actors):
    assert client.post("/api/v1/courses", json={"title": "No auth"}).status_code == 401
    assert client.get("/api/v1/courses/mine").status_code == 401
    assert client.get("/api/v1/courses/available").status_code == 401
    assert client.post(f"/api/v1/courses/{actors['course']}/enroll").status_code == 401
