"""Generate local text embeddings with Sentence Transformers."""

from collections.abc import Sequence


DEFAULT_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


class EmbeddingModelLoadError(RuntimeError):
    """Raised when the embedding model or its local files are unavailable."""


class EmbeddingService:
    """Load one embedding model and reuse it for single or batched text."""

    def __init__(self, model_name: str = DEFAULT_MODEL_NAME, model=None) -> None:
        if not isinstance(model_name, str) or not model_name.strip():
            raise ValueError("model_name must be a non-empty string")
        self.model_name = model_name
        # Supplying a model is useful for tests and for dependency injection.
        self._model = model

    def load_model(self):
        """Load the model from the local Hugging Face cache, without downloading."""
        if self._model is not None:
            return self._model

        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise EmbeddingModelLoadError(
                "Sentence Transformers is not installed. Install the backend dependencies first."
            ) from exc

        try:
            self._model = SentenceTransformer(
                self.model_name,
                local_files_only=True,
            )
        except Exception as exc:
            raise EmbeddingModelLoadError(
                f"Could not load {self.model_name!r} from the local model cache. "
                "Model downloads are disabled for this service."
            ) from exc

        return self._model

    def embed_text(self, text: str) -> list[float]:
        """Convert one non-empty string into a plain Python numeric vector."""
        self._validate_text(text, position="text")
        return self.embed_texts([text])[0]

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Convert multiple non-empty strings into vectors, preserving input order.

        An empty list returns an empty list. Blank or non-string elements are
        rejected so output vectors always correspond one-to-one with input text.
        """
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise TypeError("texts must be a sequence of strings")
        if not texts:
            return []

        for index, text in enumerate(texts):
            self._validate_text(text, position=f"texts[{index}]")

        vectors = self.load_model().encode(list(texts), convert_to_numpy=True)
        if len(vectors) != len(texts):
            raise RuntimeError("The embedding model returned a different number of vectors than input texts")

        return [[float(value) for value in vector] for vector in vectors]

    @staticmethod
    def _validate_text(text: str, position: str) -> None:
        if not isinstance(text, str):
            raise TypeError(f"{position} must be a string")
        if not text.strip():
            raise ValueError(f"{position} must not be empty or whitespace-only")
