import os
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parent
HOME = Path.home() / ".zhijing"
metadata = sa.MetaData()
progress = sa.Table(
    "progress", metadata,
    sa.Column("profile", sa.String, primary_key=True),
    sa.Column("project", sa.String, primary_key=True),
    sa.Column("question", sa.String, primary_key=True),
    sa.Column("correct", sa.Boolean),
    sa.Column("star", sa.Boolean, nullable=False, server_default=sa.false()),
)
users = sa.Table(
    "users", metadata,
    sa.Column("id", sa.String(40), primary_key=True),
    sa.Column("username", sa.String(64), unique=True, nullable=False),
    sa.Column("display_name", sa.String(64), nullable=False),
    sa.Column("password_hash", sa.String(256), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
sessions = sa.Table(
    "sessions", metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
)
user_progress = sa.Table(
    "user_progress", metadata,
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("project_stable_id", sa.String(64), primary_key=True),
    sa.Column("question_stable_id", sa.String(64), primary_key=True),
    sa.Column("question_version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("correct", sa.Boolean),
    sa.Column("star", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
legacy_claims = sa.Table(
    "legacy_claims", metadata,
    sa.Column("profile", sa.String(64), primary_key=True),
    sa.Column("claimed_by_user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
user_projects = sa.Table(
    "user_projects", metadata,
    sa.Column("archived", sa.Boolean, nullable=False, server_default="false"),
    sa.Column("id", sa.String(40), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("title", sa.String(120), nullable=False),
    sa.Column("description", sa.String(500), nullable=False, server_default=""),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
source_documents = sa.Table(
    "source_documents", metadata,
    sa.Column("id", sa.String(40), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("project_id", sa.String(40), sa.ForeignKey("user_projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("filename", sa.String(200), nullable=False),
    sa.Column("file_ext", sa.String(16), nullable=False),
    sa.Column("file_hash", sa.String(64), nullable=False),
    sa.Column("byte_size", sa.Integer, nullable=False),
    sa.Column("storage_relpath", sa.String(256), nullable=False),
    sa.Column("parser_version", sa.String(32), nullable=False, server_default="local-v1"),
    sa.Column("parse_status", sa.String(24), nullable=False),
    sa.Column("parse_error", sa.String(500), nullable=False, server_default=""),
    sa.Column("passage_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.UniqueConstraint("user_id", "project_id", "file_hash", name="uq_source_documents_project_hash"),
)
source_passages = sa.Table(
    "source_passages", metadata,
    sa.Column("id", sa.String(40), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("project_id", sa.String(40), sa.ForeignKey("user_projects.id", ondelete="CASCADE"), nullable=False),
    sa.Column("document_id", sa.String(40), sa.ForeignKey("source_documents.id", ondelete="CASCADE")),
    sa.Column("chapter_title", sa.String(120), nullable=False),
    sa.Column("location", sa.String(200), nullable=False),
    sa.Column("content", sa.Text, nullable=False),
    sa.Column("source_hash", sa.String(64), nullable=False),
    sa.Column("has_conflict", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("conflict_note", sa.String(500), nullable=False, server_default=""),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
review_questions = sa.Table(
    "review_questions", metadata,
    sa.Column("kind", sa.Text, nullable=False, server_default="cloze"),
    sa.Column("verdict", sa.JSON),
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
review_audit_logs = sa.Table(
    "review_audit_logs", metadata,
    sa.Column("id", sa.String(40), primary_key=True),
    sa.Column("question_id", sa.String(40), sa.ForeignKey("review_questions.id", ondelete="CASCADE"), nullable=False),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("action", sa.String(32), nullable=False),
    sa.Column("from_status", sa.String(32), nullable=False),
    sa.Column("to_status", sa.String(32), nullable=False),
    sa.Column("note", sa.String(500), nullable=False, server_default=""),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
PROFILE = "demo-v1"


def engine_for(schema=None):
    url = os.getenv("DATABASE_URL")
    if not url:
        password = (HOME / "pg-password").read_text().strip()
        url = sa.URL.create("postgresql+psycopg", username="zhijing", password=password,
                            host="127.0.0.1", port=55432, database="zhijing")
    options = {"options": f"-csearch_path={schema}"} if schema else {}
    return sa.create_engine(url, pool_pre_ping=True, connect_args=options)


def upgrade(engine):
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
