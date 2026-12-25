"""POST /api/project 接口测试（计划第 6 节）。

按当前实现断言响应与错误码：成功 200、缺文件 422、非 ZIP/模型失败/数据库失败均 500，
路径穿越条目被静默跳过。
"""
from sqlalchemy.orm import Session

from app.api import project as project_api
from app.models.interview import Project
from app.services.llm import LLMError


def _zip_bytes(make_zip, files=None, name="demo.zip"):
    files = files or {"README.md": "# Demo", "main.py": "print('hi')"}
    return make_zip(files, name=name).read_bytes()


async def test_upload_project_success_and_cache_hit(
    api_client, make_zip, db_session_factory, monkeypatch
):
    """首次上传 200 {project_id, summary, cached}；相同 ZIP 再传 cached=True 且不再调模型。"""
    data = _zip_bytes(make_zip)
    calls = []

    async def fake_build_summary(client, scan_result):
        calls.append(scan_result)
        return "项目摘要", "【目录树】\n证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    first = await api_client.post(
        "/api/project", files={"file": ("demo.zip", data, "application/zip")}
    )
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"project_id", "summary", "cached"}
    assert body["cached"] is False
    assert body["summary"] == "项目摘要"
    assert len(body["project_id"]) == 36
    assert len(calls) == 1

    second = await api_client.post(
        "/api/project", files={"file": ("demo.zip", data, "application/zip")}
    )
    assert second.status_code == 200
    assert second.json() == {
        "project_id": body["project_id"],
        "summary": "项目摘要",
        "cached": True,
    }
    assert len(calls) == 1

    with db_session_factory() as session:
        rows = session.query(Project).all()
        assert len(rows) == 1
        assert rows[0].id == body["project_id"]
        assert rows[0].name == "demo.zip"
        assert rows[0].evidence_json == "【目录树】\n证据"


async def test_upload_project_missing_file_returns_422(api_client):
    """缺少 file 表单字段返回 422。"""
    resp = await api_client.post("/api/project")

    assert resp.status_code == 422


async def test_upload_non_zip_returns_500(api_client, monkeypatch):
    """非 ZIP 触发 BadZipFile，当前未映射，返回 500。"""
    called = []

    async def fake_build_summary(client, scan_result):
        called.append(scan_result)
        return "摘要", "证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    resp = await api_client.post(
        "/api/project",
        files={"file": ("bad.zip", b"this is not a zip", "application/zip")},
    )

    assert resp.status_code == 500
    assert called == []


async def test_upload_project_llm_error_returns_500(
    api_client, make_zip, db_session_factory, monkeypatch
):
    """模型 LLMError 当前未映射，返回 500，且不留下项目记录。"""
    data = _zip_bytes(make_zip)

    async def fail_build_summary(client, scan_result):
        raise LLMError("模型调用失败")

    monkeypatch.setattr(project_api, "build_summary", fail_build_summary)

    resp = await api_client.post(
        "/api/project", files={"file": ("demo.zip", data, "application/zip")}
    )

    assert resp.status_code == 500
    with db_session_factory() as session:
        assert session.query(Project).count() == 0


async def test_upload_project_database_failure_returns_500(
    api_client, make_zip, db_session_factory, monkeypatch
):
    """数据库提交失败返回 500，且不留下已提交项目记录。"""
    data = _zip_bytes(make_zip)

    async def fake_build_summary(client, scan_result):
        return "摘要", "证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    def fail_commit(self):
        raise RuntimeError("db commit failed")

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", fail_commit)
        resp = await api_client.post(
            "/api/project", files={"file": ("demo.zip", data, "application/zip")}
        )

    assert resp.status_code == 500
    with db_session_factory() as session:
        assert session.query(Project).count() == 0


async def test_upload_project_path_traversal_entries_are_skipped(
    api_client, make_zip, monkeypatch
):
    """路径穿越条目被静默跳过，其余合法文件照常扫描并返回 200。"""
    data = _zip_bytes(
        make_zip,
        files={"../evil.txt": "evil", "ok.txt": "ok"},
        name="traversal.zip",
    )
    picked_names = []

    async def fake_build_summary(client, scan_result):
        picked_names.extend(p.name for p in scan_result.picked)
        return "摘要", "证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    resp = await api_client.post(
        "/api/project",
        files={"file": ("traversal.zip", data, "application/zip")},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is False
    assert picked_names == ["ok.txt"]
