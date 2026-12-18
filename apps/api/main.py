import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictStr, Field
from sqlalchemy.dialects.postgresql import insert
from starlette.exceptions import HTTPException as StarletteError

from .catalog import PROJECTS
from .database import PROFILE, progress


class Answer(BaseModel):
    answer: StrictStr = Field(max_length=8192)


class Star(BaseModel):
    star: StrictBool


def question(pid, qid):
    q = PROJECTS.get(pid, {}).get("questions", {}).get(qid)
    if q is None:
        raise HTTPException(404, "题目不存在")
    return q


def create_app(engine):
    app = FastAPI(title="知径", version="0.2.0")

    @app.exception_handler(StarletteError)
    async def error(request, exc):
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"error": "请求格式错误"}, status_code=400)

    @app.exception_handler(sa.exc.SQLAlchemyError)
    async def unavailable(request, exc):
        return JSONResponse({"error": "数据库暂不可用，请重试"}, status_code=503)

    def write(pid, qid, **changes):
        stmt = insert(progress).values(profile=PROFILE, project=pid, question=qid, **changes)
        with engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_update(
                index_elements=["profile", "project", "question"], set_=changes))

    def state(pid=None):
        query = sa.select(progress).where(progress.c.profile == PROFILE)
        if pid is not None:
            query = query.where(progress.c.project == pid)
        with engine.connect() as conn:
            return {(row.project, row.question): row for row in conn.execute(query)}

    def rows(pid, records):
        for key, q in PROJECTS[pid]["questions"].items():
            record = records.get((pid, key))
            yield dict(id=key, chapterId=q["chapterId"], before=q["before"], after=q["after"],
                       done=record is not None and record.correct is not None,
                       wrong=record is not None and record.correct is False,
                       star=record is not None and record.star)

    @app.get("/api/projects")
    def projects():
        records = state()
        result = []
        for pid, p in PROJECTS.items():
            items = list(rows(pid, records))
            counts = {k: sum(q[k] for q in items) for k in ("done", "wrong", "star")}
            result.append(dict(id=pid, title=p["title"], total=len(items), **counts))
        return result

    @app.get("/api/projects/{pid}")
    def detail(pid: str):
        if pid not in PROJECTS:
            raise HTTPException(404, "项目不存在")
        return {**PROJECTS[pid], "questions": list(rows(pid, state(pid)))}

    @app.post("/api/projects/{pid}/questions/{qid}/answer")
    def answer(pid: str, qid: str, body: Answer):
        q = question(pid, qid)
        correct = body.answer.strip() == q["answer"]
        write(pid, qid, correct=correct)
        return dict(correct=correct, answer=q["answer"], source=q["source"], location=q["location"])

    @app.put("/api/projects/{pid}/questions/{qid}/star")
    def star(pid: str, qid: str, body: Star):
        question(pid, qid)
        write(pid, qid, star=body.star)
        return body

    return app
