import os
import zipfile
from collections import deque

import pytest
from sqlalchemy.engine import URL

# 在导入任何 app 模块之前设置测试环境变量：单元测试不连接真实依赖，
# 这里只填满足 Settings 必填校验的占位值，避免读取真实 .env 中的配置与凭据
os.environ["APP_ENV"] = "test"
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/15"
os.environ["QDRANT_URL"] = "http://127.0.0.1:6333"
os.environ["MYSQL_DSN"] = (
    "mysql+pymysql://test:test@127.0.0.1:3306/virtualinterview_test?charset=utf8mb4"
)
os.environ["DASHSCOPE_API_KEY"] = "sk-test-key"

from Schema.agent import (  # noqa: E402  (必须在环境变量之后导入 app 相关模块)
    DimensionScores,
    FollowUp,
    QuestionBatch,
    QuestionItem,
    ScoreResult,
)


@pytest.fixture
def make_zip(tmp_path):
    """把 {归档内路径: 内容} 打包成临时 ZIP，返回路径。"""
    def _make(files: dict[str, bytes | str], name: str = "sample.zip"):
        path = tmp_path / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for arcname, content in files.items():
                if isinstance(content, str):
                    content = content.encode("utf-8")
                zf.writestr(arcname, content)
        return path

    return _make


# ---------------- 模型 Mock（统一注入方式） ----------------

class GraphLLMStub:
    """可配置的图节点模型桩。

    替换 ``app.graph.nodes.chat_json``：按 schema 分发出题批、追问、评分结果，
    不发起任何真实 HTTP 请求。队列非空时依次返回，否则返回默认值。
    """

    def __init__(self):
        dims = ("正确性", "深度", "条理", "表达")
        self.questions = [
            QuestionItem(
                id=f"Q{i}",
                dimension=dims[(i - 1) % 4],
                text=f"题目{i}",
                source="project",
            )
            for i in range(1, 7)
        ]
        self.scores = deque()
        self.followups = deque()
        self.error = None
        self.fail_on = None
        self.calls = []
        self.score_calls = 0
        self.followup_calls = 0

    def queue_scores(self, *results):
        self.scores.extend(results)

    def queue_followups(self, *results):
        self.followups.extend(results)

    @staticmethod
    def default_score() -> ScoreResult:
        return ScoreResult(
            question_id="Q1",
            scores=DimensionScores(正确性=4, 深度=4, 条理=4, 表达=4),
            on_topic=True,
            comment="回答不错",
            evidence=["项目材料"],
        )

    async def chat_json(self, messages, *, schema, client, **kwargs):
        self.calls.append(schema)
        if self.error is not None and (self.fail_on is None or self.fail_on is schema):
            raise self.error
        if schema is QuestionBatch:
            return QuestionBatch(questions=self.questions)
        if schema is FollowUp:
            self.followup_calls += 1
            if self.followups:
                return self.followups.popleft()
            return FollowUp(
                question_id="Q1",
                depth=1,
                template_id=f"tpl-{self.followup_calls}",
                text=f"追问{self.followup_calls}",
            )
        if schema is ScoreResult:
            self.score_calls += 1
            if self.scores:
                return self.scores.popleft()
            return self.default_score()
        raise AssertionError(f"非预期的 schema: {schema!r}")


@pytest.fixture
def graph_llm(monkeypatch):
    """把 app.graph.nodes.chat_json 替换成可控桩，返回控制器供用例配置。"""
    from app.graph import nodes

    stub = GraphLLMStub()

    async def fake_chat_json(messages, *, schema, client, **kwargs):
        return await stub.chat_json(messages, schema=schema, client=client, **kwargs)

    monkeypatch.setattr(nodes, "chat_json", fake_chat_json)
    return stub


# ---------------- 测试数据库（独立 MySQL 容器 + 独立库名） ----------------

@pytest.fixture(scope="session")
def mysql_dsn():
    """启动临时 MySQL 容器，返回随机端口 + 独立库名的 DSN。

    不读取 compose 固定端口，也不连接本机已有 MySQL，避免污染现有数据。
    """
    from testcontainers.mysql import MySqlContainer

    container = MySqlContainer(
        "mysql:8.0",
        username="test",
        password="test",
        dbname="virtualinterview_test",
    )
    container.start()
    try:
        url = URL.create(
            drivername="mysql+pymysql",
            username=container.username,
            password=container.password,
            host=container.get_container_host_ip(),
            port=container.get_exposed_port(3306),
            database=container.dbname,
            query={"charset": "utf8mb4"},
        )
        yield url.render_as_string(hide_password=False)
    finally:
        container.stop()


@pytest.fixture(scope="session")
def db_engine(mysql_dsn):
    """会话级测试 engine，按 ORM 元数据建表。"""
    from sqlalchemy import create_engine

    from app.models.base import Base
    import app.models.interview  # noqa: F401  注册所有表

    engine = create_engine(mysql_dsn, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def db_session_factory(db_engine):
    """绑定测试库的 sessionmaker，行为与 app.core.db.SessionLocal 一致。"""
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)


def _delete_all_rows(engine) -> None:
    from app.models.base import Base
    import app.models.interview  # noqa: F401

    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())


@pytest.fixture
def db_cleanup(db_engine):
    """每个依赖数据库的用例前后清空测试库，保证用例间隔离。"""
    _delete_all_rows(db_engine)
    yield
    _delete_all_rows(db_engine)


@pytest.fixture
def db_session(db_cleanup, db_session_factory):
    """用例级 DB Session，自动清库并在结束时关闭。"""
    session = db_session_factory()
    try:
        yield session
    finally:
        session.close()
