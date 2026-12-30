"""Alembic 数据库迁移测试（计划第 7 节）。

使用独立的临时 MySQL 容器（随机端口 + 每个用例独立库名），不连接本机
3306 上的现有数据。覆盖空库升级、表结构/索引/约束、旧库升级保数据、
历史 documents 表保留、重复升级幂等、各版本 downgrade 以及 ORM 与迁移
后数据库结构的一致性检查。
"""
import io
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HEAD_REVISION = "0003_resumes_and_index_name"

EXPECTED_TABLES = {
    "interview_sessions",
    "questions",
    "answers",
    "interview_experiences",
    "projects",
    "resumes",
}

# 表 -> {列名: (MySQL 类型, 是否可空)}
EXPECTED_COLUMNS = {
    "interview_sessions": {
        "id": ("VARCHAR(36)", False),
        "position": ("VARCHAR(64)", True),
        "project_id": ("VARCHAR(36)", True),
        "status": ("VARCHAR(16)", False),
        "profile_json": ("TEXT", True),
        "state_json": ("TEXT", True),
        "created_at": ("DATETIME", False),
        "updated_at": ("DATETIME", False),
    },
    "questions": {
        "id": ("VARCHAR(36)", False),
        "session_id": ("VARCHAR(36)", False),
        "seq": ("SMALLINT", False),
        "dimension": ("VARCHAR(16)", False),
        "text": ("TEXT", False),
        "source": ("VARCHAR(24)", False),
        "parent_id": ("VARCHAR(36)", True),
        "depth": ("SMALLINT", False),
        "template_id": ("VARCHAR(36)", True),
        "created_at": ("DATETIME", False),
    },
    "answers": {
        "id": ("VARCHAR(36)", False),
        "question_id": ("VARCHAR(36)", False),
        "text": ("TEXT", False),
        "score_correctness": ("SMALLINT", True),
        "score_depth": ("SMALLINT", True),
        "score_structure": ("SMALLINT", True),
        "score_expression": ("SMALLINT", True),
        "comment": ("TEXT", True),
        "evidence_json": ("TEXT", True),
        "created_at": ("DATETIME", False),
    },
    "interview_experiences": {
        "id": ("VARCHAR(36)", False),
        "point_id": ("VARCHAR(36)", True),
        "raw_text": ("TEXT", False),
        "dimension": ("VARCHAR(32)", False),
        "followup_template": ("TEXT", True),
        "tags_json": ("TEXT", True),
        "created_at": ("DATETIME", False),
    },
    "projects": {
        "id": ("VARCHAR(36)", False),
        "name": ("VARCHAR(128)", False),
        "fingerprint": ("VARCHAR(64)", False),
        "summary": ("TEXT", False),
        "evidence_json": ("TEXT", True),
        "created_at": ("DATETIME", False),
    },
    "resumes": {
        "id": ("VARCHAR(36)", False),
        "filename": ("VARCHAR(255)", False),
        "text": ("TEXT", False),
        "char_count": ("INTEGER", False),
        "created_at": ("DATETIME", False),
    },
}

# 迁移脚本实际创建的索引名，统一遵循 ORM 命名约定（ix_%(column_0_name)s）
EXPECTED_INDEXES = {
    "interview_sessions": {
        "ix_project_id": ["project_id"],
        "ix_status": ["status"],
    },
    "questions": {
        "ix_session_id": ["session_id"],
        "ix_parent_id": ["parent_id"],
    },
    "answers": {"ix_question_id": ["question_id"]},
    "interview_experiences": {"ix_point_id": ["point_id"]},
    "projects": {"ix_fingerprint": ["fingerprint"]},
    "resumes": {},
}


@dataclass
class MigrationDb:
    database: str
    dsn: str
    config: Config
    engine: Engine


@pytest.fixture(autouse=True)
def _clean_database():
    """覆盖 tests/service/conftest.py 的 autouse 清库。

    迁移用例使用自己的临时容器和库，不能依赖 db_engine（那会先按 ORM
    create_all 建表，并清空默认测试库），因此这里覆盖同名 autouse fixture。
    """
    yield


@pytest.fixture(scope="session")
def migration_mysql_server():
    """启动一个只给迁移测试使用的独立 MySQL 容器（root 账号可建库）。"""
    from testcontainers.mysql import MySqlContainer

    container = MySqlContainer(
        "mysql:8.0",
        username="root",
        password="test",
        dbname="migration_test",
    )
    container.start()
    host = container.get_container_host_ip()
    port = container.get_exposed_port(3306)
    admin_url = URL.create(
        "mysql+pymysql",
        username="root",
        password="test",
        host=host,
        port=port,
    )
    admin_engine = create_engine(
        admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True
    )
    try:
        yield SimpleNamespace(host=host, port=port, admin_engine=admin_engine)
    finally:
        admin_engine.dispose()
        container.stop()


@pytest.fixture
def migration_db(migration_mysql_server, monkeypatch):
    """每个用例创建独立库并把 Alembic 指向该库，结束后删除。"""
    from app.core.config import settings

    server = migration_mysql_server
    name = f"vi_mig_{uuid4().hex[:12]}"
    with server.admin_engine.connect() as conn:
        conn.execute(text(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4"))

    dsn_url = URL.create(
        "mysql+pymysql",
        username="root",
        password="test",
        host=server.host,
        port=server.port,
        database=name,
        query={"charset": "utf8mb4"},
    )
    dsn = dsn_url.render_as_string(hide_password=False)
    monkeypatch.setattr(settings, "mysql_dsn", dsn)

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    engine = create_engine(dsn_url, pool_pre_ping=True)
    try:
        yield MigrationDb(database=name, dsn=dsn, config=config, engine=engine)
    finally:
        engine.dispose()
        with server.admin_engine.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))


def _index_map(engine: Engine, table: str) -> dict[str, list[str]]:
    return {
        index["name"]: list(index["column_names"])
        for index in inspect(engine).get_indexes(table)
    }


def _column_map(engine: Engine, table: str) -> dict[str, dict]:
    return {column["name"]: column for column in inspect(engine).get_columns(table)}


def _version_rows(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(conn.execute(text("SELECT version_num FROM alembic_version")).scalars())


def test_upgrade_head_on_empty_database_succeeds_and_current_matches_head(
    migration_db,
):
    """空库执行 upgrade head，版本表与 alembic current 都指向 head。"""
    command.upgrade(migration_db.config, "head")

    script = ScriptDirectory.from_config(migration_db.config)
    head = script.get_current_head()
    assert head == HEAD_REVISION

    tables = set(inspect(migration_db.engine).get_table_names())
    assert tables == EXPECTED_TABLES | {"alembic_version"}
    assert _version_rows(migration_db.engine) == [head]

    # Config 默认 stdout 在导入时绑定到原始 sys.stdout，显式换到缓冲流
    # 才能读到 command.current 打印的当前版本。
    output = io.StringIO()
    migration_db.config.stdout = output
    command.current(migration_db.config)
    assert head in output.getvalue()


def test_migrated_schema_columns_types_and_nullability(migration_db):
    """升级后每张表的列、MySQL 类型、可空性与 created_at 默认值符合预期。"""
    command.upgrade(migration_db.config, "head")
    inspector = inspect(migration_db.engine)

    for table, expected in EXPECTED_COLUMNS.items():
        columns = _column_map(migration_db.engine, table)
        assert set(columns) == set(expected), f"{table} 列集合不一致"
        for name, (expected_type, expected_nullable) in expected.items():
            column = columns[name]
            assert str(column["type"]).upper() == expected_type, (
                f"{table}.{name} 类型为 {column['type']}，期望 {expected_type}"
            )
            assert column["nullable"] is expected_nullable, (
                f"{table}.{name} nullable={column['nullable']}，期望 {expected_nullable}"
            )

    # 各表 created_at 迁移脚本都声明了 server_default CURRENT_TIMESTAMP
    for table in EXPECTED_TABLES:
        created_at = _column_map(migration_db.engine, table)["created_at"]
        assert created_at["default"] is not None, f"{table}.created_at 缺少默认值"
        assert "CURRENT_TIMESTAMP" in str(created_at["default"]).upper()

    # inspector 只在断言里用到，这里显式确认它可用
    assert set(inspector.get_table_names()) == EXPECTED_TABLES | {"alembic_version"}


def test_migrated_schema_primary_keys_and_foreign_keys(migration_db):
    """主键命名和各外键（含 ON DELETE 行为）符合预期。"""
    command.upgrade(migration_db.config, "head")
    inspector = inspect(migration_db.engine)

    for table in EXPECTED_TABLES:
        pk = inspector.get_pk_constraint(table)
        assert pk["constrained_columns"] == ["id"]
        # MySQL 的 PRIMARY KEY 固定叫 PRIMARY，不保留迁移脚本里传的 name。
        assert pk["name"] in (None, f"pk_{table}")

    question_fks = inspector.get_foreign_keys("questions")
    assert len(question_fks) == 1
    question_fk = question_fks[0]
    assert question_fk["constrained_columns"] == ["session_id"]
    assert question_fk["referred_table"] == "interview_sessions"
    assert question_fk["referred_columns"] == ["id"]
    assert question_fk["name"] == "fk_questions_session_id_interview_sessions"
    assert question_fk["options"].get("ondelete", "").lower() == "cascade"

    answer_fks = inspector.get_foreign_keys("answers")
    assert len(answer_fks) == 1
    answer_fk = answer_fks[0]
    assert answer_fk["constrained_columns"] == ["question_id"]
    assert answer_fk["referred_table"] == "questions"
    assert answer_fk["referred_columns"] == ["id"]
    assert answer_fk["name"] == "fk_answers_question_id_questions"
    assert answer_fk["options"].get("ondelete", "").lower() == "cascade"

    # interview_sessions.project_id 与 questions.parent_id 按设计不建外键
    assert inspector.get_foreign_keys("interview_sessions") == []
    assert inspector.get_foreign_keys("resumes") == []


def test_migrated_schema_indexes_match_expected(migration_db):
    """各表索引名称和列与迁移脚本一致。"""
    command.upgrade(migration_db.config, "head")

    for table, expected in EXPECTED_INDEXES.items():
        assert _index_map(migration_db.engine, table) == expected, (
            f"{table} 索引不一致"
        )


def test_legacy_database_upgrade_preserves_data_and_adds_columns_and_resumes(
    migration_db,
):
    """旧版库（缺 project_id/state_json/resumes）升级到 head 后数据不丢。"""
    engine = migration_db.engine
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE interview_sessions (
                    id VARCHAR(36) NOT NULL,
                    position VARCHAR(64) NULL,
                    status VARCHAR(16) NOT NULL,
                    profile_json TEXT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (id),
                    KEY ix_interview_sessions_status (status)
                ) ENGINE=InnoDB
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE projects (
                    id VARCHAR(36) NOT NULL,
                    name VARCHAR(128) NOT NULL,
                    fingerprint VARCHAR(64) NOT NULL,
                    summary TEXT NOT NULL,
                    evidence_json TEXT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (id)
                ) ENGINE=InnoDB
                """
            )
        )
        conn.execute(
            text(
                "INSERT INTO interview_sessions "
                "(id, position, status, profile_json) "
                "VALUES (:id, :position, :status, :profile_json)"
            ),
            {
                "id": "legacy-session",
                "position": "后端工程师",
                "status": "active",
                "profile_json": '{"k":1}',
            },
        )
        conn.execute(
            text(
                "INSERT INTO projects (id, name, fingerprint, summary) "
                "VALUES ('legacy-project', '旧项目', 'fp-old', '旧摘要')"
            )
        )

    command.upgrade(migration_db.config, "head")

    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}
    assert _version_rows(engine) == [HEAD_REVISION]

    session_columns = _column_map(engine, "interview_sessions")
    assert "project_id" in session_columns
    assert "state_json" in session_columns
    assert _index_map(engine, "interview_sessions") == {
        "ix_project_id": ["project_id"],
        "ix_status": ["status"],
    }
    assert "resumes" in inspect(engine).get_table_names()

    with engine.connect() as conn:
        session_row = conn.execute(
            text(
                "SELECT id, position, status, profile_json, project_id, state_json "
                "FROM interview_sessions WHERE id = 'legacy-session'"
            )
        ).one()
        assert session_row.id == "legacy-session"
        assert session_row.position == "后端工程师"
        assert session_row.status == "active"
        assert session_row.profile_json == '{"k":1}'
        assert session_row.project_id is None
        assert session_row.state_json is None

        project_row = conn.execute(
            text("SELECT id, name, summary FROM projects WHERE id = 'legacy-project'")
        ).one()
        assert project_row.id == "legacy-project"
        assert project_row.name == "旧项目"
        assert project_row.summary == "旧摘要"


def test_existing_tables_columns_and_indexes_are_not_duplicated(migration_db):
    """已有表/列/旧索引名时，重跑完整升级不会重复建表、加列或留重复索引。"""
    engine = migration_db.engine
    # 先得到 0001 基线（含旧名字索引 ix_interview_sessions_project_id 与 resumes）
    command.upgrade(migration_db.config, "0001_schema_baseline")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id, name, fingerprint, summary) "
                "VALUES ('p1', '项目1', 'fp1', '摘要1')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO resumes (id, filename, text, char_count) "
                "VALUES ('r1', 'a.pdf', '简历正文', 4)"
            )
        )
        # 清掉版本记录，模拟 Alembic 接管前已存在这套表但尚未 stamp 的库
        conn.execute(text("DELETE FROM alembic_version"))

    before_columns = {
        table: sorted(_column_map(engine, table)) for table in EXPECTED_TABLES
    }

    command.upgrade(migration_db.config, "head")

    after_columns = {
        table: sorted(_column_map(engine, table)) for table in EXPECTED_TABLES
    }
    assert after_columns == before_columns
    assert _version_rows(engine) == [HEAD_REVISION]

    session_indexes = _index_map(engine, "interview_sessions")
    assert session_indexes == {
        "ix_project_id": ["project_id"],
        "ix_status": ["status"],
    }
    assert "ix_interview_sessions_project_id" not in session_indexes

    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT COUNT(*) FROM projects WHERE id = 'p1'")
        ).scalar_one() == 1
        assert conn.execute(
            text("SELECT COUNT(*) FROM resumes WHERE id = 'r1'")
        ).scalar_one() == 1


def test_existing_orm_named_schema_does_not_get_duplicate_project_id_index(
    migration_db,
):
    """create_all 建出的老库（索引名已是 ix_project_id）升级后只有一个 project_id 索引。

    0003 的注释说明老库可能由 create_all 建过部分表，只是缺 resumes；
    这类库里 project_id 索引已经叫 ix_project_id，升级不应再补出旧名索引。
    """
    from app.models.base import Base
    import app.models.interview  # noqa: F401 注册全部模型

    engine = migration_db.engine
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE resumes"))

    command.upgrade(migration_db.config, "head")

    assert "resumes" in inspect(engine).get_table_names()
    session_indexes = _index_map(engine, "interview_sessions")
    project_id_indexes = [
        name for name, columns in session_indexes.items() if columns == ["project_id"]
    ]
    assert project_id_indexes == ["ix_project_id"], (
        f"project_id 上存在重复或错误索引: {session_indexes}"
    )


def test_missing_resumes_table_is_created_by_0003_and_preserves_session_data(
    migration_db,
):
    """升级到 0002 后补建缺失的 resumes 表，同时保留已有会话数据。"""
    engine = migration_db.engine
    command.upgrade(migration_db.config, "0002_legacy_session_columns")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO interview_sessions (id, position, project_id, status, state_json) "
                "VALUES ('s-at-0002', '算法工程师', 'p-x', 'active', '{}')"
            )
        )
        conn.execute(text("DROP TABLE resumes"))

    assert "resumes" not in inspect(engine).get_table_names()

    command.upgrade(migration_db.config, "head")

    assert "resumes" in inspect(engine).get_table_names()
    resume_columns = _column_map(engine, "resumes")
    assert set(resume_columns) == set(EXPECTED_COLUMNS["resumes"])
    resume_pk = inspect(engine).get_pk_constraint("resumes")
    assert resume_pk["constrained_columns"] == ["id"]
    assert resume_pk["name"] in (None, "pk_resumes")
    assert _index_map(engine, "interview_sessions") == {
        "ix_project_id": ["project_id"],
        "ix_status": ["status"],
    }

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT position, project_id, state_json FROM interview_sessions "
                "WHERE id = 's-at-0002'"
            )
        ).one()
        assert row.position == "算法工程师"
        assert row.project_id == "p-x"
        assert row.state_json == "{}"


def test_historical_documents_table_is_preserved(migration_db):
    """历史 documents 表及其数据不会被迁移删除。"""
    engine = migration_db.engine
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE documents (
                    id VARCHAR(36) NOT NULL,
                    content TEXT NULL,
                    PRIMARY KEY (id)
                ) ENGINE=InnoDB
                """
            )
        )
        conn.execute(
            text(
                "INSERT INTO documents (id, content) "
                "VALUES ('doc-1', '历史知识库文档')"
            )
        )

    command.upgrade(migration_db.config, "head")
    command.upgrade(migration_db.config, "head")

    assert "documents" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        content = conn.execute(
            text("SELECT content FROM documents WHERE id = 'doc-1'")
        ).scalar_one()
    assert content == "历史知识库文档"


def test_repeated_upgrade_keeps_schema_and_data_unchanged(migration_db):
    """重复执行 alembic upgrade head 保持幂等。"""
    engine = migration_db.engine
    command.upgrade(migration_db.config, "head")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO resumes (id, filename, text, char_count) "
                "VALUES ('r-idem', 'resume.txt', '正文', 2)"
            )
        )

    before = {
        table: (
            sorted(_column_map(engine, table)),
            _index_map(engine, table),
        )
        for table in EXPECTED_TABLES
    }

    command.upgrade(migration_db.config, "head")

    after = {
        table: (
            sorted(_column_map(engine, table)),
            _index_map(engine, table),
        )
        for table in EXPECTED_TABLES
    }
    assert after == before
    assert _version_rows(engine) == [HEAD_REVISION]
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT filename FROM resumes WHERE id = 'r-idem'")
        ).scalar_one() == "resume.txt"


def test_downgrade_0003_reverts_index_name_and_preserves_resumes_data(migration_db):
    """0003 downgrade 只把索引名改回旧名，保留 resumes 表与数据。"""
    engine = migration_db.engine
    command.upgrade(migration_db.config, "head")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO resumes (id, filename, text, char_count) "
                "VALUES ('r-keep', 'keep.pdf', '保留简历', 4)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO interview_sessions (id, position, project_id, status) "
                "VALUES ('s-keep', '后端', 'p-keep', 'active')"
            )
        )

    command.downgrade(migration_db.config, "0002_legacy_session_columns")

    assert _version_rows(engine) == ["0002_legacy_session_columns"]
    assert "resumes" in inspect(engine).get_table_names()
    assert _index_map(engine, "interview_sessions") == {
        "ix_interview_sessions_project_id": ["project_id"],
        "ix_status": ["status"],
    }
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT filename FROM resumes WHERE id = 'r-keep'")
        ).scalar_one() == "keep.pdf"
        assert conn.execute(
            text(
                "SELECT project_id FROM interview_sessions WHERE id = 's-keep'"
            )
        ).scalar_one() == "p-keep"

    # 再次升级恢复新索引名且不丢数据
    command.upgrade(migration_db.config, "head")
    assert _version_rows(engine) == [HEAD_REVISION]
    assert _index_map(engine, "interview_sessions") == {
        "ix_project_id": ["project_id"],
        "ix_status": ["status"],
    }
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT filename FROM resumes WHERE id = 'r-keep'")
        ).scalar_one() == "keep.pdf"


def test_downgrade_0002_is_noop_preserving_columns_indexes_and_data(migration_db):
    """0002 downgrade 是空操作：列、索引和数据都保留。"""
    engine = migration_db.engine
    command.upgrade(migration_db.config, "0002_legacy_session_columns")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO interview_sessions "
                "(id, position, project_id, status, state_json) "
                "VALUES (:id, :position, :project_id, :status, :state_json)"
            ),
            {
                "id": "s-0002",
                "position": "后端",
                "project_id": "p-0002",
                "status": "active",
                "state_json": '{"cursor":0}',
            },
        )
        conn.execute(
            text(
                "INSERT INTO resumes (id, filename, text, char_count) "
                "VALUES ('r-0002', 'f.pdf', '正文', 2)"
            )
        )

    command.downgrade(migration_db.config, "0001_schema_baseline")

    assert _version_rows(engine) == ["0001_schema_baseline"]
    session_columns = _column_map(engine, "interview_sessions")
    assert "project_id" in session_columns
    assert "state_json" in session_columns
    assert _index_map(engine, "interview_sessions") == {
        "ix_interview_sessions_project_id": ["project_id"],
        "ix_status": ["status"],
    }
    assert "resumes" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT project_id, state_json FROM interview_sessions "
                "WHERE id = 's-0002'"
            )
        ).one()
        assert row.project_id == "p-0002"
        assert row.state_json == '{"cursor":0}'
        assert conn.execute(
            text("SELECT filename FROM resumes WHERE id = 'r-0002'")
        ).scalar_one() == "f.pdf"


def test_downgrade_0001_is_noop_preserving_tables_and_data(migration_db):
    """0001 downgrade 是空操作：baseline 表结构和数据不被删除。"""
    engine = migration_db.engine
    command.upgrade(migration_db.config, "0001_schema_baseline")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id, name, fingerprint, summary) "
                "VALUES ('p-base', '基线项目', 'fp-base', '摘要')"
            )
        )

    command.downgrade(migration_db.config, "base")

    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT name FROM projects WHERE id = 'p-base'")
        ).scalar_one() == "基线项目"
    assert _version_rows(engine) == []


def test_orm_metadata_has_no_unexpected_diff_with_migrated_schema(
    migration_db,
):
    """ORM 模型与迁移后的库结构没有意外差异，历史 documents 表被忽略。"""
    engine = migration_db.engine
    command.upgrade(migration_db.config, "head")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE documents (id VARCHAR(36) NOT NULL PRIMARY KEY, content TEXT) "
                "ENGINE=InnoDB"
            )
        )

    # command.check 走 migrations/env.py 的 include_object，documents 属于
    # 数据库独有反射表，应被忽略；若 ORM 与迁移结构不一致会抛
    # AutogenerateDiffsDetected。
    output = io.StringIO()
    migration_db.config.stdout = output
    command.check(migration_db.config)
    assert "No new upgrade operations detected." in output.getvalue()
