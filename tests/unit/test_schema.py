"""Schema.agent 单元测试。

覆盖出题批、单题、四维评分、评分结果和追问的字段约束、取值范围与额外字段拒绝。
"""
import pytest
from pydantic import ValidationError

from Schema.agent import (
    MAX_DEPTH,
    DimensionScores,
    FollowUp,
    QuestionBatch,
    QuestionItem,
    ScoreResult,
)


def _q(qid="Q1", dimension="正确性", text="题目", source="project"):
    """构造合法 QuestionItem 字典，可按参数覆盖字段。"""
    return {"id": qid, "dimension": dimension, "text": text, "source": source}


def test_question_batch_accepts_five_to_eight_unique_questions():
    """QuestionBatch 允许 5–8 道不重复的题。"""
    assert len(QuestionBatch(questions=[_q(f"Q{i}") for i in range(5)]).questions) == 5
    assert len(QuestionBatch(questions=[_q(f"Q{i}") for i in range(8)]).questions) == 8


@pytest.mark.parametrize("count", [4, 9])
def test_question_batch_size_limits(count):
    """少于 5 或多于 8 道题时校验失败。"""
    with pytest.raises(ValidationError):
        QuestionBatch(questions=[_q(f"Q{i}") for i in range(count)])


def test_question_batch_rejects_duplicate_ids():
    """题目 id 重复时抛 ValidationError，错误类型为 duplicate_question_id。"""
    with pytest.raises(ValidationError) as excinfo:
        QuestionBatch(questions=[_q("Q1"), _q("Q1"), _q("Q2"), _q("Q3"), _q("Q4")])
    assert "duplicate_question_id" in [e["type"] for e in excinfo.value.errors()]


def test_question_item_rejects_extra_fields_and_bad_values():
    """QuestionItem 禁止额外字段，text 非空，dimension/source 必须合法。"""
    with pytest.raises(ValidationError):
        QuestionItem(**{**_q(), "extra": "x"})
    with pytest.raises(ValidationError):
        QuestionItem(**_q(text=""))
    with pytest.raises(ValidationError):
        QuestionItem(**_q(dimension="其他"))
    with pytest.raises(ValidationError):
        QuestionItem(**_q(source="other"))


def test_dimension_scores_requires_all_four_and_range_1_to_5():
    """四维分数缺一不可且每项在 1–5，mean() 返回四维算术平均。"""
    scores = DimensionScores(正确性=1, 深度=5, 条理=3, 表达=4)
    assert scores.mean() == 3.25
    with pytest.raises(ValidationError):
        DimensionScores(正确性=1, 深度=5, 条理=3)
    for bad in (0, 6):
        with pytest.raises(ValidationError):
            DimensionScores(正确性=bad, 深度=5, 条理=3, 表达=4)


def test_score_result_defaults_and_constraints():
    """ScoreResult 默认 on_topic=True、evidence=[]，comment/question_id 非空，禁止额外字段。"""
    result = ScoreResult(
        question_id="Q1",
        scores={"正确性": 4, "深度": 4, "条理": 4, "表达": 4},
        comment="不错",
    )
    assert result.on_topic is True
    assert result.evidence == []
    with pytest.raises(ValidationError):
        ScoreResult(
            question_id="Q1",
            scores={"正确性": 4, "深度": 4, "条理": 4, "表达": 4},
            comment="",
        )
    with pytest.raises(ValidationError):
        ScoreResult(
            question_id="",
            scores={"正确性": 4, "深度": 4, "条理": 4, "表达": 4},
            comment="x",
        )
    with pytest.raises(ValidationError):
        ScoreResult(
            question_id="Q1",
            scores={"正确性": 4, "深度": 4, "条理": 4, "表达": 4},
            comment="x",
            extra=1,
        )


def test_followup_depth_and_text_constraints():
    """FollowUp 的 template_id 默认空串、MAX_DEPTH=3，depth 限 1–3，text/question_id 非空。"""
    f = FollowUp(question_id="Q1", depth=1, text="追问")
    assert f.template_id == ""
    assert MAX_DEPTH == 3
    for bad in (0, 4):
        with pytest.raises(ValidationError):
            FollowUp(question_id="Q1", depth=bad, text="追问")
    with pytest.raises(ValidationError):
        FollowUp(question_id="Q1", depth=1, text="")
    with pytest.raises(ValidationError):
        FollowUp(question_id="", depth=1, text="追问")
