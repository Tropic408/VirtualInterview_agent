"""v1 的四张表：会话 / 题目 / 回答打分 / 面经存储箱。

表结构直接对应文档「三、三个 Agent 的固定接口」：
  QuestionItem  → questions
  ScoreResult   → answers（四个分项 + comment + evidence）
  FollowUp      → questions（parent_id + depth + template_id，见下方说明）
  SessionStatus → interview_sessions.status
"""
from datetime import datetime

from sqlalchemy import String, Text, DateTime, func, ForeignKey, Integer, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Interview(Base):
    """一场面试。断线恢复、历史列表、画像层都从这张表出发。"""

    __tablename__ = "interview_sessions"

    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    position: Mapped[str | None] = mapped_column(String(64))

    # 这场面试基于哪个项目。可空：允许不开项目直接面。
    # 不加外键约束只建索引——项目删了也不该让历史会话失去引用。
    project_id: Mapped[str | None] = mapped_column(String(36),index=True)
    status: Mapped[str] = mapped_column(String(16),default="active",index=True)
    #用户画像层快照: 存快照而不是实时算，是为了让历史记录可复现
    profile_json: Mapped[str | None] = mapped_column(Text)

    # 状态机快照（M1）：整份 InterviewState 的 JSON。
    # 存整份而不是只存记忆位，是为了恢复时零推导——cursor、asked_count、
    # 题池、downgrade_used / redirect_used 一并回来，不会出现快照与事件表打架。
    state_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime,server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,server_default=func.now(),onupdate=func.now()
    )
    questions: Mapped[list["Question"]] = relationship(
        back_populates="session",cascade="all,delete-orphan"
    )

class Question(Base):
    """题目。首问和追问共用这一张表。

    depth=0 是首问，depth>=1 是追问；parent_id 指向追问链的上一环。
    这样「Q1 → F1 → F2」就是三行同一张表、parent_id 串起来的树。
    选择复用的核心理由：追问链是递归结构，而 answers 表只需要一个父指针。
    """

    __tablename__ = "questions"

    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(36),ForeignKey("interview_sessions.id",ondelete="cascade"),index=True
    )

    seq: Mapped[int] = mapped_column(SmallInteger) #会话内第几题
    dimension: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(24)) #project|interview_experience

    # 自引用外键（指向本表的 id）。没有建 ForeignKey 约束，因为追问链删除
    # 一律跟随 session 级联，单独校验父指针意义不大，还能省一次索引维护。
    parent_id: Mapped[str|None] = mapped_column(String(36),index=True)

    depth: Mapped[int] = mapped_column(SmallInteger,default=0)
    template_id: Mapped[str|None] = mapped_column(String(36))

    created_at: Mapped[datetime] = mapped_column(DateTime,server_default=func.now())

    session: Mapped[Interview] = relationship(back_populates="questions")
    answers: Mapped[list["Answer"]] = relationship(
        back_populates="question",cascade="all,delete-orphan"
    )

class Answer(Base):
     """一次作答及其评分结果。

    刻意不设「总分」列：文档要求绝不直接甩总分。
    需要总分时在查询里算 AVG 或 SUM，保证四个分项是唯一事实来源。
    """
     __tablename__ = "answers"

     id: Mapped[str] = mapped_column(String(36), primary_key=True)
     question_id: Mapped[str] = mapped_column(
         String(36), ForeignKey("questions.id", ondelete="CASCADE"), index=True
     )

     text: Mapped[str] = mapped_column(Text)

     # SmallInteger 范围 ±32767，装 1–5 的分足够，比 Integer 省一半空间。
     # 可空：用户还没作答/还没打分时为 NULL，而不是填 0——
     # 0 会被 AVG 当成真实分数拉低均值，NULL 不会被聚合函数计入。
     score_correctness: Mapped[int | None] = mapped_column(SmallInteger)
     score_depth: Mapped[int | None] = mapped_column(SmallInteger)
     score_structure: Mapped[int | None] = mapped_column(SmallInteger)
     score_expression: Mapped[int | None] = mapped_column(SmallInteger)

     comment: Mapped[str | None] = mapped_column(Text)
     evidence_json: Mapped[str | None] = mapped_column(Text)

     created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

     question: Mapped[Question] = relationship(back_populates="answers")


class ExperienceItem(Base):
    """面经存储箱。

        文档的双结构在这里落地：
          原文块 raw_text   → 走向量库（Qdrant 里的点由 point_id 反查回这一行）
          结构化字段        → 只做元数据，不参与 embedding
        先按标签过滤，再用向量排序
        """

    __tablename__ = "interview_experiences"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)

    # 指向 Qdrant 里的点 id。建索引是为了「从向量命中反查原文」这个方向的查询。
    point_id: Mapped[str | None] = mapped_column(String(36), index=True)

    raw_text: Mapped[str] = mapped_column(Text)
    dimension: Mapped[str] = mapped_column(String(32))
    followup_template: Mapped[str | None] = mapped_column(Text)
    tags_json: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Project(Base):
    """一次项目解析的缓存。

    为什么单独一张表而不是塞进 interview_sessions：
    解析结果是「项目资产」，一场面试用一次，但同一个人可能开多场面试，
    甚至换岗位再面一遍。放会话表里就得每场重解析，白花钱。
    fingerprint 命中即复用，一次都不调模型。
    """
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)   # sha256 十六进制
    summary: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[str | None] = mapped_column(Text)            # 画像层读这个
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Resume(Base):
    """简历原文。v1 只存不用：简历评判整条链路在二期（文档 :124），
    存原文是为了二期做评判时不用让用户重传。

    只存解析后的纯文本，不存原始文件：PDF/Word 二进制入库既占空间，
    又需要额外处理下载与鉴权，而二期做评判要的也只是文本。
    """

    __tablename__ = "resumes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    text: Mapped[str] = mapped_column(Text)
    # 用 Integer 不用 SmallInteger：SmallInteger 上限 32767，长简历会溢出
    char_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())










