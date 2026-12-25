"""面试会话服务测试（计划第 5.2 节）。

覆盖三种开场方式、画像生成、首题/回答/评分/追问落库、状态机各分支、
LLM 失败与数据库写入失败回滚、state_json 恢复与 detail 历史。
重复提交幂等当前未实现（已知缺口），不作为通过用例。
"""
import json
import uuid

import pytest
from sqlalchemy.orm import Session

from Schema.agent import DimensionScores, FollowUp, ScoreResult
from app.graph.state import MAX_DEPTH, MAX_QUESTIONS
from app.models.interview import Answer, ExperienceItem, Interview, Project, Question
from app.services import interview as svc
from app.services.llm import LLMError

PROFILE_EVIDENCE = """【目录树】
demo/
      app/ main.py
【文件类型】{'.py': 3}
【依赖】{'requirements.txt': ['fastapi==0.1']}
"""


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


async def _start(db_session, *, position="后端", project_id=None, profile_summary="画像"):
    return await svc.start(
        db_session,
        object(),
        position=position,
        project_id=project_id,
        profile_summary=profile_summary,
    )


async def test_start_with_project_builds_profile_and_persists_first_question(
    db_session, graph_llm
):
    """给定 project_id 时读取项目生成画像写入 profile_json，并落库第一题。"""
    proj = Project(
        id=str(uuid.uuid4()),
        name="demo",
        fingerprint="fp-1",
        summary="项目摘要",
        evidence_json=PROFILE_EVIDENCE,
    )
    db_session.add(proj)
    db_session.commit()

    state = await _start(db_session, project_id=proj.id, profile_summary=None)

    assert state["session_id"]
    assert state["current_question"]["seq"] == 1
    assert state["current_question"]["depth"] == 0
    assert state["current_question"]["text"] == "题目1"
    assert state["current_question"]["dimension"] == "正确性"
    assert state["asked_count"] == 1
    assert state["ended"] is False
    assert "【技术栈】Web 框架（FastAPI）" in state["profile_summary"]
    assert "【项目摘要】项目摘要" in state["profile_summary"]

    session = db_session.get(Interview, state["session_id"])
    assert session is not None
    assert session.position == "后端"
    assert session.status == "active"
    assert session.project_id == proj.id

    profile = json.loads(session.profile_json)
    assert profile["summary"] == "项目摘要"
    assert profile["tech_stack"] == ["Web 框架（FastAPI）"]
    assert profile["languages"] == {".py": 3}
    assert profile["scale"] == "小项目（3 个文件）"
    assert profile["structure"] == ["app/"]

    questions = db_session.query(Question).filter_by(session_id=state["session_id"]).all()
    assert len(questions) == 1
    q = questions[0]
    assert q.seq == 1
    assert q.depth == 0
    assert q.text == "题目1"
    assert q.dimension == "正确性"
    assert q.source == "project"
    assert q.parent_id is None
    assert q.template_id is None
    assert q.id != "Q1"  # 业务 id 不落库
    assert json.loads(session.state_json)["current_question"]["text"] == "题目1"


async def test_start_with_manual_profile_summary(db_session, graph_llm):
    """只给手写 profile_summary 时不读项目，画像快照保持为空。"""
    state = await _start(db_session, profile_summary="手写画像")

    assert state["profile_summary"] == "手写画像"
    session = db_session.get(Interview, state["session_id"])
    assert session.profile_json is None
    assert session.project_id is None
    assert db_session.query(Question).count() == 1


async def test_start_with_no_profile_uses_empty_summary(db_session, graph_llm):
    """既不给项目也不给画像时画像为空字符串，流程仍可开场。"""
    state = await _start(db_session, profile_summary=None)

    assert state["profile_summary"] == ""
    session = db_session.get(Interview, state["session_id"])
    assert session.profile_json is None
    assert session.status == "active"
    assert db_session.query(Question).count() == 1


async def test_start_with_missing_project_raises_lookup_error(db_session, graph_llm):
    """project_id 不存在抛 LookupError，不创建会话或题目。"""
    with pytest.raises(LookupError, match="project 不存在"):
        await _start(db_session, project_id="missing-project", profile_summary=None)

    assert db_session.query(Interview).count() == 0
    assert db_session.query(Question).count() == 0


async def test_start_llm_failure_rolls_back_session(db_session, graph_llm):
    """开场模型失败抛 LLMError，已 flush 的会话记录被回滚。"""
    graph_llm.error = LLMError("开场模型失败")

    with pytest.raises(LLMError, match="开场模型失败"):
        await _start(db_session)

    assert db_session.query(Interview).count() == 0
    assert db_session.query(Question).count() == 0


async def test_start_injects_experience_records(db_session, graph_llm):
    """开场从 MySQL 读取面经记录并注入 state（脏 tags_json 容错）。"""
    db_session.add_all(
        [
            ExperienceItem(
                id="exp-1",
                raw_text="讲讲 Redis 持久化",
                dimension="深度",
                followup_template="追问模板",
                tags_json=json.dumps(
                    {"intent": "考察缓存", "tags": ["redis"], "source": "redis.md"},
                    ensure_ascii=False,
                ),
            ),
            ExperienceItem(
                id="exp-2",
                raw_text="脏标签记录",
                dimension="正确性",
                followup_template=None,
                tags_json="{bad json",
            ),
        ]
    )
    db_session.commit()

    state = await _start(db_session)

    records = {r["question"]: r for r in state["experience_records"]}
    assert set(records) == {"讲讲 Redis 持久化", "脏标签记录"}
    good = records["讲讲 Redis 持久化"]
    assert good["dimension"] == "深度"
    assert good["intent"] == "考察缓存"
    assert good["followup"] == "追问模板"
    assert good["tags"] == ["redis"]
    assert "source" not in good
    dirty = records["脏标签记录"]
    assert dirty["intent"] == ""
    assert dirty["followup"] == ""
    assert dirty["tags"] == []


async def test_answer_persists_score_and_followup_on_answered_question(
    db_session, graph_llm
):
    """回答落库：答案挂到被回答的题，追问按 (seq, depth) 落库并继承父题维度。"""
    state = await _start(db_session)
    sid = state["session_id"]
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

    new_state = await svc.answer(db_session, object(), sid, "我的回答")

    assert new_state["current_question"] == {
        "id": "Q1",
        "dimension": "正确性",
        "text": "请展开",
        "source": "project",
        "parent_id": "Q1",
        "depth": 1,
        "seq": 1,
        "template_id": "tpl-1",
    }
    assert new_state["current_depth"] == 1
    assert new_state["asked_count"] == 2
    assert new_state["ended"] is False
    assert new_state["current_score"]["comment"] == "有深度"
    assert graph_llm.followup_calls == 1

    questions = (
        db_session.query(Question)
        .filter_by(session_id=sid)
        .order_by(Question.seq, Question.depth)
        .all()
    )
    assert len(questions) == 2
    first, followup = questions
    assert (first.seq, first.depth) == (1, 0)
    assert first.text == "题目1"
    assert (followup.seq, followup.depth) == (1, 1)
    assert followup.text == "请展开"
    assert followup.dimension == first.dimension == "正确性"
    assert followup.source == "project"
    assert followup.parent_id == first.id
    assert followup.template_id == "tpl-1"
    assert followup.id != "Q1"

    answers = db_session.query(Answer).all()
    assert len(answers) == 1
    answer = answers[0]
    assert answer.question_id == first.id  # 关联被回答的题，不是追问
    assert answer.text == "我的回答"
    assert answer.score_correctness == 5
    assert answer.score_depth == 4
    assert answer.score_structure == 3
    assert answer.score_expression == 2
    assert answer.comment == "有深度"
    assert json.loads(answer.evidence_json) == ["片段A"]

    session = db_session.get(Interview, sid)
    assert session.status == "active"
    assert json.loads(session.state_json)["current_question"]["text"] == "请展开"


async def test_answer_off_topic_redirects_once_then_moves_to_next_question(
    db_session, graph_llm
):
    """跑题先 redirect 一次（走追问模型），第二次跑题换下一道首问。"""
    state = await _start(db_session)
    sid = state["session_id"]
    off_topic = _score(
        {"正确性": 2, "深度": 2, "条理": 2, "表达": 2},
        on_topic=False,
        comment="跑题了",
    )
    graph_llm.queue_scores(off_topic, off_topic)

    state1 = await svc.answer(db_session, object(), sid, "答非所问")
    assert state1["next_action"] == "redirect"
    assert state1["redirect_used"] is True
    assert state1["current_question"]["depth"] == 1
    assert state1["current_question"]["text"] == "追问1"
    assert state1["asked_count"] == 2
    assert graph_llm.followup_calls == 1

    state2 = await svc.answer(db_session, object(), sid, "仍然跑题")
    assert state2["next_action"] == "next"
    assert state2["redirect_used"] is True
    assert state2["current_question"]["text"] == "题目2"
    assert state2["current_question"]["depth"] == 0
    assert state2["current_question"]["seq"] == 2
    assert state2["current_depth"] == 0
    assert state2["asked_count"] == 3
    assert graph_llm.followup_calls == 1

    questions = (
        db_session.query(Question)
        .filter_by(session_id=sid)
        .order_by(Question.seq, Question.depth)
        .all()
    )
    assert [(q.seq, q.depth, q.text) for q in questions] == [
        (1, 0, "题目1"),
        (1, 1, "追问1"),
        (2, 0, "题目2"),
    ]
    assert questions[-1].parent_id is None
    assert db_session.query(Answer).count() == 2


async def test_answer_low_score_downgrades_once_then_moves_to_next_question(
    db_session, graph_llm
):
    """低分先 downgrade 一次（换角度追问），仍低分则换下一道首问。"""
    state = await _start(db_session)
    sid = state["session_id"]
    low = _score(
        {"正确性": 2, "深度": 2, "条理": 2, "表达": 2},
        comment="回答较浅",
    )
    graph_llm.queue_scores(low, low)

    state1 = await svc.answer(db_session, object(), sid, "回答一")
    assert state1["next_action"] == "downgrade"
    assert state1["downgrade_used"] is True
    assert state1["current_question"]["depth"] == 1
    assert state1["current_question"]["text"] == "追问1"
    assert state1["low_score_streak"] == 1
    assert state1["asked_count"] == 2
    assert graph_llm.followup_calls == 1

    state2 = await svc.answer(db_session, object(), sid, "回答二")
    assert state2["next_action"] == "next"
    assert state2["downgrade_used"] is True
    assert state2["low_score_streak"] == 2
    assert state2["current_question"]["text"] == "题目2"
    assert state2["current_question"]["depth"] == 0
    assert state2["current_question"]["seq"] == 2
    assert state2["asked_count"] == 3
    assert graph_llm.followup_calls == 1
    assert db_session.query(Answer).count() == 2


async def test_answer_at_max_depth_moves_to_next_question(db_session, graph_llm):
    """正常分连续追问到最大深度后换下一题，追问链 parent_id 正确串联。"""
    state = await _start(db_session)
    sid = state["session_id"]

    for i in range(4):
        current = await svc.answer(db_session, object(), sid, f"回答{i}")

    assert current["current_question"]["text"] == "题目2"
    assert current["current_question"]["depth"] == 0
    assert current["current_question"]["seq"] == 2
    assert current["current_depth"] == 0
    assert current["asked_count"] == 5
    assert current["cursor"] == 2
    assert current["ended"] is False
    assert graph_llm.followup_calls == 3
    assert current["questions"]  # state 仍保留题池

    questions = (
        db_session.query(Question)
        .filter_by(session_id=sid)
        .order_by(Question.seq, Question.depth)
        .all()
    )
    assert [(q.seq, q.depth) for q in questions] == [
        (1, 0),
        (1, 1),
        (1, 2),
        (1, 3),
        (2, 0),
    ]
    chain = questions[:4]
    assert [q.text for q in chain] == ["题目1", "追问1", "追问2", "追问3"]
    assert chain[0].parent_id is None
    assert chain[1].parent_id == chain[0].id
    assert chain[2].parent_id == chain[1].id
    assert chain[3].parent_id == chain[2].id
    assert questions[-1].parent_id is None
    assert db_session.query(Answer).count() == 4


async def test_max_questions_completes_session_and_blocks_further_answers(
    db_session, graph_llm
):
    """达到 MAX_QUESTIONS 后结束：status=completed，再提交回答抛 ValueError。"""
    state = await _start(db_session)
    sid = state["session_id"]

    for i in range(MAX_QUESTIONS):
        current = await svc.answer(db_session, object(), sid, f"回答{i}")

    assert current["ended"] is True
    assert current["current_question"] is None
    assert current["asked_count"] == MAX_QUESTIONS
    assert db_session.query(Question).filter_by(session_id=sid).count() == MAX_QUESTIONS
    assert db_session.query(Answer).count() == MAX_QUESTIONS
    session = db_session.get(Interview, sid)
    assert session.status == "completed"

    with pytest.raises(ValueError, match="会话已结束"):
        await svc.answer(db_session, object(), sid, "再答一次")
    assert db_session.query(Answer).count() == MAX_QUESTIONS


async def test_question_pool_exhausted_finishes_session(db_session, graph_llm):
    """题池耗尽（cursor 到末尾且已到最大深度）时自然结束，status=completed。"""
    sid = str(uuid.uuid4())
    questions = [
        {
            "id": f"Q{i}",
            "dimension": "正确性",
            "text": f"题{i}",
            "source": "project",
            "seq": i,
        }
        for i in range(1, MAX_QUESTIONS)
    ]
    state_json = json.dumps(
        {
            "session_id": sid,
            "position": "后端",
            "profile_summary": "画像",
            "max_depth": MAX_DEPTH,
            "experience_records": [],
            "questions": questions,
            "cursor": len(questions),
            "asked_count": len(questions),
            "current_question": {
                "id": "Q5",
                "dimension": "正确性",
                "text": "题5",
                "source": "project",
                "depth": MAX_DEPTH,
                "seq": 5,
                "parent_id": None,
                "template_id": None,
            },
            "current_depth": MAX_DEPTH,
            "low_score_streak": 0,
            "downgrade_used": False,
            "redirect_used": False,
            "ended": False,
        },
        ensure_ascii=False,
    )
    db_session.add(
        Interview(
            id=sid,
            position="后端",
            status="active",
            state_json=state_json,
        )
    )
    db_session.add(
        Question(
            id=str(uuid.uuid4()),
            session_id=sid,
            seq=5,
            depth=MAX_DEPTH,
            dimension="正确性",
            text="题5",
            source="project",
        )
    )
    db_session.commit()

    new_state = await svc.answer(db_session, object(), sid, "最后一答")

    assert new_state["ended"] is True
    assert new_state["current_question"] is None
    assert new_state["next_action"] == "finish"
    assert db_session.query(Answer).count() == 1
    assert db_session.query(Question).count() == 1  # 没有新题落库
    assert db_session.get(Interview, sid).status == "completed"


async def test_answer_without_current_question_raises_value_error(db_session, graph_llm):
    """active 会话没有当前题时抛 ValueError，不写答案。"""
    sid = str(uuid.uuid4())
    db_session.add(Interview(id=sid, position="后端", status="active", state_json="{}"))
    db_session.commit()

    with pytest.raises(ValueError, match="没有待回答的题"):
        await svc.answer(db_session, object(), sid, "回答")

    assert db_session.query(Answer).count() == 0


async def test_answer_missing_session_raises_lookup_error(db_session, graph_llm):
    """会话不存在抛 LookupError。"""
    with pytest.raises(LookupError, match="会话不存在"):
        await svc.answer(db_session, object(), "missing-session", "回答")


async def test_answer_llm_failure_leaves_db_unchanged(db_session, graph_llm):
    """评分模型失败发生在持久化前：答案、评分、当前题和 state_json 都不落库。"""
    state = await _start(db_session)
    sid = state["session_id"]
    session = db_session.get(Interview, sid)
    state_before = session.state_json
    question_count = db_session.query(Question).filter_by(session_id=sid).count()

    graph_llm.error = LLMError("评分模型失败")
    graph_llm.fail_on = ScoreResult

    with pytest.raises(LLMError, match="评分模型失败"):
        await svc.answer(db_session, object(), sid, "回答")

    assert db_session.query(Answer).count() == 0
    assert db_session.query(Question).filter_by(session_id=sid).count() == question_count
    session = db_session.get(Interview, sid)
    assert session.status == "active"
    assert session.state_json == state_before
    assert graph_llm.followup_calls == 0


async def test_answer_commit_failure_rolls_back_writes(db_session, graph_llm, monkeypatch):
    """数据库写入失败时事务回滚：本次答案和新题不落库，state_json 保持不变。"""
    state = await _start(db_session)
    sid = state["session_id"]
    before = db_session.get(Interview, sid).state_json
    question_count = db_session.query(Question).filter_by(session_id=sid).count()

    def fail_commit(self):
        raise RuntimeError("db write failed")

    with pytest.raises(RuntimeError, match="db write failed"):
        with monkeypatch.context() as patch:
            patch.setattr(Session, "commit", fail_commit)
            await svc.answer(db_session, object(), sid, "回答")

    assert db_session.query(Answer).count() == 0
    assert db_session.query(Question).filter_by(session_id=sid).count() == question_count
    session = db_session.get(Interview, sid)
    assert session.status == "active"
    assert session.state_json == before


async def test_detail_restores_current_question_history_and_progress(
    db_session, graph_llm
):
    """detail 用 outerjoin 返回历史：已答题带答案和分数，当前未答题为 None。"""
    state = await _start(db_session)
    sid = state["session_id"]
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
    after = await svc.answer(db_session, object(), sid, "我的回答")

    detail = svc.detail(db_session, sid)

    assert detail["session"]["id"] == sid
    assert detail["session"]["position"] == "后端"
    assert detail["session"]["status"] == "active"
    assert detail["session"]["project_id"] is None
    assert "updated_at" in detail["session"]
    assert detail["current_question"] == after["current_question"]
    assert detail["progress"] == {"asked": 2, "max": MAX_QUESTIONS}
    assert detail["history"] == [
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


async def test_detail_missing_session_raises_lookup_error(db_session):
    """detail 对不存在的会话抛 LookupError。"""
    with pytest.raises(LookupError, match="会话不存在"):
        svc.detail(db_session, "missing-session")


def test_load_state_fallback_without_snapshot(db_session):
    """没有 state_json 时 load_state 返回最小骨架，避免 500。"""
    sid = str(uuid.uuid4())
    session = Interview(id=sid, position="前端", status="active", state_json=None)
    db_session.add(session)
    db_session.commit()

    state = svc.load_state(db_session, session)

    assert state == {"session_id": sid, "position": "前端", "max_depth": MAX_DEPTH}
