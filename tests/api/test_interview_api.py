"""面试会话端点测试（计划第 6 节）。

覆盖 /start、/{id}/answer、/{id} 的成功响应结构与参数校验、404/409/502 错误映射。
模型调用通过 conftest 的 graph_llm 桩替换，不访问真实模型。
"""
import json
import uuid

import pytest

from Schema.agent import DimensionScores, FollowUp, ScoreResult
from app.graph.state import MAX_QUESTIONS
from app.models.interview import Answer, Interview, Project, Question
from app.services.llm import LLMError


def _score(scores=None, *, on_topic=True, comment="点评", evidence=None):
    if scores is None:
        scores = {"正确性": 4, "深度": 4, "条理": 4, "表达": 4}
    return ScoreResult(
        question_id="Q1",
        scores=DimensionScores(**scores),
        on_topic=on_topic,
        comment=comment,
        evidence=evidence if evidence is not None else [],
    )


async def test_start_with_profile_summary_returns_first_question(
    api_client, graph_llm, db_session_factory
):
    """开场成功返回 session_id、首题、ended、progress、profile。"""
    resp = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "profile_summary": "手写画像"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"session_id", "question", "ended", "progress", "profile"}
    assert set(body["question"]) == {"seq", "depth", "dimension", "text"}
    assert body["question"] == {
        "seq": 1,
        "depth": 0,
        "dimension": "正确性",
        "text": "题目1",
    }
    assert body["ended"] is False
    assert body["progress"] == {"asked": 1, "max": MAX_QUESTIONS}
    assert body["profile"] is None

    with db_session_factory() as session:
        row = session.get(Interview, body["session_id"])
        assert row is not None
        assert row.position == "后端"
        assert row.status == "active"
        assert row.project_id is None
        assert row.profile_json is None
        assert session.query(Question).filter_by(session_id=body["session_id"]).count() == 1


async def test_start_with_project_returns_profile(
    api_client, graph_llm, db_session, db_session_factory
):
    """给定 project_id 时返回生成的画像，并写入会话 profile_json。"""
    proj = Project(
        id=str(uuid.uuid4()),
        name="demo",
        fingerprint="fp-api",
        summary="项目摘要",
        evidence_json=(
            "【目录树】\ndemo/\n      app/ main.py\n"
            "【文件类型】{'.py': 2}\n"
            "【依赖】{'requirements.txt': ['fastapi==0.1']}"
        ),
    )
    db_session.add(proj)
    db_session.commit()

    resp = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "project_id": proj.id},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["profile"] is not None
    assert body["profile"]["summary"] == "项目摘要"
    assert body["profile"]["tech_stack"] == ["Web 框架（FastAPI）"]
    with db_session_factory() as session:
        row = session.get(Interview, body["session_id"])
        assert row.project_id == proj.id
        assert json.loads(row.profile_json)["summary"] == "项目摘要"


@pytest.mark.parametrize("payload", [{}, {"position": ""}])
async def test_start_invalid_position_returns_422(
    api_client, graph_llm, db_session_factory, payload
):
    """position 缺失或为空返回 422，不创建会话。"""
    resp = await api_client.post("/api/interview/start", json=payload)

    assert resp.status_code == 422
    with db_session_factory() as session:
        assert session.query(Interview).count() == 0


async def test_start_missing_project_returns_404(
    api_client, graph_llm, db_session_factory
):
    """project_id 不存在返回 404。"""
    resp = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "project_id": "missing-project"},
    )

    assert resp.status_code == 404
    assert "project 不存在" in resp.json()["detail"]
    with db_session_factory() as session:
        assert session.query(Interview).count() == 0


async def test_start_llm_error_returns_502_and_rolls_back(
    api_client, graph_llm, db_session_factory
):
    """开场模型失败返回 502，且不留会话/题目记录。"""
    graph_llm.error = LLMError("模型挂了")

    resp = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "profile_summary": "画像"},
    )

    assert resp.status_code == 502
    assert resp.json()["detail"] == "模型调用失败：模型挂了"
    with db_session_factory() as session:
        assert session.query(Interview).count() == 0
        assert session.query(Question).count() == 0


async def test_answer_success_returns_score_and_next_question(
    api_client, graph_llm, db_session_factory
):
    """成功提交回答返回 {score, question, ended, progress}，答案与追问落库。"""
    started = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "profile_summary": "画像"},
    )
    sid = started.json()["session_id"]
    score = _score(
        {"正确性": 5, "深度": 4, "条理": 3, "表达": 2},
        comment="有深度",
        evidence=["片段A"],
    )
    graph_llm.queue_scores(score)
    graph_llm.queue_followups(
        FollowUp(question_id="Q1", depth=1, template_id="tpl-1", text="请展开")
    )

    resp = await api_client.post(
        f"/api/interview/{sid}/answer", json={"answer": "我的回答"}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"score", "question", "ended", "progress"}
    assert body["score"] == score.model_dump()
    assert body["question"] == {
        "seq": 1,
        "depth": 1,
        "dimension": "正确性",
        "text": "请展开",
    }
    assert body["ended"] is False
    assert body["progress"] == {"asked": 2, "max": MAX_QUESTIONS}

    with db_session_factory() as session:
        assert session.query(Answer).count() == 1
        questions = (
            session.query(Question)
            .filter_by(session_id=sid)
            .order_by(Question.seq, Question.depth)
            .all()
        )
        assert [(q.seq, q.depth, q.text) for q in questions] == [
            (1, 0, "题目1"),
            (1, 1, "请展开"),
        ]
        assert questions[1].parent_id == questions[0].id
        assert questions[1].template_id == "tpl-1"


async def test_answer_empty_answer_returns_422(
    api_client, graph_llm, db_session_factory
):
    """answer 缺失或为空返回 422，不写答案。"""
    started = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "profile_summary": "画像"},
    )
    sid = started.json()["session_id"]

    resp_empty = await api_client.post(
        f"/api/interview/{sid}/answer", json={"answer": ""}
    )
    resp_missing = await api_client.post(f"/api/interview/{sid}/answer", json={})

    assert resp_empty.status_code == 422
    assert resp_missing.status_code == 422
    with db_session_factory() as session:
        assert session.query(Answer).count() == 0


async def test_answer_missing_session_returns_404(api_client):
    """会话不存在返回 404。"""
    resp = await api_client.post(
        "/api/interview/missing-session/answer", json={"answer": "回答"}
    )

    assert resp.status_code == 404
    assert resp.json()["detail"] == "会话不存在"


async def test_answer_ended_or_without_current_question_returns_409(
    api_client, db_session, db_session_factory
):
    """已结束会话返回 409；没有当前题的 active 会话返回 409。"""
    completed_id = str(uuid.uuid4())
    empty_id = str(uuid.uuid4())
    db_session.add_all(
        [
            Interview(
                id=completed_id,
                position="后端",
                status="completed",
                state_json="{}",
            ),
            Interview(
                id=empty_id,
                position="后端",
                status="active",
                state_json="{}",
            ),
        ]
    )
    db_session.commit()

    ended = await api_client.post(
        f"/api/interview/{completed_id}/answer", json={"answer": "回答"}
    )
    no_question = await api_client.post(
        f"/api/interview/{empty_id}/answer", json={"answer": "回答"}
    )

    assert ended.status_code == 409
    assert ended.json()["detail"] == "会话已结束"
    assert no_question.status_code == 409
    assert no_question.json()["detail"] == "没有待回答的题"
    with db_session_factory() as session:
        assert session.query(Answer).count() == 0


async def test_answer_llm_error_returns_502_without_persisting(
    api_client, graph_llm, db_session_factory
):
    """评分模型失败返回 502，会话状态、答案、题目和 state_json 均不变。"""
    started = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "profile_summary": "画像"},
    )
    sid = started.json()["session_id"]
    with db_session_factory() as session:
        state_before = session.get(Interview, sid).state_json
        question_count = session.query(Question).filter_by(session_id=sid).count()

    graph_llm.error = LLMError("评分挂了")
    graph_llm.fail_on = ScoreResult

    resp = await api_client.post(
        f"/api/interview/{sid}/answer", json={"answer": "我的回答"}
    )

    assert resp.status_code == 502
    assert resp.json()["detail"] == "模型调用失败：评分挂了"
    with db_session_factory() as session:
        assert session.query(Answer).count() == 0
        assert session.query(Question).filter_by(session_id=sid).count() == question_count
        row = session.get(Interview, sid)
        assert row.status == "active"
        assert row.state_json == state_before


async def test_detail_returns_session_history_current_question_and_progress(
    api_client, graph_llm
):
    """断线恢复：开场后只有未回答的当前题；答一题后历史含两条，当前题未回答为 None。"""
    started = await api_client.post(
        "/api/interview/start",
        json={"position": "后端", "profile_summary": "画像"},
    )
    sid = started.json()["session_id"]

    first = await api_client.get(f"/api/interview/{sid}")
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"session", "history", "current_question", "progress"}
    assert set(body["session"]) == {
        "id",
        "position",
        "status",
        "project_id",
        "updated_at",
    }
    assert body["session"]["id"] == sid
    assert body["session"]["position"] == "后端"
    assert body["session"]["status"] == "active"
    assert body["session"]["project_id"] is None
    assert body["current_question"]["seq"] == 1
    assert body["current_question"]["text"] == "题目1"
    assert body["history"] == [
        {
            "seq": 1,
            "depth": 0,
            "question": "题目1",
            "answer": None,
            "score": None,
        }
    ]
    assert body["progress"] == {"asked": 1, "max": MAX_QUESTIONS}

    graph_llm.queue_scores(
        _score(
            {"正确性": 5, "深度": 4, "条理": 3, "表达": 2},
            comment="有深度",
            evidence=["片段A"],
        )
    )
    graph_llm.queue_followups(
        FollowUp(question_id="Q1", depth=1, template_id="tpl-1", text="请展开")
    )
    answered = await api_client.post(
        f"/api/interview/{sid}/answer", json={"answer": "我的回答"}
    )
    assert answered.status_code == 200

    second = await api_client.get(f"/api/interview/{sid}")
    assert second.status_code == 200
    body = second.json()
    assert body["current_question"]["text"] == "请展开"
    assert body["current_question"]["depth"] == 1
    assert body["progress"] == {"asked": 2, "max": MAX_QUESTIONS}
    assert body["history"] == [
        {
            "seq": 1,
            "depth": 0,
            "question": "题目1",
            "answer": "我的回答",
            "score": {
                "正确性": 5,
                "深度": 4,
                "条理": 3,
                "表达": 2,
                "comment": "有深度",
            },
        },
        {
            "seq": 1,
            "depth": 1,
            "question": "请展开",
            "answer": None,
            "score": None,
        },
    ]


async def test_detail_missing_session_returns_404(api_client):
    """查询不存在的会话返回 404。"""
    resp = await api_client.get("/api/interview/missing-session")

    assert resp.status_code == 404
    assert resp.json()["detail"] == "会话不存在"
