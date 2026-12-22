"""chunker 单元测试。

覆盖参数校验、空文本/短文本、空白清洗、中文标点断句和 overlap 重叠。
"""
import pytest

from app.services.chunker import chunk_text


@pytest.mark.parametrize(
    ("chunk_size", "overlap"),
    [(10, -1), (10, 10), (10, 11), (0, 0)],
)
def test_invalid_overlap_raises(chunk_size, overlap):
    """overlap 必须满足 0 <= overlap < chunk_size，否则抛 ValueError。"""
    with pytest.raises(ValueError):
        chunk_text("hello", chunk_size=chunk_size, overlap=overlap)


def test_empty_or_whitespace_text_returns_empty_list():
    """空串或纯空白文本返回空列表。"""
    assert chunk_text("") == []
    assert chunk_text("   \n\t ") == []


def test_short_text_returns_single_chunk():
    """文本长度不超过 chunk_size 时原样返回单个块。"""
    assert chunk_text("你好世界") == ["你好世界"]


def test_clean_normalizes_whitespace():
    """清洗空白：CRLF 归一、连续空白折叠、全角空格按空白处理。"""
    assert chunk_text("a\r\n\r\nb\t\tc\u3000d") == ["a\nb c d"]


def test_break_at_chinese_punctuation():
    """优先在 chunk_size 范围内的中文句号处断块，且每块不超过上限。"""
    text = "a" * 10 + "。" + "b" * 30
    chunks = chunk_text(text, chunk_size=20, overlap=0)
    assert chunks[0] == "a" * 10 + "。"
    assert len(chunks) > 1
    assert all(len(c) <= 20 for c in chunks)


def test_overlap_keeps_tail_of_previous_chunk():
    """相邻块保留前一块末尾 overlap 个字符，最后一块覆盖原文结尾。"""
    text = "abcdefghij" * 3
    chunks = chunk_text(text, chunk_size=10, overlap=2)
    assert chunks[0] == "abcdefghij"
    assert chunks[1] == "ijabcdefgh"
    assert chunks[-1].endswith(text[-1])
