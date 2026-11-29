"""Split extracted PDF pages into overlapping, retrieval-sized text chunks."""

from dataclasses import dataclass
from collections.abc import Iterable


DEFAULT_CHUNK_SIZE = 500
DEFAULT_CHUNK_OVERLAP = 50
_SENTENCE_ENDINGS = (".", "!", "?")
_CLOSING_PUNCTUATION = '"\'”’)]}'


@dataclass(frozen=True, slots=True)
class TextChunk:
    """A text passage with its source document and PDF page information."""

    document_id: str
    chunk_index: int
    page_start: int
    page_end: int
    text: str
    word_count: int


def chunk_extracted_pages(
    document_id: str,
    pages: Iterable[tuple[int, str]],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[TextChunk]:
    """Create chunks from ``(page_number, text)`` pairs.

    Size and overlap are measured in whitespace-separated words. Page boundaries
    are kept intact so each chunk has a precise citation page. When a page needs
    multiple chunks, the splitter prefers a sentence ending near the size limit.
    """
    if not document_id or not document_id.strip():
        raise ValueError("document_id must not be empty")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")
    if overlap < 0:
        raise ValueError("overlap must not be negative")
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")

    chunks: list[TextChunk] = []
    for page_number, page_text in pages:
        if page_number < 1:
            raise ValueError("page numbers must be 1 or greater")

        words = page_text.split()
        if not words:
            continue

        sentence_boundaries = _sentence_boundaries(words)
        start = 0
        while start < len(words):
            max_end = min(start + chunk_size, len(words))
            end = max_end

            if max_end < len(words):
                valid_boundaries = [
                    boundary
                    for boundary in sentence_boundaries
                    if start < boundary <= max_end
                    and boundary >= max_end - max(1, chunk_size // 5)
                ]
                if valid_boundaries:
                    end = valid_boundaries[-1]

            # Rebuilding from words removes awkward extra whitespace from PDFs.
            chunk_text = " ".join(words[start:end]).strip()
            if chunk_text:
                chunks.append(
                    TextChunk(
                        document_id=document_id,
                        chunk_index=len(chunks),
                        page_start=page_number,
                        page_end=page_number,
                        text=chunk_text,
                        word_count=end - start,
                    )
                )

            if end == len(words):
                break

            # Ensure forward progress even when a very short sentence is found.
            start = max(start + 1, end - overlap)

    return chunks


def _sentence_boundaries(words: list[str]) -> list[int]:
    """Return word offsets immediately after simple sentence-ending marks."""
    boundaries = []
    for offset, word in enumerate(words, start=1):
        ending = word.rstrip(_CLOSING_PUNCTUATION)
        if ending.endswith(_SENTENCE_ENDINGS):
            boundaries.append(offset)
    return boundaries
