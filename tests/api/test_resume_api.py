"""POST /api/resume 接口测试（计划第 6 节）。

按当前实现断言：成功 200 且 preview 只截前 200 字；不支持格式/空文件/空解析结果 400；
超过 10 MB 413；数据库异常 500。
"""
import io
import logging

import pytest
from docx import Document as DocxDocument
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api import resume as resume_api
from app.models.interview import Resume


@pytest.mark.parametrize(
    ("filename", "text"),
    [
        ("resume.txt", "简历内容" * 80),
        ("resume.md", "# 简历\n" + "项目经历" * 60),
    ],
)
async def test_upload_resume_success_returns_preview_only(
    api_client, db_session_factory, filename, text
):
    """支持格式返回 {resume_id, filename, char_count, preview}，不返回全文。"""
    resp = await api_client.post(
        "/api/resume",
        files={"file": (filename, text.encode("utf-8"), "text/plain")},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"resume_id", "filename", "char_count", "preview"}
    assert body["filename"] == filename
    assert body["char_count"] == len(text)
    assert body["preview"] == text.strip()[:200]
    assert len(body["preview"]) <= 200
    assert "text" not in body

    with db_session_factory() as session:
        row = session.get(Resume, body["resume_id"])
        assert row is not None
        assert row.filename == filename
        assert row.text == text
        assert row.char_count == len(text)


async def test_upload_resume_docx_supported(api_client, db_session_factory):
    """docx 简历也能解析并入库。"""
    doc = DocxDocument()
    doc.add_paragraph("张三的简历")
    doc.add_paragraph("")
    doc.add_paragraph("熟悉 FastAPI")
    buf = io.BytesIO()
    doc.save(buf)

    resp = await api_client.post(
        "/api/resume",
        files={
            "file": (
                "resume.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["char_count"] == len("张三的简历\n熟悉 FastAPI")
    assert body["preview"] == "张三的简历\n熟悉 FastAPI"
    with db_session_factory() as session:
        assert session.get(Resume, body["resume_id"]).text == "张三的简历\n熟悉 FastAPI"


@pytest.mark.parametrize(
    ("filename", "data", "match"),
    [
        ("resume.exe", b"x", "暂不支持"),
        ("bad.pdf", b"not a pdf", "解析"),
    ],
)
async def test_upload_resume_unsupported_or_corrupt_returns_400(
    api_client, filename, data, match
):
    """不支持的扩展名或损坏文件返回 400。"""
    resp = await api_client.post(
        "/api/resume", files={"file": (filename, data, "application/octet-stream")}
    )

    assert resp.status_code == 400
    assert match in resp.json()["detail"]


async def test_upload_resume_empty_file_returns_400(api_client):
    """空文件返回 400。"""
    resp = await api_client.post(
        "/api/resume", files={"file": ("empty.txt", b"", "text/plain")}
    )

    assert resp.status_code == 400
    assert resp.json()["detail"] == "空文件"


async def test_upload_resume_empty_parse_result_returns_400(api_client):
    """解析结果为空（纯空白）返回 400。"""
    resp = await api_client.post(
        "/api/resume", files={"file": ("blank.txt", b"   \n\t", "text/plain")}
    )

    assert resp.status_code == 400
    assert resp.json()["detail"] == "解析结果为空，可能是扫描件或加密 PDF"


async def test_upload_resume_too_large_returns_413(api_client, db_session_factory):
    """超过 MAX_RESUME_BYTES（10 MB）返回 413。"""
    data = b"a" * (resume_api.MAX_RESUME_BYTES + 1)

    resp = await api_client.post(
        "/api/resume", files={"file": ("big.txt", data, "text/plain")}
    )

    assert resp.status_code == 413
    assert resp.json()["detail"] == "文件超过 10 MB 上限"
    with db_session_factory() as session:
        assert session.query(Resume).count() == 0


async def test_upload_resume_database_error_returns_500(
    api_client, db_session_factory, monkeypatch, caplog
):
    """数据库写入异常时回滚并返回 500 通用提示，不泄露 SQL 细节。"""
    def fail_commit(self):
        raise SQLAlchemyError("insert failed")

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", fail_commit)
        with caplog.at_level(logging.ERROR, logger="app.api.resume"):
            resp = await api_client.post(
                "/api/resume",
                files={"file": ("resume.txt", "内容".encode("utf-8"), "text/plain")},
            )

    assert resp.status_code == 500
    assert resp.json()["detail"] == "保存失败，请稍后重试"
    assert any("简历入库失败" in record.getMessage() for record in caplog.records)
    with db_session_factory() as session:
        assert session.query(Resume).count() == 0
