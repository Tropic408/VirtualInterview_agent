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
    if "ix_interview_sessions_project_id" in indexes and "ix_project_id" not in indexes:
        op.drop_index("ix_interview_sessions_project_id", table_name="interview_sessions")
        op.create_index("ix_project_id", "interview_sessions", ["project_id"])


def downgrade() -> None:
    # 只回滚索引名；resumes 里可能有用户上传的简历原文，保留数据，不做破坏性回滚。
    indexes = {index["name"] for index in inspect(op.get_bind()).get_indexes("interview_sessions")}
    if "ix_project_id" in indexes and "ix_interview_sessions_project_id" not in indexes:
        op.drop_index("ix_project_id", table_name="interview_sessions")
        op.create_index("ix_interview_sessions_project_id", "interview_sessions", ["project_id"])
