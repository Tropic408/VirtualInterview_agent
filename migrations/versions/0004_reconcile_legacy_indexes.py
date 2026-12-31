"""Reconcile legacy index names for databases already stamped at old head 0003.

Revision ID: 0004_reconcile_legacy_indexes
Revises: 0003_resumes_and_index_name

Revision chain (old released head was 0003):
    0001_schema_baseline -> 0002_legacy_session_columns
    -> 0003_resumes_and_index_name -> 0004_reconcile_legacy_indexes

The old published 0003 head only renamed interview_sessions.project_id, so
databases already stamped at 0003 can still contain:
- the 6 legacy long index names (12 autogenerate diffs: 6 remove_index +
  6 add_index);
- both ix_project_id and ix_interview_sessions_project_id when an old
  create_all database ran the old 0002, leaving a duplicate project_id index.

0004 performs the same FK-safe, idempotent index reconciliation as 0003 so
`alembic upgrade head` on those databases really executes the repair. Fresh
databases that already ran the fixed 0003 are a no-op here.

Downgrade returns to the state promised by 0003: canonical ORM index names.
The legacy long names are pre-0002 compatibility artifacts, so they are not
reintroduced on rollback; this keeps 0004's downgrade symmetric with the
canonical state after 0003 (0002 downgrade itself is a no-op).
"""
from alembic import op
from sqlalchemy import inspect

revision = "0004_reconcile_legacy_indexes"
down_revision = "0003_resumes_and_index_name"
branch_labels = None
depends_on = None

# 与 0003 相同的 7 组旧名 -> ORM 规范名映射：
# (旧名, 新名, 列名)。先建新名再删旧名，保证外键支撑索引不断档。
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


def _reconcile_index_names(bind) -> None:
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
                op.create_index(new_name, table, [column])
                indexes.add(new_name)


def upgrade() -> None:
    _reconcile_index_names(op.get_bind())


def downgrade() -> None:
    # 0004 只把已 stamp 0003 的旧库修复到 0003 约定的 ORM 规范索引名；
    # 降级回到 0003 之后的状态即保持该规范状态（不再恢复 0002 以前的旧长名）。
    _reconcile_index_names(op.get_bind())
