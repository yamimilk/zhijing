"""Server-authoritative timed sessions and per-user practice history."""
import json
import random
from datetime import timedelta
from uuid import uuid4

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, StrictStr, StrictInt

from .auth import now_utc
from .formats import grade
from .learning import require, sql


class Plan(BaseModel):
    mode: StrictStr
    count: StrictInt = Field(ge=1, le=100)
    minutes: StrictInt = Field(default=30, ge=1, le=180)
    chapterIds: list[StrictStr] = Field(default_factory=list, max_length=500)
    kinds: list[StrictStr] = Field(default_factory=list, max_length=6)


class Sheet(BaseModel):
    answers: dict[StrictStr, StrictStr] = Field(max_length=100)


def record(c, uid, pid, q, submitted, correct, seconds, mode):
    sql(c, """INSERT INTO attempts(uid,pid,qid,version,title,submitted,correct,seconds,mode)
           VALUES (:u,:p,:q,:v,:t,:s,:b,:n,:m)""", u=uid, p=pid, q=q["stableId"],
        v=q["version"], t=q.get("keypoint") or q["answer"][:60], s=submitted,
        b=correct, n=seconds, m=mode)


def install(app, engine, require_user, resolve, rows, write):
    base = "/api/projects/{pid}/sessions"

    def current(c, uid, pid, key=None):
        row = sql(c, """SELECT * FROM study_sessions WHERE uid=:u AND pid=:p FOR UPDATE""",
                  u=uid, p=pid).first()
        if key and (not row or row.id != key):
            raise HTTPException(404, "练习不存在或已交卷")
        return row

    def valid(row, project):
        return all(project["questions"].get(k, {}).get("version") == v for k, v in row.versions)

    def view(row, project):
        public = {q["id"]: q for q in rows(project, {})}
        return dict(session=dict(id=row.id, mode=row.mode, deadline=row.deadline,
                    serverNow=now_utc(), answers=row.answers,
                    questions=[public[k] for k, _ in row.versions]))

    @app.post(base)
    def start(pid: str, body: Plan, user=Depends(require_user)):
        uid = user["id"]
        p = resolve(uid, pid)
        require(body.mode in ("exam", "custom"), "未知练习方式")
        require(set(body.kinds) <= {"single", "multi", "judge", "cloze", "short"}, "不支持该题型")
        require(set(body.chapterIds) <= {ch["id"] for ch in p["chapters"]}, "无效章节")
        eligible = [[k, q["version"]] for k, q in p["questions"].items()
                    if q.get("kind") != "card"
                    and (not body.chapterIds or q["chapterId"] in body.chapterIds)
                    and (not body.kinds or q.get("kind", "cloze") in body.kinds)]
        require(eligible, "没有符合条件的已发布题目")
        selection = random.SystemRandom().sample(eligible, min(body.count, len(eligible)))
        now = now_utc()
        due = now + timedelta(minutes=body.minutes) if body.mode == "exam" else None
        with engine.begin() as c:
            row = sql(c, """INSERT INTO study_sessions(id,uid,pid,mode,started,deadline,versions)
                VALUES (:i,:u,:p,:m,:n,:d,CAST(:v AS jsonb)) ON CONFLICT DO NOTHING RETURNING *""",
                i=uuid4().hex, u=uid, p=pid, m=body.mode, n=now, d=due, v=json.dumps(selection)).first()
            if not row:
                raise HTTPException(409, "请先完成当前练习")
            return view(row, p)

    @app.get(base + "/current")
    def resume(pid: str, user=Depends(require_user)):
        p = resolve(user["id"], pid)
        with engine.begin() as c:
            row = current(c, user["id"], pid)
            if row and not valid(row, p):
                sql(c, "DELETE FROM study_sessions WHERE id=:i", i=row.id)
            else:
                return view(row, p) if row else dict(session=None)
        raise HTTPException(409, "题目已变更，本次试卷失效，请重新组卷")

    def apply(pid, key, body, uid, finish):
        p = resolve(uid, pid)
        with engine.begin() as c:
            row = current(c, uid, pid, key)
            if not valid(row, p):
                raise HTTPException(409, "题目已变更，请刷新后重新组卷")
            require(body.answers.keys() <= dict(row.versions).keys(), "包含试卷外题目")
            require(all(len(v) <= 8192 and "\0" not in v for v in body.answers.values()))
            now = now_utc()
            expired = bool(row.deadline and now >= row.deadline)
            if not finish:
                if expired:
                    raise HTTPException(409, "已到交卷时间")
                sql(c, "UPDATE study_sessions SET answers=CAST(:a AS jsonb) WHERE id=:i",
                    a=json.dumps(body.answers), i=key)
                return dict(ok=True)
            answers = row.answers if expired else body.answers
            elapsed = min(86400, max(0, int(((row.deadline if expired else now)-row.started).total_seconds())))
            share, extra = divmod(elapsed, len(row.versions))
            results = []
            for index, (qid, _) in enumerate(row.versions):
                q = p["questions"][qid]
                answer = answers.get(qid, "")
                correct = grade(q, answer)
                write(uid, p, q, set_answer=True, correct=correct, conn=c)
                record(c, uid, pid, q, answer, correct, share + int(index < extra), row.mode)
                results.append(dict(id=qid, answer=q["answer"], correct=correct,
                                    source=q["source"], location=q["location"], submitted=answer))
            sql(c, "DELETE FROM study_sessions WHERE id=:i", i=key)
            return dict(total=len(results), correct=sum(r["correct"] for r in results),
                        results=results, expired=expired)

    @app.put(base + "/{key}")
    def save(pid: str, key: str, body: Sheet, user=Depends(require_user)):
        return apply(pid, key, body, user["id"], False)

    @app.post(base + "/{key}/submit")
    def submit(pid: str, key: str, body: Sheet, user=Depends(require_user)):
        return apply(pid, key, body, user["id"], True)

    @app.get("/api/projects/{pid}/history")
    def history(pid: str, user=Depends(require_user)):
        uid = user["id"]
        resolve(uid, pid)
        with engine.connect() as c:
            def query(query):
                return [dict(r._mapping) for r in sql(c, query, u=uid, p=pid)]
            aggregate = """count(*) AS total,count(*) FILTER(WHERE correct) AS correct,
                sum(seconds) AS seconds FROM attempts WHERE uid=:u AND pid=:p GROUP BY 1 """
            days = query("""SELECT to_char(at AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD') AS date,
                          """ + aggregate + "ORDER BY 1")
            points = query("SELECT title," + aggregate + "ORDER BY total DESC,title")
            attempts = query("""SELECT title,at,seconds,correct,mode,submitted FROM attempts
                               WHERE uid=:u AND pid=:p ORDER BY id DESC LIMIT 200""")
            return dict(days=days, points=points, attempts=attempts)
