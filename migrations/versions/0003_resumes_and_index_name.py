"""Add the resumes table and align the session project_id index name.

Revision ID: 0003_resumes_and_index_name
Revises: 0002_legacy_session_columns
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0003_resumes_and_index_name"
down_revision = "0002_legacy_session_columns"
branch_labels = None
depends_on = None

# 老库里手写的长索引名 -> ORM 命名约定（app/models/base.py: ix_%(column_0_name)s）。
# 升级时统一改名，旧名与新名同时存在时删旧留新，避免同列重复索引。
LEGACY_INDEX_RENAMES = {
    "interview_sessions": {
        "ix_interview_sessions_status": ("ix_status", "status"),
    },
    "questions": {
        "ix_questions_session_id": ("ix_session_id", "session_id"),
        "ix_questions_parent_id": ("ix_parent_id", "parent_id"),
    },
    "answers": {
        "ix_answers_question_id": ("ix_question_id", "question_id"),
    },
    "interview_experiences": {
        "ix_interview_experiences_point_id": ("ix_point_id", "point_id"),
    },
    "projects": {
        "ix_projects_fingerprint": ("ix_fingerprint", "fingerprint"),
    },
}


def _align_legacy_index_names(bind) -> None:
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())
    for table, renames in LEGACY_INDEX_RENAMES.items():
        if table not in existing_tables:
            continue
        indexes = {index["name"] for index in inspect(bind).get_indexes(table)}
        for old_name, (new_name, column) in renames.items():
            if old_name in indexes and new_name in indexes:
                op.drop_index(old_name, table_name=table)
            elif old_name in indexes:
                op.drop_index(old_name, table_name=table)
                op.create_index(new_name, table, [column])
            elif new_name not in indexes:
                op.create_index(new_name, table, [column])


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
    # 而模型命名约定生成 ix_project_id；不统一的话每次 autogenerate 都会报一次假差异。
    indexes = {index["name"] for index in inspect(bind).get_indexes("interview_sessions")}
    if "ix_interview_sessions_project_id" in indexes:
        # 两个名字同时存在时说明历史上重复建过索引，删旧名、保留 ix_project_id。
        op.drop_index("ix_interview_sessions_project_id", table_name="interview_sessions")
        if "ix_project_id" not in indexes:
            op.create_index("ix_project_id", "interview_sessions", ["project_id"])

    # 其余 6 组索引同样对齐 ORM 命名约定，兼容已有老库直接升级。
    _align_legacy_index_names(bind)


def downgrade() -> None:
    # 只回滚索引名；resumes 里可能有用户上传的简历原文，保留数据，不做破坏性回滚。
    indexes = {index["name"] for index in inspect(op.get_bind()).get_indexes("interview_sessions")}
    if "ix_project_id" in indexes:
        # 两个名字同时存在时与 upgrade 对应反转：删新名、保留旧名。
        op.drop_index("ix_project_id", table_name="interview_sessions")
        if "ix_interview_sessions_project_id" not in indexes:
            op.create_index("ix_interview_sessions_project_id", "interview_sessions", ["project_id"])
