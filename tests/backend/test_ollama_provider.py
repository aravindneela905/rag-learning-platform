"""Unit tests for the Ollama HTTP boundary; no live server is required."""

from io import BytesIO
from http.client import IncompleteRead
import json
import logging
from urllib.error import HTTPError, URLError

import pytest

from app.ai_services import ollama_provider
from app.ai_services.ollama_provider import OllamaLLMProvider
from app.core.config import Settings
from app.services.chatbot import ChatContextPassage, LLMProviderResponse, LLMUnavailableError


def _passages():
    return [
        ChatContextPassage(
            source_id="S1",
            document_id="doc-1",
            original_filename="notes.pdf",
            page_start=2,
            page_end=3,
            text="Photosynthesis converts light energy into chemical energy.",
        )
    ]


def _ollama_envelope(content, **metadata):
    return json.dumps({**metadata, "message": {"content": json.dumps(content)}}).encode("utf-8")


class FakeResponse(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_generate_answer_posts_structured_grounded_request(monkeypatch):
    captured = {}

    def fake_urlopen(request, *, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["payload"] = json.loads(request.data)
        captured["timeout"] = timeout
        return FakeResponse(_ollama_envelope({"answer": "It stores energy [S1].", "source_ids": ["S1"]}))

    monkeypatch.setattr(ollama_provider, "urlopen", fake_urlopen)
    provider = OllamaLLMProvider(timeout_seconds=45)
    result = provider.generate_answer(
        question="What does photosynthesis do?",
        instructions="Answer from notes only.",
        passages=_passages(),
    )

    assert result == LLMProviderResponse(answer="It stores energy [S1].", source_ids=["S1"])
    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["method"] == "POST"
    assert captured["timeout"] == 45
    payload = captured["payload"]
    assert payload["model"] == "qwen3:1.7b"
    assert payload["stream"] is False
    assert payload["format"] == "json"
    assert payload["messages"][0] == {"role": "system", "content": "Answer from notes only."}
    assert '"source_id": "S1"' in payload["messages"][1]["content"]
    assert "Photosynthesis converts light energy" in payload["messages"][1]["content"]
    prompt = payload["messages"][1]["content"]
    assert "Only cite source_id values present" in prompt
    assert "never invent a source ID" in prompt
    assert "every [S#] marker in answer must have its matching ID" in prompt
    assert "every ID in source_ids must appear as a marker" in prompt
    assert "Set source_ids to an empty array" in prompt


def test_generate_quiz_posts_local_json_request_with_source_chunk_ids(monkeypatch):
    captured = {}
    generated = {"questions": []}

    def fake_urlopen(request, *, timeout):
        captured["payload"] = json.loads(request.data)
        captured["timeout"] = timeout
        return FakeResponse(_ollama_envelope(generated))

    monkeypatch.setattr(ollama_provider, "urlopen", fake_urlopen)
    provider = OllamaLLMProvider(model="qwen3:1.7b-test", timeout_seconds=37)
    passages = [{"chunk_id": "chunk-1", "text": "Mitochondria produce ATP."}]
    result = provider.generate_quiz(title="Cell Biology", question_count=2, passages=passages)

    assert result == generated
    assert captured["timeout"] == 37
    payload = captured["payload"]
    assert payload["model"] == "qwen3:1.7b-test"
    assert payload["stream"] is False
    assert payload["format"] == "json"
    prompt = payload["messages"][0]["content"]
    assert "exactly four distinct options" in prompt
    assert "exactly one correct_option_id" in prompt
    assert "Never invent source chunk IDs" in prompt
    assert '"chunk_id": "chunk-1"' in prompt
    assert "Question count: 2" in prompt


def test_generate_quiz_logs_timing_metadata_without_prompt_or_passage_content(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=ollama_provider.__name__)
    private_passage = "PRIVATE PDF CONTENT THAT MUST NOT APPEAR IN LOGS"

    monkeypatch.setattr(
        ollama_provider,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(_ollama_envelope({"questions": []})),
    )
    provider = OllamaLLMProvider(model="qwen3:1.7b-test", timeout_seconds=37)
    provider.generate_quiz(
        title="Cell Biology", question_count=1,
        passages=[{"chunk_id": "private-chunk-id", "text": private_passage}],
    )

    diagnostic = "\n".join(record.getMessage() for record in caplog.records)
    assert "prompt_construction_seconds=" in diagnostic
    assert "ollama_generation_seconds=" in diagnostic
    assert "json_parsing_seconds=" in diagnostic
    assert "prompt_characters=" in diagnostic
    assert "total_context_characters=" in diagnostic
    assert "model=qwen3:1.7b-test" in diagnostic
    assert "timeout_seconds=37.000" in diagnostic
    assert "outcome=success" in diagnostic
    assert private_passage not in diagnostic
    assert "private-chunk-id" not in diagnostic


def test_generate_quiz_logs_ollama_performance_metadata_as_seconds(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=ollama_provider.__name__)
    metadata = {
        "load_duration": 1_250_000_000,
        "prompt_eval_duration": 2_500_000_000,
        "eval_duration": 4_000_000_000,
        "prompt_eval_count": 123,
        "eval_count": 45,
        "total_duration": 8_000_000_000,
    }
    monkeypatch.setattr(
        ollama_provider, "urlopen",
        lambda *args, **kwargs: FakeResponse(_ollama_envelope({"questions": []}, **metadata)),
    )

    OllamaLLMProvider().generate_quiz(
        title="Cell Biology", question_count=1,
        passages=[{"chunk_id": "chunk-1", "text": "private passage"}],
    )

    diagnostic = "\n".join(record.getMessage() for record in caplog.records)
    assert "ollama_load_duration_seconds=1.25" in diagnostic
    assert "ollama_prompt_eval_duration_seconds=2.5" in diagnostic
    assert "ollama_eval_duration_seconds=4.0" in diagnostic
    assert "ollama_prompt_eval_count=123" in diagnostic
    assert "ollama_eval_count=45" in diagnostic
    assert "ollama_total_duration_seconds=8.0" in diagnostic
    assert "private passage" not in diagnostic
    assert '"questions"' not in diagnostic


def test_generate_quiz_missing_or_invalid_ollama_metadata_is_safe(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=ollama_provider.__name__)
    monkeypatch.setattr(
        ollama_provider, "urlopen",
        lambda *args, **kwargs: FakeResponse(_ollama_envelope(
            {"questions": []},
            load_duration="secret", prompt_eval_duration=-1, eval_duration=True,
            prompt_eval_count=1.5, eval_count=None, total_duration=10**400,
        )),
    )

    OllamaLLMProvider().generate_quiz(
        title="Cell Biology", question_count=1,
        passages=[{"chunk_id": "chunk-1", "text": "notes"}],
    )

    diagnostic = "\n".join(record.getMessage() for record in caplog.records)
    for field in (
        "ollama_load_duration_seconds", "ollama_prompt_eval_duration_seconds",
        "ollama_eval_duration_seconds", "ollama_prompt_eval_count", "ollama_eval_count",
        "ollama_total_duration_seconds",
    ):
        assert f"{field}=na" in diagnostic
    assert "secret" not in diagnostic


def test_generate_quiz_missing_ollama_metadata_logs_na(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=ollama_provider.__name__)
    monkeypatch.setattr(
        ollama_provider, "urlopen",
        lambda *args, **kwargs: FakeResponse(_ollama_envelope({"questions": []})),
    )

    OllamaLLMProvider().generate_quiz(
        title="Cell Biology", question_count=1,
        passages=[{"chunk_id": "chunk-1", "text": "notes"}],
    )

    diagnostic = "\n".join(record.getMessage() for record in caplog.records)
    assert "ollama_load_duration_seconds=na" in diagnostic
    assert "ollama_total_duration_seconds=na" in diagnostic


def test_generate_quiz_logs_safe_failure_stage(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=ollama_provider.__name__)

    def fail(*args, **kwargs):
        raise TimeoutError("private timeout detail")

    monkeypatch.setattr(ollama_provider, "urlopen", fail)
    provider = OllamaLLMProvider(timeout_seconds=37)
    with pytest.raises(LLMUnavailableError, match="request failed"):
        provider.generate_quiz(
            title="Cell Biology", question_count=1,
            passages=[{"chunk_id": "chunk-1", "text": "notes"}],
        )

    diagnostic = "\n".join(record.getMessage() for record in caplog.records)
    assert "failed_stage=ollama_generation" in diagnostic
    assert "error_category=ollama_request_failed" in diagnostic
    assert "outcome=failure" in diagnostic
    assert "private timeout detail" not in diagnostic


@pytest.mark.parametrize(
    "content",
    [
        {"answer": "   ", "source_ids": ["S1"]},
        {"answer": "Answer [S1]", "source_ids": "S1"},
        {"answer": "Answer [S1]", "source_ids": [1]},
        {"answer": "Answer [S1]"},
        [],
    ],
)
def test_invalid_model_content_fails_closed(monkeypatch, content):
    monkeypatch.setattr(ollama_provider, "urlopen", lambda *args, **kwargs: FakeResponse(_ollama_envelope(content)))
    with pytest.raises(LLMUnavailableError, match="invalid response"):
        OllamaLLMProvider().generate_answer(question="Q?", instructions="I", passages=_passages())


@pytest.mark.parametrize(
    "failure",
    [
        URLError("private connection detail"),
        TimeoutError("private timeout detail"),
        HTTPError("http://localhost", 500, "private response detail", {}, BytesIO(b"secret")),
    ],
)
def test_transport_errors_do_not_expose_internal_details(monkeypatch, failure):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(ollama_provider, "urlopen", fail)
    with pytest.raises(LLMUnavailableError) as caught:
        OllamaLLMProvider().generate_answer(question="Q?", instructions="I", passages=_passages())
    assert "private" not in str(caught.value)
    assert "secret" not in str(caught.value)


def test_incomplete_http_response_is_reported_as_generic_unavailable(monkeypatch):
    class BrokenReadResponse(FakeResponse):
        def read(self, *args, **kwargs):
            raise IncompleteRead(b"partial-private-body", 100)

    monkeypatch.setattr(ollama_provider, "urlopen", lambda *args, **kwargs: BrokenReadResponse(b""))
    with pytest.raises(LLMUnavailableError) as caught:
        OllamaLLMProvider().generate_answer(question="Q?", instructions="I", passages=_passages())

    assert str(caught.value) == "Ollama request failed"
    assert "partial-private-body" not in str(caught.value)


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"message":{"content":4}}', b"\xff"])
def test_invalid_ollama_envelope_fails_closed(monkeypatch, body):
    monkeypatch.setattr(ollama_provider, "urlopen", lambda *args, **kwargs: FakeResponse(body))
    with pytest.raises(LLMUnavailableError, match="invalid response"):
        OllamaLLMProvider().generate_answer(question="Q?", instructions="I", passages=_passages())


@pytest.mark.parametrize("timeout", [0, -1, True])
def test_provider_requires_positive_timeout(timeout):
    with pytest.raises(ValueError, match="positive"):
        OllamaLLMProvider(timeout_seconds=timeout)


def test_ollama_settings_use_rag_environment_variables(monkeypatch):
    defaults = Settings(_env_file=None)
    assert defaults.ollama_base_url == "http://localhost:11434"
    assert defaults.ollama_model == "qwen3:1.7b"
    assert defaults.ollama_timeout_seconds == 300

    monkeypatch.setenv("RAG_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("RAG_OLLAMA_MODEL", "qwen3:1.7b-test")
    monkeypatch.setenv("RAG_OLLAMA_TIMEOUT_SECONDS", "37")
    configured = Settings(_env_file=None)
    assert configured.ollama_base_url == "http://127.0.0.1:11434"
    assert configured.ollama_model == "qwen3:1.7b-test"
    assert configured.ollama_timeout_seconds == 37

    monkeypatch.setenv("RAG_OLLAMA_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)
