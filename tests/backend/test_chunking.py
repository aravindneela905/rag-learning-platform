import pytest

from app.services.chunking import chunk_extracted_pages


def test_short_page_produces_one_non_empty_chunk():
    chunks = chunk_extracted_pages("doc-1", [(1, "Plants use sunlight. They grow.")])

    assert len(chunks) == 1
    assert chunks[0].text == "Plants use sunlight. They grow."
    assert chunks[0].word_count == 5


def test_long_page_is_split_and_chunks_overlap_by_configured_word_count():
    text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    chunks = chunk_extracted_pages("doc-1", [(1, text)], chunk_size=5, overlap=2)

    assert [chunk.text for chunk in chunks] == [
        "alpha beta gamma delta epsilon",
        "delta epsilon zeta eta theta",
        "eta theta iota kappa lambda",
        "kappa lambda mu",
    ]
    assert all(chunk.word_count <= 5 for chunk in chunks)


def test_split_prefers_sentence_boundary_near_chunk_limit():
    text = "Alpha beta. Gamma delta. Epsilon zeta. Eta theta."
    chunks = chunk_extracted_pages("doc-1", [(4, text)], chunk_size=5, overlap=1)

    assert chunks[0].text == "Alpha beta. Gamma delta."
    assert chunks[0].text.endswith(".")
    assert all(chunk.word_count <= 5 for chunk in chunks)


def test_document_id_page_numbers_and_global_chunk_indexes_are_preserved():
    chunks = chunk_extracted_pages(
        "document-42",
        [(2, "one two three four"), (7, "five six seven eight")],
        chunk_size=2,
        overlap=0,
    )

    assert [chunk.document_id for chunk in chunks] == ["document-42"] * 4
    assert [chunk.chunk_index for chunk in chunks] == [0, 1, 2, 3]
    assert [(chunk.page_start, chunk.page_end) for chunk in chunks] == [
        (2, 2),
        (2, 2),
        (7, 7),
        (7, 7),
    ]


def test_empty_and_whitespace_only_pages_do_not_create_chunks():
    chunks = chunk_extracted_pages("doc-1", [(1, ""), (2, " \n  ")])

    assert chunks == []


def test_sentence_longer_than_chunk_size_is_split_without_empty_chunks():
    text = "one two three four five six seven eight nine"
    chunks = chunk_extracted_pages("doc-1", [(1, text)], chunk_size=4, overlap=1)

    assert all(chunk.text for chunk in chunks)
    assert all(chunk.word_count <= 4 for chunk in chunks)
    assert " ".join(chunk.text for chunk in chunks).count("one") == 1
    assert chunks[0].text.split()[0] == "one"
    assert chunks[-1].text.split()[-1] == "nine"


@pytest.mark.parametrize(
    ("chunk_size", "overlap"),
    [(0, 0), (4, -1), (4, 4)],
)
def test_invalid_chunk_settings_raise_value_error(chunk_size, overlap):
    with pytest.raises(ValueError):
        chunk_extracted_pages("doc-1", [(1, "some text")], chunk_size, overlap)
