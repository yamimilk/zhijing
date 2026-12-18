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
