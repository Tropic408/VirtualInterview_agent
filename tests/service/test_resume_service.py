"""简历上传服务测试（计划第 5.3 节）。

直接调用路由处理器验证：解析后落库、preview 只取前 200 字、
错误输入映射为 400/413、数据库异常显式回滚并返回 500。
"""
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.api import resume as resume_api
from app.models.interview import Resume


class _FakeUpload:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self.data = data

    async def read(self, size: int = -1):
        if size is not None and size >= 0:
            return self.data[:size]
        return self.data


async def test_upload_resume_persists_text_and_truncates_preview(db_session):
    """支持格式解析成功后落库全文与字数，响应 preview 只截前 200 字且不含全文。"""
    text = "简历内容" * 80  # 320 字
    file = _FakeUpload("resume.txt", text.encode("utf-8"))

    body = await resume_api.upload_resume(file=file, db=db_session)

    assert set(body) == {"resume_id", "filename", "char_count", "preview"}
    assert body["filename"] == "resume.txt"
    assert body["char_count"] == len(text)
    assert body["preview"] == text[:200]
    assert len(body["preview"]) == 200
    assert body["preview"] != text

    row = db_session.get(Resume, body["resume_id"])
    assert row is not None
    assert row.filename == "resume.txt"
    assert row.text == text
    assert row.char_count == len(text)


async def test_upload_resume_truncates_long_filename(db_session):
    """文件名超过 255 字符时截断入库。"""
    filename = "a" * 300 + ".txt"
    file = _FakeUpload(filename, "内容".encode("utf-8"))

    body = await resume_api.upload_resume(file=file, db=db_session)

    assert len(body["filename"]) == 255
    assert db_session.get(Resume, body["resume_id"]).filename == filename[:255]


async def test_upload_resume_rejects_invalid_inputs(db_session, monkeypatch):
    """空文件/空解析结果/不支持的格式返回 400，超过上限返回 413。"""
    with pytest.raises(HTTPException) as exc:
        await resume_api.upload_resume(file=_FakeUpload("empty.txt", b""), db=db_session)
    assert exc.value.status_code == 400
    assert exc.value.detail == "空文件"

    with pytest.raises(HTTPException) as exc:
        await resume_api.upload_resume(
            file=_FakeUpload("blank.txt", b"   \n\t"), db=db_session
        )
    assert exc.value.status_code == 400
    assert "解析结果为空" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        await resume_api.upload_resume(file=_FakeUpload("a.exe", b"x"), db=db_session)
    assert exc.value.status_code == 400
    assert "暂不支持" in exc.value.detail

    # 上限常量可被替换，避免在服务层重复构造 10 MB 负载
    monkeypatch.setattr(resume_api, "MAX_RESUME_BYTES", 8)
    with pytest.raises(HTTPException) as exc:
        await resume_api.upload_resume(
            file=_FakeUpload("big.txt", b"0123456789"), db=db_session
        )
    assert exc.value.status_code == 413

    assert db_session.query(Resume).count() == 0


async def test_upload_resume_database_failure_rolls_back_and_returns_500():
    """数据库写入异常时显式回滚并返回 500，不泄露 SQL 细节。"""
    class FailingSession:
        def __init__(self):
            self.added = []
            self.rolled_back = False

        def add(self, row):
            self.added.append(row)

        def commit(self):
            raise SQLAlchemyError("insert failed")

        def rollback(self):
            self.rolled_back = True

    db = FailingSession()
    file = _FakeUpload("resume.txt", "内容".encode("utf-8"))

    with pytest.raises(HTTPException) as exc:
        await resume_api.upload_resume(file=file, db=db)

    assert exc.value.status_code == 500
    assert exc.value.detail == "保存失败，请稍后重试"
    assert db.rolled_back is True
    assert len(db.added) == 1
