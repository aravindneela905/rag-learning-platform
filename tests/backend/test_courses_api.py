"""Authorization and persistence tests for course management endpoints."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.entities import AttemptAnswer, Course, Enrollment, Question, Quiz, QuizAttempt, User, new_id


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
