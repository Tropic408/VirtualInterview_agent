import pytest

from app.services.chunker import chunk_text


@pytest.mark.parametrize(
    ("chunk_size", "overlap"),
    [(10, -1), (10, 10), (10, 11), (0, 0)],
)
def test_invalid_overlap_raises(chunk_size, overlap):
    with pytest.raises(ValueError):
        chunk_text("hello", chunk_size=chunk_size, overlap=overlap)


def test_empty_or_whitespace_text_returns_empty_list():
    assert chunk_text("") == []
    assert chunk_text("   \n\t ") == []


def test_short_text_returns_single_chunk():
    assert chunk_text("你好世界") == ["你好世界"]


def test_clean_normalizes_whitespace():
    assert chunk_text("a\r\n\r\nb\t\tc\u3000d") == ["a\nb c d"]


def test_break_at_chinese_punctuation():
    text = "a" * 10 + "。" + "b" * 30
    chunks = chunk_text(text, chunk_size=20, overlap=0)
    assert chunks[0] == "a" * 10 + "。"
    assert len(chunks) > 1
    assert all(len(c) <= 20 for c in chunks)


def test_overlap_keeps_tail_of_previous_chunk():
    text = "abcdefghij" * 3
    chunks = chunk_text(text, chunk_size=10, overlap=2)
    assert chunks[0] == "abcdefghij"
    assert chunks[1] == "ijabcdefgh"
    assert chunks[-1].endswith(text[-1])
