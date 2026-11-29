import sys
from types import SimpleNamespace

import pytest

from app.ai_services.embeddings import (
    DEFAULT_MODEL_NAME,
    EmbeddingModelLoadError,
    EmbeddingService,
)


class FakeEmbeddingModel:
    def __init__(self):
        self.calls = []

    def encode(self, texts, convert_to_numpy):
        self.calls.append((texts, convert_to_numpy))
        return [[float(len(text)), 0.25, 0.75] for text in texts]


def test_load_model_uses_the_requested_model_and_disables_downloads(monkeypatch):
    calls = []

    def fake_sentence_transformer(model_name, *, local_files_only):
        calls.append((model_name, local_files_only))
        return FakeEmbeddingModel()

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        SimpleNamespace(SentenceTransformer=fake_sentence_transformer),
    )
    service = EmbeddingService()

    model = service.load_model()

    assert calls == [(DEFAULT_MODEL_NAME, True)]
    assert model is service.load_model()


def test_embed_text_returns_one_numeric_vector():
    model = FakeEmbeddingModel()
    service = EmbeddingService(model=model)

    vector = service.embed_text("hello world")

    assert vector == [11.0, 0.25, 0.75]
    assert all(isinstance(value, float) for value in vector)
    assert model.calls == [(["hello world"], True)]


def test_embed_texts_returns_one_vector_per_input_in_order():
    model = FakeEmbeddingModel()
    service = EmbeddingService(model=model)

    vectors = service.embed_texts(["first", "second text"])

    assert vectors == [[5.0, 0.25, 0.75], [11.0, 0.25, 0.75]]
    assert model.calls == [(["first", "second text"], True)]


def test_empty_batch_returns_empty_list_without_loading_model():
    service = EmbeddingService()

    assert service.embed_texts([]) == []
    assert service._model is None


@pytest.mark.parametrize("value", ["", "   ", "\n\t"])
def test_single_blank_text_is_rejected(value):
    service = EmbeddingService(model=FakeEmbeddingModel())

    with pytest.raises(ValueError, match="must not be empty"):
        service.embed_text(value)


def test_batch_with_blank_text_is_rejected():
    service = EmbeddingService(model=FakeEmbeddingModel())

    with pytest.raises(ValueError, match=r"texts\[1\]"):
        service.embed_texts(["valid text", "   "])


@pytest.mark.parametrize("value", [None, 42, ["valid", None]])
def test_invalid_text_input_is_rejected(value):
    service = EmbeddingService(model=FakeEmbeddingModel())

    with pytest.raises(TypeError):
        if isinstance(value, list):
            service.embed_texts(value)
        else:
            service.embed_text(value)


def test_model_load_error_explains_that_downloads_are_disabled(monkeypatch):
    def fail_to_load(*args, **kwargs):
        raise OSError("model cache is empty")

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        SimpleNamespace(SentenceTransformer=fail_to_load),
    )
    service = EmbeddingService()

    with pytest.raises(EmbeddingModelLoadError, match="downloads are disabled"):
        service.load_model()
