"""Authorization, generation validation, scoring, and persistence for quizzes."""

import hashlib
import logging
from datetime import datetime

import pytest
from sqlalchemy import select

from app.ai_services.embeddings import EmbeddingModelLoadError
from app.services.chatbot import LLMUnavailableError
from app.models.entities import AttemptAnswer, Chunk, Document, Enrollment, Question, Quiz, QuizAttempt


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _add_ready_course_chunk(
    db_factory,
    actors,
    retrieval_test_double,
    *,
    document_id="quizsource-document",
    chunk_id="quizsource-chunk",
    vector_id="quizsource-vector",
    text="Mitochondria produce ATP through cellular respiration.",
):
    with db_factory() as db:
        document = Document(
            id=document_id,
            course_id=actors["course"],
            uploaded_by=actors["teacher"],
            original_name="biology.pdf",
            stored_path="unused.pdf",
            sha256=hashlib.sha256(document_id.encode()).hexdigest(),
            status="ready",
        )
        chunk = Chunk(
            id=chunk_id,
            document_id=document.id,
            chunk_index=0,
            page_start=1,
            page_end=1,
            text=text,
            vector_id=vector_id,
        )
        db.add_all([document, chunk])
        db.commit()
    retrieval_test_double[1].records[vector_id] = {
        "course_id": actors["course"],
        "document_id": document_id,
        "chunk_index": 0,
        "page_start": 1,
        "page_end": 1,
    }
    return chunk_id


def _generate_quiz(
    client,
    course_id,
    token,
    *,
    title="Cell Biology",
    question_count=2,
    mode=None,
    document_ids=None,
):
    body = {"title": title, "question_count": question_count}
    if mode is not None:
        body["mode"] = mode
    if document_ids is not None:
        body["document_ids"] = document_ids
    return client.post(
        f"/api/v1/courses/{course_id}/quizzes/generate",
        headers=_headers(token),
        json=body,
    )


def _add_course_document(db_factory, actors, *, document_id, course_id=None, uploader_id=None, doc_status="ready"):
    with db_factory() as db:
        document = Document(
            id=document_id,
            course_id=course_id or actors["course"],
            uploaded_by=uploader_id or actors["teacher"],
            original_name=f"{document_id}.pdf",
            stored_path="unused.pdf",
            sha256=hashlib.sha256(document_id.encode()).hexdigest(),
            status=doc_status,
        )
        db.add(document)
        db.commit()
    return document_id


def _assert_no_quiz_created(db_factory):
    with db_factory() as db:
        assert db.scalar(select(Quiz.id)) is None
        assert db.scalar(select(Question.id)) is None


def test_legacy_generation_request_defaults_to_all_mode(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    response = _generate_quiz(client, actors["course"], tokens["teacher"])

    assert response.status_code == 201
    assert len(quiz_generation_test_double[1].calls) == 1
    assert response.json()["source_document_ids"] == ["quizsource-document"]


def test_successful_generation_logs_stage_timings_and_context_metadata(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double, caplog
):
    caplog.set_level(logging.INFO, logger="app.services.quiz_generation")
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)

    response = _generate_quiz(client, actors["course"], tokens["teacher"])

    assert response.status_code == 201
    diagnostics = "\n".join(record.getMessage() for record in caplog.records)
    assert "Quiz generation diagnostics:" in diagnostics
    assert "pdf_retrieval_seconds=" in diagnostics
    assert "mcq_validation_seconds=" in diagnostics
    assert "provenance_validation_seconds=" in diagnostics
    assert "database_persistence_seconds=" in diagnostics
    assert "retrieved_chunk_count=1" in diagnostics
    assert "total_context_characters=" in diagnostics
    assert "total_generation_seconds=" in diagnostics
    assert "outcome=success" in diagnostics


@pytest.mark.parametrize(
    ("failure_kind", "failure_category", "exception_class"),
    [
        ("provider", "provider_unavailable", "LLMUnavailableError"),
        ("retrieval", "retrieval_unavailable", "EmbeddingModelLoadError"),
    ],
)
def test_expected_generation_503_logs_safe_failure_metadata_only(
    client, db_factory, actors, tokens, retrieval_test_double,
    quiz_generation_test_double, monkeypatch, caplog,
    failure_kind, failure_category, exception_class,
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    secret_detail = "private prompt PDF answer token"
    if failure_kind == "provider":
        def fail_provider(**kwargs):
            raise LLMUnavailableError(secret_detail)

        monkeypatch.setattr(quiz_generation_test_double[1], "generate_quiz", fail_provider)
    else:
        def fail_retrieval(*args, **kwargs):
            raise EmbeddingModelLoadError(secret_detail)

        monkeypatch.setattr(retrieval_test_double[0], "search_course", fail_retrieval)

    caplog.set_level(logging.WARNING, logger="app.api.routes.quizzes")
    response = _generate_quiz(client, actors["course"], tokens["teacher"])

    assert response.status_code == 503
    warning_logs = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name == "app.api.routes.quizzes" and record.levelno == logging.WARNING
    )
    assert f"failure_category={failure_category}" in warning_logs
    assert f"exception_class={exception_class}" in warning_logs
    assert secret_detail not in warning_logs


def test_all_mode_ignores_supplied_document_ids(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    _add_ready_course_chunk(
        db_factory,
        actors,
        retrieval_test_double,
        document_id="second-ready-document",
        chunk_id="second-ready-chunk",
        vector_id="second-ready-vector",
    )
    _add_course_document(
        db_factory, actors, document_id="processing-document", doc_status="processing"
    )
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode="all",
        document_ids=["unknown-document"],
    )

    assert response.status_code == 201
    assert len(quiz_generation_test_double[1].calls) == 1
    assert response.json()["source_document_ids"] == [
        "quizsource-document",
        "second-ready-document",
    ]


@pytest.mark.parametrize(
    ("mode", "document_ids", "detail"),
    [
        ("selected", [], "at least one"),
        ("selected", None, "at least one"),
        ("single", [], "exactly one"),
        ("single", None, "exactly one"),
        ("single", ["doc-one", "doc-two"], "exactly one"),
        ("selected", ["duplicate", "duplicate"], "duplicates"),
        ("single", ["duplicate", "duplicate"], "duplicates"),
        ("selected", [""], "at least 1 character"),
        ("selected", ["x" * 33], "at most 32 characters"),
    ],
)
def test_invalid_document_selection_is_rejected_without_generation(
    client, db_factory, actors, tokens, quiz_generation_test_double, mode, document_ids, detail
):
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode=mode,
        document_ids=document_ids,
    )

    assert response.status_code == 422
    error_detail = response.json()["detail"]
    if isinstance(error_detail, list):
        assert any(detail in error["msg"] for error in error_detail)
    else:
        assert detail in error_detail
    assert quiz_generation_test_double[1].calls == []
    _assert_no_quiz_created(db_factory)


@pytest.mark.parametrize("mode", ["selected", "single"])
def test_selected_quiz_generation_uses_only_requested_document_passages(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double, mode
):
    selected_chunk_id = _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    _add_ready_course_chunk(
        db_factory,
        actors,
        retrieval_test_double,
        document_id="unselected-document",
        chunk_id="unselected-chunk",
        vector_id="unselected-vector",
        text="This content must not be sent to the model.",
    )
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode=mode,
        document_ids=["quizsource-document"],
    )

    assert response.status_code == 201
    passed_passages = quiz_generation_test_double[1].calls[0][2]
    assert [passage["chunk_id"] for passage in passed_passages] == [selected_chunk_id]
    assert all("unselected" not in passage["text"] for passage in passed_passages)
    assert response.json()["questions"][0]["source_chunk_ids"] == [selected_chunk_id]
    assert response.json()["source_document_ids"] == ["quizsource-document"]
    with db_factory() as db:
        saved_quiz = db.get(Quiz, response.json()["id"])
        assert saved_quiz.source_document_ids == ["quizsource-document"]


def test_selected_quiz_generation_can_use_multiple_requested_documents_only(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    first_chunk_id = _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    second_chunk_id = _add_ready_course_chunk(
        db_factory,
        actors,
        retrieval_test_double,
        document_id="second-selected-document",
        chunk_id="second-selected-chunk",
        vector_id="second-selected-vector",
        text="A second selected PDF passage.",
    )
    _add_ready_course_chunk(
        db_factory,
        actors,
        retrieval_test_double,
        document_id="unselected-document",
        chunk_id="unselected-chunk",
        vector_id="unselected-vector",
        text="This unselected PDF passage must not reach Ollama.",
    )

    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode="selected",
        document_ids=["quizsource-document", "second-selected-document"],
    )

    assert response.status_code == 201
    passed_passages = quiz_generation_test_double[1].calls[0][2]
    assert {passage["chunk_id"] for passage in passed_passages} == {
        first_chunk_id,
        second_chunk_id,
    }
    assert all("unselected" not in passage["text"] for passage in passed_passages)
    assert response.json()["source_document_ids"] == [
        "quizsource-document",
        "second-selected-document",
    ]
    with db_factory() as db:
        saved_quiz = db.get(Quiz, response.json()["id"])
        assert saved_quiz.source_document_ids == [
            "quizsource-document",
            "second-selected-document",
        ]


def test_selected_document_without_eligible_chunks_fails_before_model_or_persistence(
    client, db_factory, actors, tokens, quiz_generation_test_double
):
    _add_course_document(db_factory, actors, document_id="ready-without-chunks")
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode="selected",
        document_ids=["ready-without-chunks"],
    )

    assert response.status_code == 422
    assert "No eligible chunks" in response.json()["detail"]
    assert quiz_generation_test_double[1].calls == []
    _assert_no_quiz_created(db_factory)


@pytest.mark.parametrize("mode", ["selected", "single"])
def test_unknown_document_selection_is_rejected_without_generation(
    client, db_factory, actors, tokens, quiz_generation_test_double, mode
):
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode=mode,
        document_ids=["unknown-document"],
    )

    assert response.status_code == 422
    assert "not available" in response.json()["detail"]
    assert quiz_generation_test_double[1].calls == []
    _assert_no_quiz_created(db_factory)


@pytest.mark.parametrize(
    ("doc_status", "course_key", "uploader_key"),
    [
        ("processing", "course", "teacher"),
        ("ready", "other_course", "other_teacher"),
        ("ready", "course", "other_teacher"),
    ],
)
def test_unavailable_or_unauthorized_document_selection_is_rejected(
    client, db_factory, actors, tokens, quiz_generation_test_double, doc_status, course_key, uploader_key
):
    _add_course_document(
        db_factory,
        actors,
        document_id="restricted-document",
        course_id=actors[course_key],
        uploader_id=actors[uploader_key],
        doc_status=doc_status,
    )
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["teacher"],
        mode="selected",
        document_ids=["restricted-document"],
    )

    assert response.status_code == 422
    assert "not available" in response.json()["detail"]
    assert quiz_generation_test_double[1].calls == []
    _assert_no_quiz_created(db_factory)


def test_unauthorized_teacher_cannot_generate_from_another_teachers_course(
    client, db_factory, actors, tokens, quiz_generation_test_double
):
    _add_course_document(db_factory, actors, document_id="owned-document")
    response = _generate_quiz(
        client,
        actors["course"],
        tokens["other_teacher"],
        mode="selected",
        document_ids=["owned-document"],
    )

    assert response.status_code == 403
    assert quiz_generation_test_double[1].calls == []
    _assert_no_quiz_created(db_factory)


def _submit_all_answers(client, quiz, token):
    return client.post(
        f"/api/v1/quizzes/{quiz['id']}/attempts",
        headers=_headers(token),
        json={"answers": [
            {"question_id": question["id"], "option_id": "B"}
            for question in quiz["questions"]
        ]},
    )


def test_teacher_generates_and_persists_draft_with_source_provenance(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    source_chunk_id = _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    response = _generate_quiz(client, actors["course"], tokens["teacher"])

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["title"] == "Cell Biology"
    assert body["source_document_ids"] == ["quizsource-document"]
    assert len(body["questions"]) == 2
    assert all(len(question["options"]) == 4 for question in body["questions"])
    assert all(question["correct_option_id"] == "B" for question in body["questions"])
    assert all(question["explanation"] for question in body["questions"])
    assert all(question["source_chunk_ids"] == [source_chunk_id] for question in body["questions"])
    assert quiz_generation_test_double[1].calls[0][2][0]["chunk_id"] == source_chunk_id
    with db_factory() as db:
        quiz = db.get(Quiz, body["id"])
        questions = db.scalars(select(Question).where(Question.quiz_id == body["id"])).all()
        assert quiz.status == "draft"
        assert quiz.created_by == actors["teacher"]
        assert quiz.source_document_ids == ["quizsource-document"]
        assert len(questions) == 2
        assert questions[0].source_chunk_ids == [source_chunk_id]


def test_teacher_cannot_generate_or_read_quizzes_for_another_teacher_course(
    client, actors, tokens, quiz_generation_test_double
):
    response = _generate_quiz(client, actors["other_course"], tokens["teacher"])
    assert response.status_code == 403
    assert quiz_generation_test_double[1].calls == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda output: output["questions"][0].update(options=output["questions"][0]["options"][:3]),
        lambda output: output["questions"][0].update(correct_option_id="E"),
        lambda output: output["questions"][0].update(source_chunk_ids=["not-a-supplied-chunk"]),
        lambda output: output["questions"][0].update(explanation="  "),
        lambda output: output["questions"].pop(),
    ],
)
def test_malformed_or_incomplete_model_quizzes_are_rejected_without_saving(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double, mutate, caplog
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz_generation_test_double[1].response = {
        "questions": [
            {
                "question_text": f"Question {index}?",
                "options": [{"id": key, "text": f"Choice {key}"} for key in "ABCD"],
                "correct_option_id": "B",
                "explanation": "Because the notes support B.",
                "source_chunk_ids": ["quizsource-chunk"],
            }
            for index in range(2)
        ]
    }
    mutate(quiz_generation_test_double[1].response)
    quiz_generation_test_double[1].response["questions"][0]["question_text"] = "SENSITIVE GENERATED QUESTION"
    quiz_generation_test_double[1].response["questions"][0]["options"][0]["text"] = "SENSITIVE GENERATED ANSWER"

    response = _generate_quiz(client, actors["course"], tokens["teacher"])
    assert response.status_code == 502
    diagnostic_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "validation failed" in diagnostic_logs
    assert "category=" in diagnostic_logs
    assert "validation_error=" in diagnostic_logs
    assert "course_id=" in diagnostic_logs
    assert "mode=all" in diagnostic_logs
    assert "requested_question_count=2" in diagnostic_logs
    assert "retrieved_chunk_count=1" in diagnostic_logs
    assert "selected_document_count=1" in diagnostic_logs
    assert "SENSITIVE GENERATED" not in diagnostic_logs
    with db_factory() as db:
        assert db.scalar(select(Quiz.id)) is None
        assert db.scalar(select(Question.id)) is None


def test_teacher_can_list_read_and_publish_only_owned_draft(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    created = _generate_quiz(client, actors["course"], tokens["teacher"])
    quiz_id = created.json()["id"]

    listed = client.get(
        f"/api/v1/courses/{actors['course']}/quizzes",
        headers=_headers(tokens["teacher"]),
    )
    draft = client.get(f"/api/v1/quizzes/{quiz_id}", headers=_headers(tokens["teacher"]))
    other_teacher_read = client.get(f"/api/v1/quizzes/{quiz_id}", headers=_headers(tokens["other_teacher"]))
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [quiz_id]
    assert draft.status_code == 200
    assert draft.json()["questions"][0]["correct_option_id"] == "B"
    assert draft.json()["questions"][0]["explanation"]
    assert other_teacher_read.status_code == 403

    published = client.post(f"/api/v1/quizzes/{quiz_id}/publish", headers=_headers(tokens["teacher"]))
    other_teacher_publish = client.post(
        f"/api/v1/quizzes/{quiz_id}/publish", headers=_headers(tokens["other_teacher"])
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert other_teacher_publish.status_code == 403


@pytest.mark.parametrize("corruption", ["no_questions", "invalid_answer", "missing_provenance"])
def test_teacher_cannot_publish_empty_or_invalid_quiz(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double, corruption
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    with db_factory() as db:
        question = db.scalar(select(Question).where(Question.quiz_id == quiz["id"]))
        if corruption == "no_questions":
            for quiz_question in db.scalars(select(Question).where(Question.quiz_id == quiz["id"])).all():
                db.delete(quiz_question)
        elif corruption == "invalid_answer":
            question.correct_answer = "Z"
        else:
            question.source_chunk_ids = []
        db.commit()

    response = client.post(
        f"/api/v1/quizzes/{quiz['id']}/publish",
        headers=_headers(tokens["teacher"]),
    )

    assert response.status_code == 409
    with db_factory() as db:
        assert db.get(Quiz, quiz["id"]).status == "draft"


def test_legacy_quiz_with_null_source_documents_remains_readable(
    client, db_factory, actors, tokens
):
    with db_factory() as db:
        legacy_quiz = Quiz(
            id="legacy-quiz",
            course_id=actors["course"],
            created_by=actors["teacher"],
            title="Legacy quiz",
            status="draft",
            source_document_ids=None,
        )
        db.add(legacy_quiz)
        db.commit()

    teacher_read = client.get(
        "/api/v1/quizzes/legacy-quiz", headers=_headers(tokens["teacher"])
    )

    assert teacher_read.status_code == 200
    assert teacher_read.json()["source_document_ids"] == []


def test_deleted_source_document_does_not_break_quiz_attempts_or_history(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    assert client.post(
        f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"])
    ).status_code == 200

    with db_factory() as db:
        db.delete(db.get(Document, "quizsource-document"))
        db.commit()

    teacher_read = client.get(
        f"/api/v1/quizzes/{quiz['id']}", headers=_headers(tokens["teacher"])
    )
    student_read = client.get(
        f"/api/v1/quizzes/{quiz['id']}", headers=_headers(tokens["enrolled_student"])
    )
    submitted = _submit_all_answers(client, quiz, tokens["enrolled_student"])
    history = client.get(
        "/api/v1/quiz-attempts", headers=_headers(tokens["enrolled_student"])
    )

    assert teacher_read.status_code == 200
    assert teacher_read.json()["source_document_ids"] == ["quizsource-document"]
    assert student_read.status_code == 200
    assert "source_document_ids" not in student_read.json()
    assert submitted.status_code == 201
    assert history.status_code == 200
    assert [entry["quiz_id"] for entry in history.json()] == [quiz["id"]]


def test_students_only_list_published_quizzes_and_never_receive_keys_before_attempt(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    draft = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    published = _generate_quiz(client, actors["course"], tokens["teacher"], title="Published").json()
    client.post(f"/api/v1/quizzes/{published['id']}/publish", headers=_headers(tokens["teacher"]))

    headers = _headers(tokens["enrolled_student"])
    listed = client.get(f"/api/v1/courses/{actors['course']}/quizzes", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [published["id"]]
    student_quiz = client.get(f"/api/v1/quizzes/{published['id']}", headers=headers)
    assert student_quiz.status_code == 200
    question = student_quiz.json()["questions"][0]
    assert "correct_option_id" not in question
    assert "explanation" not in question
    assert "source_chunk_ids" not in question
    assert "source_document_ids" not in student_quiz.json()
    assert len(question["options"]) == 4
    assert client.get(f"/api/v1/quizzes/{draft['id']}", headers=headers).status_code == 404
    unpublished_attempt = client.post(
        f"/api/v1/quizzes/{draft['id']}/attempts",
        headers=headers,
        json={"answers": [
            {"question_id": item["id"], "option_id": "A"} for item in draft["questions"]
        ]},
    )
    assert unpublished_attempt.status_code == 404
    assert client.get(
        f"/api/v1/quizzes/{published['id']}", headers=_headers(tokens["student"])
    ).status_code == 403


def test_archived_course_preserves_published_quiz_attempts_and_teacher_review(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"], title="Archived quiz").json()
    assert client.post(
        f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"])
    ).status_code == 200
    assert client.post(
        f"/api/v1/courses/{actors['course']}/archive", headers=_headers(tokens["teacher"])
    ).status_code == 200

    enrolled_headers = _headers(tokens["enrolled_student"])
    listed = client.get(f"/api/v1/courses/{actors['course']}/quizzes", headers=enrolled_headers)
    readable = client.get(f"/api/v1/quizzes/{quiz['id']}", headers=enrolled_headers)
    submitted = _submit_all_answers(client, quiz, tokens["enrolled_student"])
    history = client.get(
        f"/api/v1/quiz-attempts?course_id={actors['course']}", headers=enrolled_headers
    )
    teacher_list = client.get(
        f"/api/v1/courses/{actors['course']}/quizzes", headers=_headers(tokens["teacher"])
    )
    assert listed.status_code == readable.status_code == 200
    assert submitted.status_code == 201
    assert history.status_code == 200
    assert [entry["quiz_id"] for entry in history.json()] == [quiz["id"]]
    assert [item["id"] for item in teacher_list.json()] == [quiz["id"]]

    removed = client.delete(
        f"/api/v1/courses/{actors['course']}/enrollments/{actors['enrolled_student']}",
        headers=_headers(tokens["teacher"]),
    )
    assert removed.status_code == 204
    assert client.post(
        f"/api/v1/courses/{actors['course']}/restore", headers=_headers(tokens["teacher"])
    ).status_code == 200
    assert client.get(
        f"/api/v1/quizzes/{quiz['id']}", headers=enrolled_headers
    ).status_code == 403
    assert client.get(
        f"/api/v1/quiz-attempts?course_id={actors['course']}", headers=enrolled_headers
    ).status_code == 403
    with db_factory() as db:
        assert db.query(Quiz).filter_by(id=quiz["id"], status="published").one()
        assert db.query(QuizAttempt).filter_by(quiz_id=quiz["id"]).count() == 1


def test_removed_student_cannot_access_quizzes_or_submit_attempts(
    client, db_factory, actors, tokens, retrieval_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    assert client.post(
        f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"])
    ).status_code == 200
    with db_factory() as db:
        enrollment = db.query(Enrollment).filter_by(
            course_id=actors["course"], student_id=actors["enrolled_student"]
        ).one()
        enrollment.removed_at = datetime.now()
        db.commit()

    headers = _headers(tokens["enrolled_student"])
    assert client.get(
        f"/api/v1/courses/{actors['course']}/quizzes", headers=headers
    ).status_code == 403
    assert client.get(f"/api/v1/quizzes/{quiz['id']}", headers=headers).status_code == 403
    attempt = client.post(
        f"/api/v1/quizzes/{quiz['id']}/attempts",
        headers=headers,
        json={"answers": [
            {"question_id": question["id"], "option_id": "A"}
            for question in quiz["questions"]
        ]},
    )
    assert attempt.status_code == 403


def test_student_attempts_are_scored_saved_and_retakeable(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    client.post(f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"]))
    question_ids = [question["id"] for question in quiz["questions"]]
    headers = _headers(tokens["enrolled_student"])

    first = client.post(
        f"/api/v1/quizzes/{quiz['id']}/attempts",
        headers=headers,
        json={"answers": [
            {"question_id": question_ids[0], "option_id": "B"},
            {"question_id": question_ids[1], "option_id": "A"},
        ]},
    )
    assert first.status_code == 201
    first_body = first.json()
    assert first_body["score"] == 50.0
    assert first_body["correct_count"] == 1
    assert first_body["total_questions"] == 2
    assert first_body["questions"][0]["correct_option_id"] == "B"
    assert first_body["questions"][0]["selected_option_id"] == "B"
    assert first_body["questions"][0]["is_correct"] is True
    assert first_body["questions"][0]["explanation"]

    second = client.post(
        f"/api/v1/quizzes/{quiz['id']}/attempts",
        headers=headers,
        json={"answers": [
            {"question_id": question_id, "option_id": "B"} for question_id in question_ids
        ]},
    )
    assert second.status_code == 201
    assert second.json()["score"] == 100.0
    assert second.json()["id"] != first_body["id"]
    persisted = client.get(
        f"/api/v1/quizzes/{quiz['id']}/attempts/{first_body['id']}", headers=headers
    )
    assert persisted.status_code == 200
    assert persisted.json()["score"] == first_body["score"]
    with db_factory() as db:
        attempts = db.scalars(select(QuizAttempt).where(QuizAttempt.quiz_id == quiz["id"])).all()
        saved_answers = db.scalars(
            select(AttemptAnswer).where(AttemptAnswer.attempt_id == first_body["id"])
        ).all()
        assert len(attempts) == 2
        assert len(saved_answers) == 2


def test_student_cannot_read_another_students_attempt(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    client.post(f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"]))
    submitted = client.post(
        f"/api/v1/quizzes/{quiz['id']}/attempts",
        headers=_headers(tokens["enrolled_student"]),
        json={"answers": [
            {"question_id": question["id"], "option_id": "A"} for question in quiz["questions"]
        ]},
    )
    with db_factory() as db:
        db.add(Enrollment(course_id=actors["course"], student_id=actors["student"]))
        db.commit()
    response = client.get(
        f"/api/v1/quizzes/{quiz['id']}/attempts/{submitted.json()['id']}",
        headers=_headers(tokens["student"]),
    )
    assert response.status_code == 404


def test_student_attempt_history_is_owned_filtered_and_summary_only(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    first_quiz = _generate_quiz(client, actors["course"], tokens["teacher"], title="First").json()
    second_quiz = _generate_quiz(client, actors["course"], tokens["teacher"], title="Second").json()
    for quiz in (first_quiz, second_quiz):
        assert client.post(
            f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"])
        ).status_code == 200

    first_attempt = _submit_all_answers(client, first_quiz, tokens["enrolled_student"]).json()
    second_attempt = _submit_all_answers(client, second_quiz, tokens["enrolled_student"]).json()
    with db_factory() as db:
        db.add(Enrollment(course_id=actors["course"], student_id=actors["student"]))
        db.commit()
    other_student_attempt = _submit_all_answers(client, first_quiz, tokens["student"]).json()

    url = "/api/v1/quiz-attempts"
    student_headers = _headers(tokens["enrolled_student"])
    all_attempts = client.get(url, headers=student_headers)
    filtered_quiz = client.get(url, headers=student_headers, params={"quiz_id": first_quiz["id"]})
    filtered_course = client.get(url, headers=student_headers, params={"course_id": actors["course"]})
    both_filters = client.get(
        url,
        headers=student_headers,
        params={"quiz_id": first_quiz["id"], "course_id": actors["course"]},
    )

    assert all_attempts.status_code == 200
    assert {item["id"] for item in all_attempts.json()} == {first_attempt["id"], second_attempt["id"]}
    assert all_attempts.json()[0]["quiz_title"] in {"First", "Second"}
    assert all_attempts.json()[0]["score"] == 100.0
    assert all_attempts.json()[0]["total_questions"] == 2
    assert "questions" not in all_attempts.json()[0]
    assert filtered_quiz.status_code == filtered_course.status_code == both_filters.status_code == 200
    assert [item["quiz_id"] for item in filtered_quiz.json()] == [first_quiz["id"]]
    assert len(filtered_course.json()) == 2
    assert len(both_filters.json()) == 1
    assert other_student_attempt["id"] not in {item["id"] for item in all_attempts.json()}


def test_attempt_history_requires_student_auth_and_course_enrollment(
    client, actors, tokens
):
    assert client.get("/api/v1/quiz-attempts").status_code == 401
    assert client.get(
        "/api/v1/quiz-attempts", headers=_headers(tokens["teacher"])
    ).status_code == 403
    assert client.get(
        "/api/v1/quiz-attempts",
        headers=_headers(tokens["student"]),
        params={"course_id": actors["course"]},
    ).status_code == 403


def test_attempt_rejects_incomplete_invalid_and_client_scored_submissions(
    client, db_factory, actors, tokens, retrieval_test_double, quiz_generation_test_double
):
    _add_ready_course_chunk(db_factory, actors, retrieval_test_double)
    quiz = _generate_quiz(client, actors["course"], tokens["teacher"]).json()
    client.post(f"/api/v1/quizzes/{quiz['id']}/publish", headers=_headers(tokens["teacher"]))
    url = f"/api/v1/quizzes/{quiz['id']}/attempts"
    headers = _headers(tokens["enrolled_student"])
    first_question = quiz["questions"][0]["id"]
    incomplete = client.post(url, headers=headers, json={"answers": [{"question_id": first_question, "option_id": "A"}]})
    invalid_option = client.post(
        url,
        headers=headers,
        json={"answers": [
            {"question_id": question["id"], "option_id": "Z" if index == 0 else "A"}
            for index, question in enumerate(quiz["questions"])
        ]},
    )
    forged_score = client.post(
        url,
        headers=headers,
        json={
            "score": 100,
            "answers": [
                {"question_id": question["id"], "option_id": "A"}
                for question in quiz["questions"]
            ],
        },
    )
    assert incomplete.status_code == invalid_option.status_code == forged_score.status_code == 422


def test_quiz_routes_require_authentication(client, actors):
    assert client.get(f"/api/v1/courses/{actors['course']}/quizzes").status_code == 401
    assert client.post(
        f"/api/v1/courses/{actors['course']}/quizzes/generate",
        json={"title": "Quiz", "question_count": 1},
    ).status_code == 401
