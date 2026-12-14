"""Create the initial schema, leaving pre-existing tables in place.

Revision ID: 0001_schema_baseline
Revises:
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0001_schema_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep this schema snapshot explicit. Do not derive it from live ORM
    # metadata because future model changes must arrive through new revisions.
    existing = set(inspect(op.get_bind()).get_table_names())

    if "interview_sessions" not in existing:
        op.create_table(
            "interview_sessions",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("position", sa.String(64), nullable=True),
            sa.Column("project_id", sa.String(36), nullable=True),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("profile_json", sa.Text(), nullable=True),
            sa.Column("state_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.PrimaryKeyConstraint("id", name="pk_interview_sessions"),
        )
        op.create_index("ix_interview_sessions_project_id", "interview_sessions", ["project_id"])
        op.create_index("ix_interview_sessions_status", "interview_sessions", ["status"])

    if "questions" not in existing:
        op.create_table(
            "questions",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("session_id", sa.String(36), nullable=False),
            sa.Column("seq", sa.SmallInteger(), nullable=False),
            sa.Column("dimension", sa.String(16), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("source", sa.String(24), nullable=False),
            sa.Column("parent_id", sa.String(36), nullable=True),
            sa.Column("depth", sa.SmallInteger(), nullable=False),
            sa.Column("template_id", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], name="fk_questions_session_id_interview_sessions", ondelete="cascade"),
            sa.PrimaryKeyConstraint("id", name="pk_questions"),
        )
        op.create_index("ix_questions_session_id", "questions", ["session_id"])
        op.create_index("ix_questions_parent_id", "questions", ["parent_id"])

    if "answers" not in existing:
        op.create_table(
            "answers",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("question_id", sa.String(36), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("score_correctness", sa.SmallInteger(), nullable=True),
            sa.Column("score_depth", sa.SmallInteger(), nullable=True),
            sa.Column("score_structure", sa.SmallInteger(), nullable=True),
            sa.Column("score_expression", sa.SmallInteger(), nullable=True),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("evidence_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.ForeignKeyConstraint(["question_id"], ["questions.id"], name="fk_answers_question_id_questions", ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id", name="pk_answers"),
        )
        op.create_index("ix_answers_question_id", "answers", ["question_id"])

    if "interview_experiences" not in existing:
        op.create_table(
            "interview_experiences",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("point_id", sa.String(36), nullable=True),
            sa.Column("raw_text", sa.Text(), nullable=False),
            sa.Column("dimension", sa.String(32), nullable=False),
            sa.Column("followup_template", sa.Text(), nullable=True),
            sa.Column("tags_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.PrimaryKeyConstraint("id", name="pk_interview_experiences"),
        )
        op.create_index("ix_interview_experiences_point_id", "interview_experiences", ["point_id"])

    if "projects" not in existing:
        op.create_table(
            "projects",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("name", sa.String(128), nullable=False),
            sa.Column("fingerprint", sa.String(64), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("evidence_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.PrimaryKeyConstraint("id", name="pk_projects"),
        )
        op.create_index("ix_projects_fingerprint", "projects", ["fingerprint"])

    if "resumes" not in existing:
        op.create_table(
            "resumes",
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("filename", sa.String(255), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("char_count", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.PrimaryKeyConstraint("id", name="pk_resumes"),
        )


def downgrade() -> None:
    # A baseline downgrade must not drop application data. Roll back future
    # additive revisions individually and keep the baseline stamped.
    pass
