"""graph.nodes 单元测试。

覆盖 plan/ask/score 节点、decide 决策函数的优先级与状态转换，以及 llm.chat_json 的重试与错误处理。
"""
import pytest

from Schema.agent import DimensionScores, FollowUp, QuestionBatch, QuestionItem, ScoreResult
from app.graph import nodes
from app.graph.nodes import decide, make_ask_node, make_plan_node, make_score_node
from app.graph.state import MAX_DEPTH, MAX_QUESTIONS
from app.services import llm


def _questions(n=8):
    """构造 n 道合法题目（四维轮换），用于 mock 模型返回值。"""
    dims = ["正确性", "深度", "条理", "表达"]
    return [
        QuestionItem(
            id=f"Q{i}",
            dimension=dims[i % 4],
            text=f"题目{i}",
            source="project",
        )
        for i in range(1, n + 1)
    ]


def _score(scores=None, on_topic=True):
    """构造评分结果字典，默认四维 4 分且未跑题。"""
    if scores is None:
        scores = {"正确性": 4, "深度": 4, "条理": 4, "表达": 4}
    return {"scores": scores, "on_topic": on_topic}


def _base_state(**overrides):
    """构造 decide 所需的默认状态，可通过 overrides 覆盖字段。"""
    state = {
        "asked_count": 1,
        "current_depth": 0,
        "cursor": 0,
        "questions": [{"id": "Q1"}, {"id": "Q2"}],
        "max_depth": MAX_DEPTH,
        "current_score": _score(),
        "redirect_used": False,
        "downgrade_used": False,
    }
    state.update(overrides)
    return state


@pytest.mark.asyncio
async def test_plan_node_slices_questions_and_resets_state(monkeypatch):
    """plan 节点截断到 MAX_QUESTIONS(6)，并重置游标、计数、追问深度和各开关。"""
    async def fake_chat_json(messages, *, schema, client, **kwargs):
        assert schema is QuestionBatch
        return QuestionBatch(questions=_questions(8))

    monkeypatch.setattr(nodes, "chat_json", fake_chat_json)
    state = {"position": "后端", "profile_summary": "画像", "experience_records": []}
    out = await make_plan_node(object())(state)

    assert len(out["questions"]) == MAX_QUESTIONS == 6
    assert out["cursor"] == 0
    assert out["asked_count"] == 0
    assert out["current_depth"] == 0
    assert out["low_score_streak"] == 0
    assert out["downgrade_used"] is False
    assert out["redirect_used"] is False
    assert out["ended"] is False


@pytest.mark.asyncio
async def test_ask_node_picks_first_then_next_then_finishes(monkeypatch):
    """首问不调用模型：按 cursor 取题并更新计数；题目池耗尽则结束。"""
    async def fail_chat_json(*args, **kwargs):
        raise AssertionError("下一道首问不应调用模型")

    monkeypatch.setattr(nodes, "chat_json", fail_chat_json)
    ask = make_ask_node(object())
    pool = [q.model_dump() for q in _questions(2)]
    state = {"questions": pool, "cursor": 0, "asked_count": 0, "current_depth": 0}

    out1 = await ask(state)
    assert out1["current_question"]["id"] == "Q1"
    assert out1["current_question"]["depth"] == 0
    assert out1["current_question"]["parent_id"] is None
    assert out1["current_question"]["template_id"] is None
    assert out1["cursor"] == 1
    assert out1["current_depth"] == 0
    assert out1["asked_count"] == 1

    out2 = await ask({**state, "cursor": 1, "asked_count": 1})
    assert out2["current_question"]["id"] == "Q2"
    assert out2["cursor"] == 2
    assert out2["asked_count"] == 2

    out3 = await ask({**state, "cursor": 2, "asked_count": 2})
    assert out3 == {
        "ended": True,
        "should_continue": False,
        "current_question": None,
        "next_action": "finish",
    }


@pytest.mark.asyncio
async def test_ask_node_followup_inherits_dimension_and_increments_depth(monkeypatch):
    """追问分支调用模型生成 FollowUp，继承维度/来源并记录 parent_id、depth、template_id。"""
    async def fake_chat_json(messages, *, schema, client, **kwargs):
        assert schema is FollowUp
        return FollowUp(
            question_id="Q1", depth=1, template_id="tpl-1", text="请展开说说"
        )

    monkeypatch.setattr(nodes, "chat_json", fake_chat_json)
    cur = {"id": "Q1", "dimension": "深度", "text": "原题", "source": "project"}
    state = {
        "next_action": "followup",
        "current_question": cur,
        "current_depth": 0,
        "asked_count": 1,
        "current_answer": "我的回答",
        "current_score": {"comment": "可以更深入"},
        "questions": [cur],
        "cursor": 1,
    }
    out = await make_ask_node(object())(state)

    assert out["current_question"] == {
        "id": "Q1",
        "dimension": "深度",
        "text": "请展开说说",
        "source": "project",
        "parent_id": "Q1",
        "depth": 1,
        "template_id": "tpl-1",
    }
    assert out["current_depth"] == 1
    assert out["asked_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scores", "prev_streak", "expected_streak"),
    [
        ({"正确性": 2, "深度": 2, "条理": 2, "表达": 2}, 1, 2),
        ({"正确性": 1, "深度": 2, "条理": 2, "表达": 3}, 0, 1),
        ({"正确性": 3, "深度": 3, "条理": 3, "表达": 3}, 5, 0),
    ],
)
async def test_score_node_updates_streak(monkeypatch, scores, prev_streak, expected_streak):
    """评分节点写入 current_score，均值 <=2 连续计数、>2 清零。"""
    async def fake_chat_json(messages, *, schema, client, **kwargs):
        assert schema is ScoreResult
        return ScoreResult(
            question_id="Q1", scores=DimensionScores(**scores), comment="点评"
        )

    monkeypatch.setattr(nodes, "chat_json", fake_chat_json)
    state = {
        "current_question": {"id": "Q1", "dimension": "正确性", "text": "题目"},
        "current_answer": "回答",
        "profile_summary": "画像",
        "low_score_streak": prev_streak,
    }
    out = await make_score_node(object())(state)
    assert out["current_score"]["scores"] == scores
    assert out["current_score"]["comment"] == "点评"
    assert out["low_score_streak"] == expected_streak


def test_decide_finishes_at_max_questions():
    """达到题量上限直接 finish。"""
    out = decide(_base_state(asked_count=MAX_QUESTIONS))
    assert out == {"next_action": "finish", "should_continue": False, "ended": True}


def test_decide_redirects_off_topic_once():
    """跑题第一次 redirect 并标记 redirect_used；已用过则 next，题目耗尽则 finish。"""
    out = decide(_base_state(current_score=_score(on_topic=False)))
    assert out == {
        "next_action": "redirect",
        "redirect_used": True,
        "should_continue": True,
    }
    out2 = decide(_base_state(current_score=_score(on_topic=False), redirect_used=True))
    assert out2 == {"next_action": "next", "should_continue": True}
    out3 = decide(
        _base_state(current_score=_score(on_topic=False), redirect_used=True, cursor=2)
    )
    assert out3 == {"next_action": "finish", "should_continue": False, "ended": True}


def test_decide_switches_question_at_max_depth():
    """追问深度达到 max_depth 时换下一题；没有下一题则 finish。"""
    out = decide(_base_state(current_depth=MAX_DEPTH))
    assert out == {"next_action": "next", "should_continue": True}
    out2 = decide(_base_state(current_depth=MAX_DEPTH, cursor=2))
    assert out2 == {"next_action": "finish", "should_continue": False, "ended": True}


def test_decide_downgrades_once_for_low_score():
    """低分且未降级时 downgrade 一次；已降级则 next，无下一题 finish。"""
    low = _score({"正确性": 2, "深度": 2, "条理": 2, "表达": 2})
    out = decide(_base_state(current_score=low))
    assert out == {
        "next_action": "downgrade",
        "downgrade_used": True,
        "should_continue": True,
    }
    out2 = decide(_base_state(current_score=low, downgrade_used=True))
    assert out2 == {"next_action": "next", "should_continue": True}
    out3 = decide(_base_state(current_score=low, downgrade_used=True, cursor=2))
    assert out3 == {"next_action": "finish", "should_continue": False, "ended": True}


def test_decide_followups_for_normal_or_high_score():
    """分数正常（均值 >2）时继续追问当前题。"""
    out = decide(_base_state(current_score=_score({"正确性": 3, "深度": 3, "条理": 3, "表达": 3})))
    assert out == {"next_action": "followup", "should_continue": True}


def test_decide_priority_order():
    """决策优先级：题量封顶 > 跑题纠正 > 追问深度上限 > 低分降级 > 默认追问。"""
    # 题量封顶优先于跑题
    out = decide(_base_state(asked_count=MAX_QUESTIONS, current_score=_score(on_topic=False)))
    assert out["next_action"] == "finish"
    # 跑题优先于深度和低分
    out = decide(_base_state(current_depth=MAX_DEPTH, current_score=_score(on_topic=False)))
    assert out["next_action"] == "redirect"
    # 深度优先于低分
    out = decide(
        _base_state(
            current_depth=MAX_DEPTH,
            current_score=_score({"正确性": 1, "深度": 1, "条理": 1, "表达": 1}),
        )
    )
    assert out["next_action"] == "next"


@pytest.mark.asyncio
async def test_chat_json_retries_after_validation_error(monkeypatch):
    """chat_json 解析/校验失败时重试，并把错误输出与修复提示追加到下一轮消息。"""
    calls = []

    async def fake_request(client, base_url, payload, timeout):
        calls.append(payload)
        if len(calls) == 1:
            return "不是JSON"
        return '{"question_id":"Q1","depth":1,"text":"请展开"}'

    monkeypatch.setattr(llm, "_request", fake_request)
    result = await llm.chat_json(
        [{"role": "user", "content": "生成追问"}],
        schema=FollowUp,
        client=object(),
        max_attempts=2,
    )
    assert result.question_id == "Q1"
    assert result.depth == 1
    assert len(calls) == 2
    second_messages = calls[1]["messages"]
    assert any(
        m["role"] == "assistant" and m["content"] == "不是JSON"
        for m in second_messages
    )
    assert any(
        m["role"] == "user" and "上一次输出不合法" in m["content"]
        for m in second_messages
    )


@pytest.mark.asyncio
async def test_chat_json_raises_after_exhausting_retries(monkeypatch):
    """超过 max_attempts 仍失败时抛 LLMError（消息含“校验失败”），调用次数等于上限。"""
    calls = []

    async def fake_request(client, base_url, payload, timeout):
        calls.append(payload)
        return "not json"

    monkeypatch.setattr(llm, "_request", fake_request)
    with pytest.raises(llm.LLMError, match="校验失败"):
        await llm.chat_json(
            [{"role": "user", "content": "x"}],
            schema=FollowUp,
            client=object(),
            max_attempts=2,
        )
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_chat_json_does_not_retry_http_errors(monkeypatch):
    """HTTP 层错误（LLMError）不重试，只调用一次并原样抛出。"""
    calls = []

    async def fake_request(client, base_url, payload, timeout):
        calls.append(payload)
        raise llm.LLMError("HTTP 500:boom")

    monkeypatch.setattr(llm, "_request", fake_request)
    with pytest.raises(llm.LLMError, match="HTTP 500"):
        await llm.chat_json(
            [{"role": "user", "content": "x"}],
            schema=FollowUp,
            client=object(),
            max_attempts=3,
        )
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_chat_json_strips_code_fences(monkeypatch):
    """模型返回 ```json 代码块包裹的 JSON 时先剥离围栏再解析。"""
    async def fake_request(client, base_url, payload, timeout):
        return '```json\n{"question_id":"Q1","depth":1,"text":"追问"}\n```'

    monkeypatch.setattr(llm, "_request", fake_request)
    result = await llm.chat_json(
        [{"role": "user", "content": "x"}],
        schema=FollowUp,
        client=object(),
    )
    assert result.text == "追问"
