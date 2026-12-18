import sqlalchemy as sa
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictStr
from sqlalchemy.dialects.postgresql import insert
from starlette.exceptions import HTTPException as StarletteError

from .auth import (
    SESSION_COOKIE,
    SESSION_TTL,
    cookie_secure,
    dummy_verify,
    hash_password,
    hash_token,
    new_session_token,
    new_user_id,
    normalize_display_name,
    normalize_username,
    now_utc,
    validate_password,
    verify_password,
)
from .catalog import PROJECTS
from .database import sessions, user_progress, users


class Answer(BaseModel):
    answer: StrictStr = Field(max_length=8192)


class Star(BaseModel):
    star: StrictBool


class RegisterRequest(BaseModel):
    username: StrictStr
    password: StrictStr
    displayName: StrictStr | None = None


class LoginRequest(BaseModel):
    username: StrictStr
    password: StrictStr


def _user_payload(row) -> dict:
    return {
        "id": row.id,
        "username": row.username,
        "displayName": row.display_name,
    }


def create_app(engine, catalog=None):
    project_catalog = PROJECTS if catalog is None else catalog
    app = FastAPI(title="知径", version="0.3.0")

    def question(pid, qid):
        q = project_catalog.get(pid, {}).get("questions", {}).get(qid)
        if q is None:
            raise HTTPException(404, "题目不存在")
        return q

    @app.exception_handler(StarletteError)
    async def error(request, exc):
        resp = JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)
        if (
            exc.status_code == 401
            and request.cookies.get(SESSION_COOKIE)
            and request.url.path != "/api/auth/login"
        ):
            resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"error": "请求格式错误"}, status_code=400)

    @app.exception_handler(sa.exc.SQLAlchemyError)
    async def unavailable(request, exc):
        return JSONResponse({"error": "数据库暂不可用，请重试"}, status_code=503)

    def _create_session_row(conn, user_id: str, old_token: str | None = None) -> str:
        raw_token, hashed = new_session_token()
        now = now_utc()
        expires = now + SESSION_TTL
        if old_token:
            conn.execute(sa.delete(sessions).where(sessions.c.token_hash == hash_token(old_token)))
        conn.execute(sa.delete(sessions).where(sessions.c.expires_at <= now))
        conn.execute(
            insert(sessions).values(
                token_hash=hashed,
                user_id=user_id,
                created_at=now,
                expires_at=expires,
            )
        )
        return raw_token

    def _set_session_cookie(response: Response, raw_token: str) -> None:
        response.set_cookie(
            key=SESSION_COOKIE,
            value=raw_token,
            max_age=int(SESSION_TTL.total_seconds()),
            httponly=True,
            samesite="lax",
            secure=cookie_secure(),
            path="/",
        )

    def require_user(request: Request) -> dict:
        raw_token = request.cookies.get(SESSION_COOKIE)
        if not raw_token:
            raise HTTPException(401, "请先登录")
        hashed = hash_token(raw_token)
        now = now_utc()
        query = (
            sa.select(users.c.id, users.c.username, users.c.display_name, sessions.c.expires_at)
            .select_from(sessions.join(users, sessions.c.user_id == users.c.id))
            .where(sessions.c.token_hash == hashed)
        )
        with engine.connect() as conn:
            row = conn.execute(query).first()
        if row is None:
            raise HTTPException(401, "登录状态已失效，请重新登录")
        if row.expires_at <= now:
            with engine.begin() as conn:
                conn.execute(sa.delete(sessions).where(sessions.c.token_hash == hashed))
            raise HTTPException(401, "登录状态已过期，请重新登录")
        return _user_payload(row)

    def write(user_id: str, pid: str, qid: str, *, set_answer: bool = False, correct=None, star=None):
        p = project_catalog[pid]
        q = p["questions"][qid]
        now = now_utc()
        values = dict(
            user_id=user_id,
            project_stable_id=p["stableId"],
            question_stable_id=q["stableId"],
            question_version=q["version"],
            updated_at=now,
        )
        updates = dict(updated_at=now)
        if set_answer:
            values["correct"] = correct
            updates["correct"] = correct
            updates["question_version"] = q["version"]
        if star is not None:
            values["star"] = star
            updates["star"] = star
        stmt = insert(user_progress).values(**values)
        with engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["user_id", "project_stable_id", "question_stable_id"],
                    set_=updates,
                )
            )

    def state(user_id: str, project_stable_id: str | None = None):
        query = sa.select(user_progress).where(user_progress.c.user_id == user_id)
        if project_stable_id is not None:
            query = query.where(user_progress.c.project_stable_id == project_stable_id)
        with engine.connect() as conn:
            return {(row.project_stable_id, row.question_stable_id): row for row in conn.execute(query)}

    def rows(pid, records):
        p = project_catalog[pid]
        p_stable = p["stableId"]
        for key, q in p["questions"].items():
            record = records.get((p_stable, q["stableId"]))
            same_version = record is not None and record.question_version == q["version"]
            yield dict(
                id=key,
                stableId=q["stableId"],
                version=q["version"],
                chapterId=q["chapterId"],
                before=q["before"],
                after=q["after"],
                done=same_version and record.correct is not None,
                wrong=same_version and record.correct is False,
                star=record is not None and record.star,
            )

    @app.post("/api/auth/register", status_code=201)
    def register(body: RegisterRequest, request: Request, response: Response):
        try:
            username = normalize_username(body.username)
            password = validate_password(body.password)
            display_name = normalize_display_name(body.displayName, username)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        uid = new_user_id()
        pw_hash = hash_password(password)
        try:
            with engine.begin() as conn:
                conn.execute(
                    insert(users).values(
                        id=uid,
                        username=username,
                        display_name=display_name,
                        password_hash=pw_hash,
                        created_at=now_utc(),
                    )
                )
                raw_token = _create_session_row(conn, uid, old_token=request.cookies.get(SESSION_COOKIE))
        except sa.exc.IntegrityError as exc:
            raise HTTPException(409, "用户名已被注册") from exc

        _set_session_cookie(response, raw_token)
        return {
            "user": {"id": uid, "username": username, "displayName": display_name},
        }

    @app.post("/api/auth/login")
    def login(body: LoginRequest, request: Request, response: Response):
        username = body.username.strip().lower()
        if not username or not body.password:
            raise HTTPException(400, "请输入用户名和密码")
        with engine.connect() as conn:
            row = conn.execute(
                sa.select(users).where(users.c.username == username)
            ).first()
        if row is None:
            dummy_verify(body.password)
            raise HTTPException(401, "用户名或密码错误")
        if not verify_password(body.password, row.password_hash):
            raise HTTPException(401, "用户名或密码错误")

        with engine.begin() as conn:
            raw_token = _create_session_row(conn, row.id, old_token=request.cookies.get(SESSION_COOKIE))
        _set_session_cookie(response, raw_token)
        return {
            "user": _user_payload(row),
        }

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        raw_token = request.cookies.get(SESSION_COOKIE)
        if raw_token:
            with engine.begin() as conn:
                conn.execute(sa.delete(sessions).where(sessions.c.token_hash == hash_token(raw_token)))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: dict = Depends(require_user)):
        return {"user": user}

    @app.get("/api/projects")
    def projects(user: dict = Depends(require_user)):
        records = state(user["id"])
        result = []
        for pid, p in project_catalog.items():
            items = list(rows(pid, records))
            counts = {k: sum(q[k] for q in items) for k in ("done", "wrong", "star")}
            result.append(
                dict(
                    id=pid,
                    stableId=p["stableId"],
                    version=p["version"],
                    title=p["title"],
                    total=len(items),
                    **counts,
                )
            )
        return result

    @app.get("/api/projects/{pid}")
    def detail(pid: str, user: dict = Depends(require_user)):
        if pid not in project_catalog:
            raise HTTPException(404, "项目不存在")
        p = project_catalog[pid]
        return {
            "id": p["id"],
            "stableId": p["stableId"],
            "version": p["version"],
            "title": p["title"],
            "chapters": p["chapters"],
            "questions": list(rows(pid, state(user["id"], p["stableId"]))),
        }

    @app.post("/api/projects/{pid}/questions/{qid}/answer")
    def answer(pid: str, qid: str, body: Answer, user: dict = Depends(require_user)):
        q = question(pid, qid)
        correct = body.answer.strip() == q["answer"]
        write(user["id"], pid, qid, set_answer=True, correct=correct)
        return dict(
            correct=correct,
            answer=q["answer"],
            source=q["source"],
            location=q["location"],
            questionStableId=q["stableId"],
            version=q["version"],
        )

    @app.put("/api/projects/{pid}/questions/{qid}/star")
    def star(pid: str, qid: str, body: Star, user: dict = Depends(require_user)):
        question(pid, qid)
        write(user["id"], pid, qid, star=body.star)
        return body

    return app
