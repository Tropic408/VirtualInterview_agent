"""面试会话服务：state ↔ MySQL 互转 + 调图 + 落库。

为什么单独一层：
图只认 dict，DB 只认 ORM 对象，两边都不该碰对方的细节。
这层是唯一的翻译官，也是唯一知道「一次请求写哪几张表」的地方。

两个关键约定：

1) **题目用 (seq, depth) 定位，不用 id。**
   ask 节点生成追问时，会把输入里的 question_id 原样回填，
   而输入传的是父题的 id —— 于是一条链上 Q1→追问→再追问，三个业务 id 全是 "Q1"。
   所以业务 id 不能当键；(session_id, seq, depth) 才唯一。

2) **一次请求一个事务。**
   LLM 调用全部在内存里跑完，成功后再一次性写 answers / questions / state_json。
   LLM 失败就一个字节都不落库，用户重试即可，不会出现「有分数没下一题」的半截状态。
"""
import json
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

import httpx

from app.graph.build import build_answer_graph, build_start_graph
from app.graph.state import MAX_DEPTH, MAX_QUESTIONS
from app.models.interview import Answer, ExperienceItem, Interview, Project, Question
from app.services.profile import build_profile, render_profile


# ---------------- state 与 DB 的互转 ----------------

def _stamp_seq(state: dict, prev: dict | None = None) -> None:
    """给题目注入 seq，让 (seq, depth) 成为唯一键。

    首问的 seq 就是它在题池里的序号；追问沿用父题的 seq，只把 depth 加一。
    prev 是「上一轮被回答的那道题」，追问时从它身上继承 seq。
    """
    # 题池里的是"还没问完"的候选题，序号即数组下标+1
    for i, q in enumerate(state.get("questions") or [], 1):
        q.setdefault("seq", i)

    cur = state.get("current_question")
    if not cur:
        return
    if cur.get("depth", 0) == 0:
        # ask 节点选出当前题后把 cursor 加了 1，所以当前首问的序号恰好等于 cursor
        cur.setdefault("seq", state.get("cursor", 1))
    elif prev is not None:
        cur.setdefault("seq", prev.get("seq", 1))
    else:
        cur.setdefault("seq", 1)


def load_state(db: Session, session: Interview) -> dict:
    """从快照恢复 state。

    没有快照（比如手工插的会话）时给出最小骨架，保证不 500；
    真正的分支只走有快照的那条。
    """
    state = json.loads(session.state_json) if session.state_json else {}
    state.setdefault("session_id", session.id)
    state.setdefault("position", session.position or "")
    state.setdefault("max_depth", MAX_DEPTH)
    return state


def save_state(session: Interview, state: dict) -> None:
    # ensure_ascii=False：中文题面在库里直接可读，排查时不用解码
    session.state_json = json.dumps(state, ensure_ascii=False)


# ---------------- 落库 ----------------

def _persist_question(db: Session, session: Interview, q: dict) -> Question:
    """写一道题。

    行的主键用 uuid4；业务 id（Q1）不落库——它在追问链上会重复，做不了键。
    parent_id 存父题的 uuid，和 state 里的业务 id 分开维护。
    """
    parent_uuid = None
    if q.get("depth", 0) > 0:
        parent = db.scalar(select(Question).where(
            Question.session_id == session.id,
            Question.seq == q["seq"],
            Question.depth == q["depth"] - 1,
        ))
        parent_uuid = parent.id if parent else None

    row = Question(
        id=str(uuid.uuid4()),
        session_id=session.id,
        seq=q["seq"],
        depth=q.get("depth", 0),
        dimension=q["dimension"],
        text=q["text"],
        source=q.get("source", "project"),
        parent_id=parent_uuid,
        template_id=q.get("template_id"),
    )
    db.add(row)
    db.flush()          # flush 后 row.id 才可用（flush 不提交事务）
    return row


def _persist_answer(
    db: Session,
    session: Interview,
    answered: dict,
    answer_text: str,
    score: dict | None,
) -> None:
    """写本次回答与分项分数。

    answered 必须是**答题前**的 current_question。
    图跑完后 current_question 已经被 ask 节点覆盖成下一题了，
    如果拿图的输出，分数会挂到追问那道上——不报错，但数据全错。
    """
    row = db.scalar(select(Question).where(
        Question.session_id == session.id,
        Question.seq == answered["seq"],
        Question.depth == answered.get("depth", 0),
    ))
    if row is None:
        raise RuntimeError("当前题不在库里，state 与 questions 表不一致")

    s = (score or {}).get("scores") or {}
    db.add(Answer(
        id=str(uuid.uuid4()),
        question_id=row.id,
        text=answer_text,
        score_correctness=s.get("正确性"),
        score_depth=s.get("深度"),
        score_structure=s.get("条理"),
        score_expression=s.get("表达"),
        comment=(score or {}).get("comment"),
        evidence_json=json.dumps((score or {}).get("evidence", []), ensure_ascii=False),
    ))


# ---------------- 对外流程 ----------------

def _load_experience(db: Session, limit: int = 30) -> list[dict]:
    """把面经记录翻成出题官认的形状。

    文档 :141 定的是 v1「整批传入」——按覆盖缺口挑选留到 v3，所以这里不做
    相关性筛选，表里有几条就给几条（当前 15 条，prompt 也就多几 KB）。

    tags_json 里混着 intent / tags / source 三类信息，必须拆开传：
    整段塞进去，模型会把 source（文件名）当成考察维度。
    """
    records: list[dict] = []
    for row in db.scalars(select(ExperienceItem).limit(limit)).all():
        try:
            meta = json.loads(row.tags_json) if row.tags_json else {}
        except json.JSONDecodeError:      # 手工改过的脏数据不该让开场 500
            meta = {}
        records.append({
            "dimension": row.dimension,
            "question": row.raw_text,
            "intent": meta.get("intent", ""),
            "followup": row.followup_template or "",
            "tags": meta.get("tags", []),
        })
    return records


async def start(
    db: Session,
    http: httpx.AsyncClient,
    *,
    position: str,
    project_id: str | None,
    profile_summary: str | None,
) -> dict:
    """开一场新面试：出题 + 落第一题。

    事务边界：session 先 flush 不提交，LLM 失败时整体回滚，
    库里不会留下一个「有会话没题目」的空壳。
    """
    summary = profile_summary
    profile_json: str | None = None
    if project_id and not summary:
        proj = db.get(Project, project_id)
        if proj is None:
            raise LookupError(f"project 不存在：{project_id}")
        # 拿了项目就顺手把画像做出来：一次确定性计算，比每轮都重算便宜，
        # 也保证同一次会话里出题官看到的画像始终一致
        profile = build_profile(proj.summary, proj.evidence_json or "")
        profile_json = profile.to_json()
        summary = render_profile(profile)

    session = Interview(
        id=str(uuid.uuid4()),
        position=position,
        status="active",
        project_id=project_id,
        profile_json=profile_json,
    )
    db.add(session)
    db.flush()

    state = {
        "session_id": session.id,
        "position": position,
        "profile_summary": summary or "",
        "max_depth": MAX_DEPTH,
        "experience_records": _load_experience(db),
    }

    try:
        # 图内部调两次模型（出题 + 第一问），失败会抛 LLMError
        state = await build_start_graph(http).ainvoke(state)

        _stamp_seq(state)
        _persist_question(db, session, state["current_question"])
        save_state(session, state)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return state


async def answer(
    db: Session,
    http: httpx.AsyncClient,
    session_id: str,
    text: str,
) -> dict:
    """答一题：打分 → 决策 → 追问或换题。成功才落库。"""
    session = db.get(Interview, session_id)
    if session is None:
        raise LookupError("会话不存在")
    if session.status != "active":
        raise ValueError("会话已结束")

    state = load_state(db, session)
    if not state.get("current_question"):
        raise ValueError("没有待回答的题")

    # 先留一份被回答的题；图跑完后 state["current_question"] 会被覆盖
    answered = dict(state["current_question"])
    state["current_answer"] = text

    # LLM 全部在内存里跑：失败时下面一行都不会执行
    new_state = await build_answer_graph(http).ainvoke(state)

    try:
        _persist_answer(db, session, answered, text, new_state.get("current_score"))

        nxt = new_state.get("current_question")
        if nxt and not new_state.get("ended"):
            _stamp_seq(new_state, prev=answered)
            _persist_question(db, session, nxt)

        save_state(session, new_state)
        if new_state.get("ended"):
            session.status = "completed"
        db.commit()
    except Exception:
        db.rollback()
        raise

    return new_state


def detail(db: Session, session_id: str) -> dict:
    """断线恢复：会话信息 + 历史问答 + 当前题 + 进度。"""
    session = db.get(Interview, session_id)
    if session is None:
        raise LookupError("会话不存在")

    # outerjoin：题已经出了但还没答的，也要出现在历史里（answer 为 None）
    rows = db.execute(
        select(Question, Answer)
        .outerjoin(Answer, Answer.question_id == Question.id)
        .where(Question.session_id == session_id)
        .order_by(Question.seq, Question.depth)
    ).all()

    history = [{
        "seq": q.seq,
        "depth": q.depth,
        "question": q.text,
        "answer": a.text if a else None,
        "score": ({
            "正确性": a.score_correctness,
            "深度": a.score_depth,
            "条理": a.score_structure,
            "表达": a.score_expression,
            "comment": a.comment,
        } if a else None),
    } for q, a in rows]

    state = load_state(db, session)
    return {
        "session": {
            "id": session.id,
            "position": session.position,
            "status": session.status,
            "project_id": session.project_id,
            "updated_at": session.updated_at.isoformat() if session.updated_at else None,
        },
        "history": history,
        "current_question": state.get("current_question"),
        "progress": {"asked": len(rows), "max": MAX_QUESTIONS},
    }
