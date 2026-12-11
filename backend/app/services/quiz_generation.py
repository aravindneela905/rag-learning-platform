"""Grounded MCQ quiz generation and persistence."""

from collections.abc import Mapping, Sequence
import logging
from time import perf_counter
from typing import Protocol

from sqlalchemy.orm import Session

from app.models.entities import Course, Question, Quiz, new_id
from app.services.retrieval import PassageRetrievalService


MAX_QUIZ_QUESTIONS = 20
MAX_QUIZ_CONTEXT_CHARACTERS = 24_000
MAX_QUIZ_PASSAGE_CHARACTERS = 2_500
OPTION_IDS = ("A", "B", "C", "D")
logger = logging.getLogger(__name__)


class QuizProvider(Protocol):
    def generate_quiz(
        self,
        *,
        title: str,
        question_count: int,
        passages: Sequence[dict[str, str]],
    ) -> dict: ...


class QuizSourceUnavailableError(RuntimeError):
    """The course has no ready, retrievable learning content."""


class InvalidGeneratedQuizError(ValueError):
    """The model output does not satisfy the quiz contract."""

    CATEGORIES = {
        "Generated quiz has an invalid response shape": "quiz_response_shape",
        "Generated quiz did not contain the requested number of questions": "question_count",
        "Generated question has an invalid response shape": "question_response_shape",
        "Generated question text must not be empty": "question_text",
        "Generated questions must be distinct": "duplicate_question",
        "Every generated question must include an explanation": "missing_explanation",
        "Every generated question must have exactly four options": "option_count",
        "Generated options must contain only id and text": "option_shape",
        "Generated option IDs and text must be valid strings": "option_values",
        "Generated answer options must be distinct": "duplicate_options",
        "Generated option IDs must be exactly A, B, C, and D": "option_ids",
        "Generated question must have exactly one valid correct option": "correct_option",
        "Generated question references an unsupported source chunk": "source_chunk_ids",
    }

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.category = self.CATEGORIES.get(message, "unknown_validation")
        self.retrieved_chunk_count = 0
        self.selected_document_count = 0


class QuizGenerationService:
    """Retrieve course chunks, validate generated MCQs, and save a draft."""

    def __init__(
        self,
        *,
        retrieval_service: PassageRetrievalService,
        llm_provider: QuizProvider,
    ) -> None:
        self.retrieval_service = retrieval_service
        self.llm_provider = llm_provider

    def generate_draft(
        self,
        db: Session,
        *,
        course: Course,
        teacher_id: str,
        title: str,
        question_count: int,
        document_ids: Sequence[str] | None = None,
    ) -> Quiz:
        started = perf_counter()
        metrics: dict[str, object] = {
            "stage": "request_validation",
            "retrieval_seconds": 0.0,
            "mcq_validation_seconds": 0.0,
            "provenance_validation_seconds": 0.0,
            "database_persistence_seconds": 0.0,
            "retrieved_chunk_count": 0,
            "total_context_characters": 0,
        }
        outcome = "failure"
        error_category = "generation_failed"
        try:
            quiz = self._generate_draft(
                db, course=course, teacher_id=teacher_id, title=title,
                question_count=question_count, document_ids=document_ids, metrics=metrics,
            )
            outcome = "success"
            error_category = "none"
            return quiz
        except InvalidGeneratedQuizError as exc:
            error_category = exc.category
            raise
        except QuizSourceUnavailableError:
            error_category = "no_source"
            raise
        except Exception as exc:
            # Categories are fixed labels; exception text can contain user/model data.
            error_category = "provider_unavailable" if exc.__class__.__name__ == "LLMUnavailableError" else "generation_failed"
            raise
        finally:
            logger.info(
                "Quiz generation diagnostics: question_count=%s retrieved_chunk_count=%s "
                "total_context_characters=%s model=%s timeout_seconds=%s "
                "pdf_retrieval_seconds=%.6f mcq_validation_seconds=%.6f "
                "provenance_validation_seconds=%.6f database_persistence_seconds=%.6f "
                "total_generation_seconds=%.6f outcome=%s failed_stage=%s error_category=%s",
                question_count, metrics["retrieved_chunk_count"], metrics["total_context_characters"],
                getattr(self.llm_provider, "model", "unknown"),
                getattr(self.llm_provider, "timeout_seconds", "unknown"),
                metrics["retrieval_seconds"], metrics["mcq_validation_seconds"],
                metrics["provenance_validation_seconds"], metrics["database_persistence_seconds"],
                perf_counter() - started, outcome,
                "none" if outcome == "success" else metrics["stage"], error_category,
            )

    def _generate_draft(
        self,
        db: Session,
        *,
        course: Course,
        teacher_id: str,
        title: str,
        question_count: int,
        document_ids: Sequence[str] | None,
        metrics: dict[str, object],
    ) -> Quiz:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise ValueError("title must contain 1 to 200 characters")
        if isinstance(question_count, bool) or not isinstance(question_count, int):
            raise ValueError("question_count must be an integer")
        if not 1 <= question_count <= MAX_QUIZ_QUESTIONS:
            raise ValueError(f"question_count must be between 1 and {MAX_QUIZ_QUESTIONS}")

        resolved_document_ids = None
        if document_ids is not None:
            if isinstance(document_ids, (str, bytes)):
                raise ValueError("document_ids must be a sequence of document IDs")
            normalized_document_ids = []
            for index, document_id in enumerate(document_ids):
                if not isinstance(document_id, str) or not document_id.strip():
                    raise ValueError(f"document_ids[{index}] must be a non-empty string")
                normalized_document_ids.append(document_id.strip())
            if len(normalized_document_ids) != len(set(normalized_document_ids)):
                raise ValueError("document_ids must not contain duplicates")
            resolved_document_ids = sorted(normalized_document_ids)

        metrics["stage"] = "pdf_retrieval"
        retrieval_started = perf_counter()
        try:
            passages = self.retrieval_service.search_course(
                db,
                f"Key concepts and learning objectives for quiz: {title.strip()}",
                course_id=course.id,
                limit=min(max(question_count * 2, 5), 20),
                document_ids=resolved_document_ids,
            )
        finally:
            metrics["retrieval_seconds"] = perf_counter() - retrieval_started
        context: list[dict[str, str]] = []
        seen_chunk_ids: set[str] = set()
        used_characters = 0
        for passage in passages:
            if not passage.chunk_id or passage.chunk_id in seen_chunk_ids or not passage.text.strip():
                continue
            remaining = MAX_QUIZ_CONTEXT_CHARACTERS - used_characters
            if remaining <= 0:
                break
            text = passage.text[: min(MAX_QUIZ_PASSAGE_CHARACTERS, remaining)]
            if not text.strip():
                continue
            context.append({"chunk_id": passage.chunk_id, "text": text})
            seen_chunk_ids.add(passage.chunk_id)
            used_characters += len(text)
        if not context:
            raise QuizSourceUnavailableError("No ready course material was found for quiz generation")
        metrics["retrieved_chunk_count"] = len(context)
        metrics["total_context_characters"] = used_characters

        metrics["stage"] = "ollama_generation"
        generated = self.llm_provider.generate_quiz(
            title=title.strip(),
            question_count=question_count,
            passages=context,
        )
        metrics["stage"] = "mcq_validation"
        try:
            questions = self._validate_generated_questions(
                generated, question_count, seen_chunk_ids,
                metrics=metrics,
            )
        except InvalidGeneratedQuizError as exc:
            exc.retrieved_chunk_count = len(context)
            exc.selected_document_count = len(resolved_document_ids or [])
            raise

        metrics["stage"] = "database_persistence"
        persistence_started = perf_counter()
        quiz = Quiz(
            id=new_id(),
            course_id=course.id,
            created_by=teacher_id,
            title=title.strip(),
            status="draft",
            source_document_ids=resolved_document_ids or [],
        )
        db.add(quiz)
        try:
            db.flush()
            db.add_all(
                [
                    Question(
                        id=new_id(),
                        quiz_id=quiz.id,
                        position=position,
                        question_text=item["question_text"],
                        question_type="mcq",
                        options=item["options"],
                        correct_answer=item["correct_option_id"],
                        explanation=item["explanation"],
                        source_chunk_ids=item["source_chunk_ids"],
                    )
                    for position, item in enumerate(questions, start=1)
                ]
            )
            db.commit()
            db.refresh(quiz)
        except Exception:
            db.rollback()
            raise
        finally:
            metrics["database_persistence_seconds"] = perf_counter() - persistence_started
        return quiz

    @staticmethod
    def _validate_generated_questions(
        generated: object,
        expected_count: int,
        supplied_chunk_ids: set[str],
        *,
        metrics: dict[str, object] | None = None,
    ) -> list[dict]:
        validation_started = perf_counter()
        if metrics is not None:
            metrics["stage"] = "mcq_validation"
        try:
            return QuizGenerationService._validate_generated_questions_impl(
                generated, expected_count, supplied_chunk_ids, metrics=metrics,
            )
        finally:
            if metrics is not None:
                total_validation_seconds = perf_counter() - validation_started
                metrics["mcq_validation_seconds"] = max(
                    0.0,
                    total_validation_seconds - float(metrics["provenance_validation_seconds"]),
                )

    @staticmethod
    def _validate_generated_questions_impl(
        generated: object,
        expected_count: int,
        supplied_chunk_ids: set[str],
        *,
        metrics: dict[str, object] | None = None,
    ) -> list[dict]:
        if not isinstance(generated, dict) or set(generated) != {"questions"}:
            raise InvalidGeneratedQuizError("Generated quiz has an invalid response shape")
        generated_questions = generated.get("questions")
        if not isinstance(generated_questions, list) or len(generated_questions) != expected_count:
            raise InvalidGeneratedQuizError("Generated quiz did not contain the requested number of questions")

        validated: list[dict] = []
        question_texts: set[str] = set()
        required_fields = {"question_text", "options", "correct_option_id", "explanation", "source_chunk_ids"}
        for item in generated_questions:
            if metrics is not None:
                metrics["stage"] = "mcq_validation"
            if not isinstance(item, Mapping) or set(item) != required_fields:
                raise InvalidGeneratedQuizError("Generated question has an invalid response shape")
            question_text = item["question_text"]
            explanation = item["explanation"]
            options = item["options"]
            correct_option_id = item["correct_option_id"]
            chunk_ids = item["source_chunk_ids"]
            if not isinstance(question_text, str) or not question_text.strip():
                raise InvalidGeneratedQuizError("Generated question text must not be empty")
            normalized_text = question_text.strip().casefold()
            if normalized_text in question_texts:
                raise InvalidGeneratedQuizError("Generated questions must be distinct")
            question_texts.add(normalized_text)
            if not isinstance(explanation, str) or not explanation.strip():
                raise InvalidGeneratedQuizError("Every generated question must include an explanation")
            if not isinstance(options, list) or len(options) != len(OPTION_IDS):
                raise InvalidGeneratedQuizError("Every generated question must have exactly four options")

            validated_options = []
            option_ids = []
            option_texts = set()
            for option in options:
                if not isinstance(option, Mapping) or set(option) != {"id", "text"}:
                    raise InvalidGeneratedQuizError("Generated options must contain only id and text")
                option_id = option["id"]
                option_text = option["text"]
                if not isinstance(option_id, str) or not isinstance(option_text, str) or not option_text.strip():
                    raise InvalidGeneratedQuizError("Generated option IDs and text must be valid strings")
                option_ids.append(option_id)
                normalized_option_text = option_text.strip().casefold()
                if normalized_option_text in option_texts:
                    raise InvalidGeneratedQuizError("Generated answer options must be distinct")
                option_texts.add(normalized_option_text)
                validated_options.append({"id": option_id, "text": option_text.strip()})
            if option_ids != list(OPTION_IDS):
                raise InvalidGeneratedQuizError("Generated option IDs must be exactly A, B, C, and D")
            if correct_option_id not in OPTION_IDS:
                raise InvalidGeneratedQuizError("Generated question must have exactly one valid correct option")

            if metrics is not None:
                metrics["stage"] = "provenance_validation"
            provenance_started = perf_counter()
            invalid_provenance = (
                not isinstance(chunk_ids, list)
                or not chunk_ids
                or any(not isinstance(chunk_id, str) for chunk_id in chunk_ids)
                or len(chunk_ids) != len(set(chunk_ids))
                or any(chunk_id not in supplied_chunk_ids for chunk_id in chunk_ids)
            )
            if metrics is not None:
                metrics["provenance_validation_seconds"] = float(metrics["provenance_validation_seconds"]) + (perf_counter() - provenance_started)
            if invalid_provenance:
                raise InvalidGeneratedQuizError("Generated question references an unsupported source chunk")
            validated.append(
                {
                    "question_text": question_text.strip(),
                    "options": validated_options,
                    "correct_option_id": correct_option_id,
                    "explanation": explanation.strip(),
                    "source_chunk_ids": chunk_ids,
                }
            )
        return validated
