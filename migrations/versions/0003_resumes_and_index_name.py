"""Add the resumes table and align legacy index names with ORM conventions.

Revision ID: 0003_resumes_and_index_name
Revises: 0002_legacy_session_columns

Revision chain (old released head was 0003):
    0001_schema_baseline -> 0002_legacy_session_columns
    -> 0003_resumes_and_index_name -> 0004_reconcile_legacy_indexes

0003 keeps the compatibility logic for databases upgrading from 0002:
- create the missing resumes table;
- rename legacy long index names to the ORM naming convention
  (app/models/base.py: ix_%(column_0_name)s).

Index migration is FK-safe: MySQL refuses to drop an index that is needed by a
foreign key (error 1553), so whenever an old index has to be replaced we first
make sure the new-named index exists, and only then drop the old one. If either
name is missing we also recreate the required new-named index, so re-running
after a partially failed migration repairs the index instead of skipping it.

The repair revision for databases that already stamped the old 0003 head lives
in 0004_reconcile_legacy_indexes.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0003_resumes_and_index_name"
down_revision = "0002_legacy_session_columns"
branch_labels = None
depends_on = None

# 老库里手写的长索引名 -> ORM 命名约定（app/models/base.py: ix_%(column_0_name)s）。
# 每组为 (旧名, 新名, 列名)；旧名与新名同时存在时删旧留新，避免同列重复索引。
LEGACY_INDEX_ALIGNMENTS = {
    "interview_sessions": [
        ("ix_interview_sessions_project_id", "ix_project_id", "project_id"),
        ("ix_interview_sessions_status", "ix_status", "status"),
    ],
    "questions": [
        ("ix_questions_session_id", "ix_session_id", "session_id"),
        ("ix_questions_parent_id", "ix_parent_id", "parent_id"),
    ],
    "answers": [
        ("ix_answers_question_id", "ix_question_id", "question_id"),
    ],
    "interview_experiences": [
        ("ix_interview_experiences_point_id", "ix_point_id", "point_id"),
    ],
    "projects": [
        ("ix_projects_fingerprint", "ix_fingerprint", "fingerprint"),
    ],
}


def align_legacy_index_names(bind) -> None:
    """Ensure every required ORM-named index exists and drop legacy duplicates.

    Ordering is create-before-drop so indexes backing foreign keys (for example
    questions.session_id and answers.question_id) always keep a supporting
    index while the old name is removed. Every branch is idempotent and also
    repairs a missing required index when both names are absent.
    """
    existing_tables = set(inspect(bind).get_table_names())
    for table, alignments in LEGACY_INDEX_ALIGNMENTS.items():
        if table not in existing_tables:
            continue
        indexes = {index["name"] for index in inspect(bind).get_indexes(table)}
        for old_name, new_name, column in alignments:
            if old_name in indexes:
                if new_name not in indexes:
                    op.create_index(new_name, table, [column])
                    indexes.add(new_name)
                op.drop_index(old_name, table_name=table)
                indexes.remove(old_name)
            elif new_name not in indexes:
                # 旧名和新名都缺失（例如上次迁移中断后重试）也要补齐必要索引。
                op.create_index(new_name, table, [column])
                indexes.add(new_name)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    # resumes 是后加的表：老库由 create_all 建过一部分表，但没建这一张，
    # 导致 POST /api/resume 直接 500（Table 'rag_db.resumes' doesn't exist）。
    if "resumes" not in inspector.get_table_names():
        op.create_table(
            "resumes",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("filename", sa.String(255), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("char_count", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id", name="pk_resumes"),
        )

    # 老库的 project_id 索引叫 ix_interview_sessions_project_id（migrate_m1.py 建的），
    # 其余 6 组也有手写长索引名；统一改成 ORM 命名约定，避免 autogenerate 假差异。
    align_legacy_index_names(bind)


def downgrade() -> None:
    # 只回滚 project_id 索引名；resumes 里可能有用户上传的简历原文，保留数据。
    # 6 组旧长索引名属于升级时的一次性兼容归一化，降级后保持 ORM 规范名，
    # 与 0004 的降级目标（回到 0003 之后的规范状态）一致。
    indexes = {index["name"] for index in inspect(op.get_bind()).get_indexes("interview_sessions")}
    if "ix_interview_sessions_project_id" not in indexes:
        op.create_index("ix_interview_sessions_project_id", "interview_sessions", ["project_id"])
        indexes.add("ix_interview_sessions_project_id")
    if "ix_project_id" in indexes:
        # 两个名字同时存在时与 upgrade 对应反转：建好旧名后删新名、保留旧名。
        op.drop_index("ix_project_id", table_name="interview_sessions")
