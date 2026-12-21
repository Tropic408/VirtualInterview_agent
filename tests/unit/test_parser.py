import io

import pytest
from docx import Document as DocxDocument

from app.services.parser import parse


def _make_pdf(text: str) -> bytes:
    """构造一个最小可解析 PDF，pypdf 能抽出 text。"""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length "
        + str(len(stream)).encode()
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode()
    return bytes(out)


def test_parse_txt_and_md():
    assert parse("note.txt", "你好".encode("utf-8")) == "你好"
    assert parse("note.md", "# 标题\n正文".encode("utf-8")) == "# 标题\n正文"
    assert parse("note.txt", b"ok\xffbad") == "okbad"


def test_parse_docx_skips_empty_paragraphs():
    doc = DocxDocument()
    doc.add_paragraph("第一段")
    doc.add_paragraph("")
    doc.add_paragraph("第二段")
    buf = io.BytesIO()
    doc.save(buf)
    assert parse("resume.docx", buf.getvalue()) == "第一段\n第二段"


def test_parse_pdf_extracts_text():
    text = parse("resume.pdf", _make_pdf("Hello VirtualInterview"))
    assert "Hello VirtualInterview" in text


def test_parse_unsupported_extension():
    with pytest.raises(RuntimeError, match="暂不支持"):
        parse("a.exe", b"x")


def test_parse_corrupt_files_raise():
    with pytest.raises(RuntimeError, match="失败"):
        parse("bad.pdf", b"not a pdf")
    with pytest.raises(RuntimeError, match="失败"):
        parse("bad.docx", b"not a docx")


def test_parse_empty_txt_returns_empty_string():
    assert parse("empty.txt", b"") == ""
    assert parse("empty.md", b"") == ""
