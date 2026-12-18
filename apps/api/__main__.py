import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import uvicorn
from sqlalchemy.dialects.postgresql import insert

from .catalog import PROJECTS
from .database import HOME, PROFILE, engine_for, progress, upgrade
from .main import create_app


def start_db():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    secret = HOME / "pg-password"
    if not secret.exists():
        with open(secret, "x", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(secrets.token_hex(32))
    subprocess.run(["docker", "compose", "up", "-d", "--wait", "db"], check=True,
                   env={**os.environ, "POSTGRES_PASSWORD": secret.read_text().strip()})


def import_records(engine, path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        rows = old.execute("SELECT project,question,correct,star FROM progress").fetchall()
    count = 0
    with engine.begin() as conn:
        for pid, qid, correct, star in rows:
            if (qid not in PROJECTS.get(pid, {}).get("questions", {})
                    or correct not in (None, 0, 1) or star not in (0, 1)):
                raise ValueError("旧进度与演示题库不符，已回滚")
            stmt = insert(progress).values(
                profile=PROFILE, project=pid, question=qid,
                correct=None if correct is None else bool(correct), star=bool(star))
            inserted = conn.scalar(stmt.on_conflict_do_nothing().returning(progress.c.question))
            count += int(inserted is not None)
    return count


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if action not in {"db", "upgrade", "import", "serve"} or len(sys.argv) > 2:
        raise SystemExit("Expected db, upgrade, import or serve")
    if action == "db":
        start_db()
        return
    engine = engine_for()
    try:
        upgrade(engine)
        if action == "import":
            print("Imported:", import_records(engine, HOME / "demo-v1.sqlite"))
        elif action == "serve":
            uvicorn.run(create_app(engine), host="127.0.0.1", port=8787)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
