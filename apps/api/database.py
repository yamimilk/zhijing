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
