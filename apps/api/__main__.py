import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import sqlalchemy as sa
import uvicorn
from sqlalchemy.dialects.postgresql import insert

from .auth import normalize_username, now_utc
from .catalog import PROJECTS
from .database import HOME, PROFILE, engine_for, progress, upgrade, user_progress, users
from .main import create_app


def start_db():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    secret = HOME / "pg-password"
    if not secret.exists():
        with open(secret, "x", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(secrets.token_hex(32))
    subprocess.run(["docker", "compose", "up", "-d", "--wait", "db"], check=True,
                   env={**os.environ, "POSTGRES_PASSWORD": secret.read_text().strip()})


def import_records(engine, path: Path, user_id: str | None = None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        rows = old.execute("SELECT project,question,correct,star FROM progress").fetchall()
    count = 0
    now = now_utc()
    with engine.begin() as conn:
        for pid, qid, correct, star in rows:
            q = PROJECTS.get(pid, {}).get("questions", {}).get(qid)
            if q is None or correct not in (None, 0, 1) or star not in (0, 1):
                raise ValueError("旧进度与演示题库不符，已回滚")
            if user_id is not None:
                stmt = insert(user_progress).values(
                    user_id=user_id,
                    project_id=pid,
                    question_id=qid,
                    question_stable_id=q["stableId"],
                    question_version=q["version"],
                    correct=None if correct is None else bool(correct),
                    star=bool(star),
                    updated_at=now,
                )
                inserted = conn.scalar(stmt.on_conflict_do_nothing().returning(user_progress.c.question_id))
            else:
                stmt = insert(progress).values(
                    profile=PROFILE,
                    project=pid,
                    question=qid,
                    correct=None if correct is None else bool(correct),
                    star=bool(star),
                )
                inserted = conn.scalar(stmt.on_conflict_do_nothing().returning(progress.c.question))
            count += int(inserted is not None)
    return count


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if action not in {"db", "upgrade", "import", "serve"}:
        raise SystemExit("Expected db, upgrade, import [username] or serve")
    if action != "import" and len(sys.argv) > 2:
        raise SystemExit("Expected db, upgrade, import [username] or serve")
    if action == "import" and len(sys.argv) > 3:
        raise SystemExit("Expected import [username]")
    target_username = None
    if action == "import" and len(sys.argv) == 3:
        try:
            target_username = normalize_username(sys.argv[2])
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    if action == "db":
        start_db()
        return
    engine = engine_for()
    try:
        upgrade(engine)
        if action == "import":
            user_id = None
            if target_username is not None:
                with engine.connect() as conn:
                    user_id = conn.scalar(sa.select(users.c.id).where(users.c.username == target_username))
                if user_id is None:
                    raise SystemExit(f"用户不存在: {target_username}")
            print("Imported:", import_records(engine, HOME / "demo-v1.sqlite", user_id=user_id))
        elif action == "serve":
            uvicorn.run(create_app(engine), host="127.0.0.1", port=8787)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
