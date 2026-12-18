import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.create_table(
        "user_projects",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_user_projects_user_id", "user_projects", ["user_id"])

    op.create_table(
        "source_passages",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("user_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chapter_title", sa.String(120), nullable=False),
        sa.Column("location", sa.String(200), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("has_conflict", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("conflict_note", sa.String(500), nullable=False, server_default=""),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_source_passages_user_project", "source_passages", ["user_id", "project_id"])

    op.create_table(
        "review_questions",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("user_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("passage_id", sa.String(40), sa.ForeignKey("source_passages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chapter_title", sa.String(120), nullable=False),
        sa.Column("keypoint_title", sa.String(120), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False, server_default=""),
        sa.Column("start_offset", sa.Integer, nullable=False),
        sa.Column("end_offset", sa.Integer, nullable=False),
        sa.Column("before_text", sa.Text, nullable=False),
        sa.Column("answer_text", sa.Text, nullable=False),
        sa.Column("after_text", sa.Text, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("review_note", sa.String(500), nullable=False, server_default=""),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_review_questions_user_project", "review_questions", ["user_id", "project_id"])
    op.create_index("ix_review_questions_passage", "review_questions", ["passage_id"])

    op.create_table(
        "review_audit_logs",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("question_id", sa.String(40), sa.ForeignKey("review_questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("from_status", sa.String(32), nullable=False),
        sa.Column("to_status", sa.String(32), nullable=False),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_review_audit_logs_question", "review_audit_logs", ["question_id"])


def downgrade():
    op.drop_index("ix_review_audit_logs_question", table_name="review_audit_logs")
    op.drop_table("review_audit_logs")
    op.drop_index("ix_review_questions_passage", table_name="review_questions")
    op.drop_index("ix_review_questions_user_project", table_name="review_questions")
    op.drop_table("review_questions")
    op.drop_index("ix_source_passages_user_project", table_name="source_passages")
    op.drop_table("source_passages")
    op.drop_index("ix_user_projects_user_id", table_name="user_projects")
    op.drop_table("user_projects")
