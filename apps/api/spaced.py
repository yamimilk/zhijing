"""Compute review state from graded attempts without a second mutable progress record."""
from datetime import timedelta, timezone

from fastapi import Depends, Query

from .auth import now_utc
from .learning import sql

BEIJING = timezone(timedelta(hours=8))
INTERVALS = (0, 1, 3, 7, 14, 30)

# Submission id is the tiebreaker and ordering key used by the history endpoint.
# A rank of N for the most recent error means N-1 correct answers followed it.
SCHEDULE = """
    WITH ranked AS (
        SELECT qid, version, correct, at,
            row_number() OVER recent AS position,
            first_value(at) OVER recent AS latest
        FROM attempts WHERE uid=:uid AND pid=:pid
        WINDOW recent AS (PARTITION BY qid,version ORDER BY id DESC)
    ), mistakes AS (
        SELECT qid, version, at, latest, position-1 AS streak,
            count(*) OVER (PARTITION BY qid, version) AS wrong_count
        FROM ranked WHERE NOT correct
    )
    SELECT DISTINCT ON (qid, version) * FROM mistakes ORDER BY qid, version, streak
"""

ERRORS = """
    SELECT id,qid,version,title,submitted,at,mode,seconds FROM attempts
    WHERE uid=:uid AND pid=:pid AND NOT correct
    ORDER BY id DESC LIMIT :limit OFFSET :offset
"""


def install(app, engine, require_user, resolve):
    @app.get("/api/projects/{pid}/spaced")
    def spaced(pid: str, limit: int = Query(20, ge=1, le=100),
               offset: int = Query(0, ge=0, le=2**31-1), user=Depends(require_user)):
        uid = user["id"]
        project = resolve(uid, pid)
        active = {(q["stableId"], q["version"]): key for key, q in project["questions"].items()}
        today = now_utc().astimezone(BEIJING).date()
        items = []
        total = 0
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c:
            for row in sql(c, SCHEDULE, uid=uid, pid=pid):
                total += row.wrong_count
                key = active.get((row.qid, row.version))
                if key is None:
                    continue
                interval = INTERVALS[min(row.streak, len(INTERVALS)-1)]
                due = row.latest.astimezone(BEIJING).date() + timedelta(days=interval)
                items.append(dict(id=key, version=row.version, wrongCount=row.wrong_count,
                                  streak=row.streak, lastWrongAt=row.at, lastAt=row.latest,
                                  dueDate=due, due=due <= today, intervalDays=interval))
            errors = [dict(id=str(row.id), questionId=active.get((row.qid, row.version)),
                           version=row.version, title="演示题" if project["isDemo"] else row.title,
                           submitted=row.submitted, at=row.at, mode=row.mode, seconds=row.seconds)
                      for row in sql(c, ERRORS, uid=uid, pid=pid, limit=limit, offset=offset)]
        items.sort(key=lambda x: (x["dueDate"], x["lastAt"], x["id"]))
        return dict(today=today, dueIds=[item["id"] for item in items if item["due"]],
                    items=items, totalErrors=total, errors=errors)
