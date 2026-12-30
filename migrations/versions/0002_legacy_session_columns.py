"""Add session fields introduced before Alembic was adopted.

Revision ID: 0002_legacy_session_columns
Revises: 0001_schema_baseline
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_legacy_session_columns"
down_revision = "0001_schema_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if "interview_sessions" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("interview_sessions")}
    if "project_id" not in columns:
        op.add_column("interview_sessions", sa.Column("project_id", sa.String(36), nullable=True))

    # Refresh inspector data after DDL for servers that cache reflection results.
    inspector = inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("interview_sessions")}
    if "state_json" not in columns:
        op.add_column("interview_sessions", sa.Column("state_json", sa.Text(), nullable=True))

    indexes = {index["name"] for index in inspect(bind).get_indexes("interview_sessions")}
    # project_id 上只应保留一个索引：无论旧名还是 ORM 命名约定名已存在，
    # 都不再补建旧名索引，避免同一列出现重复索引。
    if (
        "ix_project_id" not in indexes
        and "ix_interview_sessions_project_id" not in indexes
    ):
        op.create_index("ix_interview_sessions_project_id", "interview_sessions", ["project_id"])


def downgrade() -> None:
    # These columns may already have been used by the running application.
    # Preserve data during normal rollback. An explicit destructive rollback
    # should be performed only after a database backup and manual review.
    pass
