"""项目上传管线与摘要生成的服务层测试（计划第 5.1 节）。

覆盖首次上传、同指纹缓存命中、不同项目指纹/ID、模型失败与提交失败不落库，
以及 build_summary 的逐文件摘要和确定性证据拼装。
并发上传相同指纹当前不保证去重（已知缺口），不写成通过条件；
性能日志字段目前尚未实现，也不作为断言。
"""
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.api import project as project_api
from app.models.interview import Project
from app.services import project_summary
from app.services.llm import LLMError
from app.services.project_scan import scan
from app.services.project_summary import build_summary


class _FakeUpload:
    """只实现路由用到的 filename 与 async read。"""

    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self.data = data

    async def read(self):
        return self.data


@pytest.fixture
def upload_request(monkeypatch, db_session_factory):
    """构造最小 Request（带 app.state.http_client），并把路由的 SessionLocal 换到测试库。"""
    monkeypatch.setattr(project_api, "SessionLocal", db_session_factory)
    state = SimpleNamespace(http_client=object())
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def test_first_upload_scans_summarizes_and_persists(
    upload_request, make_zip, db_session_factory, monkeypatch
):
    """首次上传执行扫描和摘要生成，并把摘要、证据、指纹落库。"""
    zip_path = make_zip(
        {
            "README.md": "# Demo\n一个演示项目",
            "main.py": "def main():\n    return 1\n",
            "requirements.txt": "fastapi==0.1\n",
        },
        name="demo.zip",
    )
    data = zip_path.read_bytes()
    calls = []

    async def fake_build_summary(client, scan_result):
        calls.append((client, scan_result))
        return "项目摘要", "【目录树】\n证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    result = await project_api.upload_project(
        upload_request, _FakeUpload("demo.zip", data)
    )

    assert set(result) == {"project_id", "summary", "cached"}
    assert result["cached"] is False
    assert result["summary"] == "项目摘要"
    assert len(result["project_id"]) == 36

    assert len(calls) == 1
    passed_client, scan_result = calls[0]
    assert passed_client is upload_request.app.state.http_client
    assert {p.name for p in scan_result.picked} == {
        "README.md",
        "main.py",
        "requirements.txt",
    }
    assert scan_result.fingerprint

    with db_session_factory() as session:
        rows = session.query(Project).all()
        assert len(rows) == 1
        proj = rows[0]
        assert proj.id == result["project_id"]
        assert proj.name == "demo.zip"
        assert proj.summary == "项目摘要"
        assert proj.evidence_json == "【目录树】\n证据"
        assert proj.fingerprint == scan_result.fingerprint


async def test_second_upload_same_zip_hits_cache_without_llm(
    upload_request, make_zip, db_session_factory, monkeypatch
):
    """相同 ZIP 二次上传返回 cached=True，build_summary 调用次数保持为 1。"""
    data = make_zip({"main.py": "print('hi')"}, name="same.zip").read_bytes()
    calls = []

    async def fake_build_summary(client, scan_result):
        calls.append(scan_result.fingerprint)
        return "摘要", "证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    first = await project_api.upload_project(
        upload_request, _FakeUpload("same.zip", data)
    )
    second = await project_api.upload_project(
        upload_request, _FakeUpload("same.zip", data)
    )

    assert first["cached"] is False
    assert second == {
        "project_id": first["project_id"],
        "summary": first["summary"],
        "cached": True,
    }
    assert len(calls) == 1

    with db_session_factory() as session:
        assert session.query(Project).count() == 1


async def test_different_projects_get_different_ids_and_fingerprints(
    upload_request, make_zip, db_session_factory, monkeypatch
):
    """不同文件路径/大小的两个项目生成不同 project_id 与指纹。"""
    data_a = make_zip({"a.py": "x"}, name="a.zip").read_bytes()
    data_b = make_zip({"b.py": "yy"}, name="b.zip").read_bytes()
    fingerprints = []

    async def fake_build_summary(client, scan_result):
        fingerprints.append(scan_result.fingerprint)
        return f"摘要-{scan_result.fingerprint[:8]}", "证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    result_a = await project_api.upload_project(
        upload_request, _FakeUpload("a.zip", data_a)
    )
    result_b = await project_api.upload_project(
        upload_request, _FakeUpload("b.zip", data_b)
    )

    assert result_a["cached"] is False
    assert result_b["cached"] is False
    assert result_a["project_id"] != result_b["project_id"]
    assert len(fingerprints) == 2
    assert fingerprints[0] != fingerprints[1]

    with db_session_factory() as session:
        assert session.query(Project).count() == 2


async def test_model_failure_propagates_and_leaves_no_project(
    upload_request, make_zip, db_session_factory, monkeypatch
):
    """摘要模型抛 LLMError 时异常向上抛出，项目记录不落库。"""
    data = make_zip({"main.py": "print('hi')"}).read_bytes()

    async def fail_build_summary(client, scan_result):
        raise LLMError("模型调用失败")

    monkeypatch.setattr(project_api, "build_summary", fail_build_summary)

    with pytest.raises(LLMError, match="模型调用失败"):
        await project_api.upload_project(upload_request, _FakeUpload("bad.zip", data))

    with db_session_factory() as session:
        assert session.query(Project).count() == 0


async def test_commit_failure_propagates_and_leaves_no_project(
    upload_request, make_zip, db_session_factory, monkeypatch
):
    """数据库提交失败时异常向上抛出；finally 关闭会话回滚，不留下已提交记录。"""
    data = make_zip({"main.py": "print('hi')"}).read_bytes()

    async def fake_build_summary(client, scan_result):
        return "摘要", "证据"

    monkeypatch.setattr(project_api, "build_summary", fake_build_summary)

    def fail_commit(self):
        raise RuntimeError("db commit failed")

    with pytest.raises(RuntimeError, match="db commit failed"):
        with monkeypatch.context() as patch:
            patch.setattr(Session, "commit", fail_commit)
            await project_api.upload_project(
                upload_request, _FakeUpload("fail.zip", data)
            )

    with db_session_factory() as session:
        assert session.query(Project).count() == 0


async def test_build_summary_summarizes_picked_files_and_returns_evidence(
    tmp_path, monkeypatch
):
    """build_summary 逐文件调用模型，并拼出目录树/文件类型/依赖证据与项目摘要。"""
    (tmp_path / "README.md").write_text("# Demo\n项目说明", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "import os\n\ndef main() -> int:\n    return 0\n", encoding="utf-8"
    )
    scan_result = scan(tmp_path)
    calls = []

    async def fake_chat(messages, *, client, **kwargs):
        calls.append(messages)
        system = messages[0]["content"]
        if system == project_summary.FILE_SYSTEM:
            return "  文件摘要  \n"
        return "  项目总摘要  \n"

    monkeypatch.setattr(project_summary, "chat", fake_chat)
    summary, evidence = await build_summary(object(), scan_result)

    assert summary == "项目总摘要"
    assert "【目录树】" in evidence
    assert "【文件类型】" in evidence
    assert "【依赖】" in evidence
    assert len(calls) == len(scan_result.picked) + 1
    final_user = calls[-1][1]["content"]
    assert "- README.md: 文件摘要" in final_user
    assert "- main.py: 文件摘要" in final_user
    py_call = next(
        messages
        for messages in calls[:-1]
        if "main.py" in messages[1]["content"]
    )
    assert "【骨架】" in py_call[1]["content"]
    assert "def main" in py_call[1]["content"]


async def test_build_summary_omits_empty_file_summaries(tmp_path, monkeypatch):
    """逐文件摘要为空的文件不出现在最终 prompt 的逐文件列表里。"""
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")
    (tmp_path / "main.py").write_text("print('hi')", encoding="utf-8")
    scan_result = scan(tmp_path)
    captured = []

    async def fake_chat(messages, *, client, **kwargs):
        captured.append(messages)
        if messages[0]["content"] == project_summary.FILE_SYSTEM:
            return "" if "README.md" in messages[1]["content"] else "入口文件"
        return "总摘要"

    monkeypatch.setattr(project_summary, "chat", fake_chat)
    summary, _evidence = await build_summary(object(), scan_result)

    assert summary == "总摘要"
    final_user = captured[-1][1]["content"]
    assert "README.md:" not in final_user
    assert "- main.py: 入口文件" in final_user
