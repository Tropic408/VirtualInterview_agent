"""面试会话的三个端点。

这一层是薄壳：只管参数校验、错误码映射、把 state 摘成前端需要的字段。
业务逻辑全在 app/services/interview.py。
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.graph.state import MAX_QUESTIONS
from app.models.interview import Interview
from app.services import interview as svc
from app.services.llm import LLMError

router = APIRouter(prefix="/api/interview", tags=["interview"])


class StartRequest(BaseModel):
    position: str = Field(min_length=1, description="岗位/技术栈")
    # 给了就从 projects 表取摘要；也可以直接给 profile_summary 覆盖
    project_id: str | None = None
    profile_summary: str | None = None


class AnswerRequest(BaseModel):
    answer: str = Field(min_length=1, description="用户这一轮的回答")


def _payload(state: dict) -> dict:
    """state → 对外响应，只暴露前端要用的字段。

    不直接返回整份 state：里面有题池、两个 flag、公式化字段，
    对客户端是噪音，也容易让前端依赖不该依赖的东西。
    """
    cur = state.get("current_question")
    return {
        "question": ({
            "seq": cur.get("seq"),
            "depth": cur.get("depth", 0),
            "dimension": cur.get("dimension"),
            "text": cur.get("text"),
        } if cur else None),
        "ended": bool(state.get("ended")),
        "progress": {
            "asked": state.get("asked_count", 0),
            "max": MAX_QUESTIONS,
        },
    }


@router.post("/start")
async def start(
    req: StartRequest,
    request: Request,
    db: Session = Depends(get_session),
):
    """开一场新面试，返回第一题。"""
    try:
        state = await svc.start(
            db,
            request.app.state.http_client,
            position=req.position,
            project_id=req.project_id,
            profile_summary=req.profile_summary,
        )
    except LookupError as e:          # 项目不存在
        raise HTTPException(404, str(e))
    except LLMError as e:             # 模型挂了
        raise HTTPException(502, f"模型调用失败：{e}")

    # 画像只影响首问，所以只在 start 的响应里带一次；answer/detail 不带，避免重复噪音
    row = db.get(Interview, state["session_id"])
    profile = json.loads(row.profile_json) if row and row.profile_json else None
    return {"session_id": state["session_id"], **_payload(state), "profile": profile}


@router.post("/{session_id}/answer")
async def answer(
    session_id: str,
    req: AnswerRequest,
    request: Request,
    db: Session = Depends(get_session),
):
    """提交一轮回答，返回打分结果与下一题。"""
    try:
        state = await svc.answer(
            db, request.app.state.http_client, session_id, req.answer
        )
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:           # 会话已结束 / 没有待答题
        raise HTTPException(409, str(e))
    except LLMError as e:
        raise HTTPException(502, f"模型调用失败：{e}")

    return {"score": state.get("current_score"), **_payload(state)}


@router.get("/{session_id}")
def detail(session_id: str, db: Session = Depends(get_session)):
    """断线恢复：拿回历史、当前题和进度。"""
    try:
        return svc.detail(db, session_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
