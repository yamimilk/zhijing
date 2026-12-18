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
from .database import PROFILE, progress, sessions, user_progress, users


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


def question(pid, qid):
    q = PROJECTS.get(pid, {}).get("questions", {}).get(qid)
    if q is None:
        raise HTTPException(404, "题目不存在")
    return q


def _user_payload(row) -> dict:
    return {
        "id": row.id,
        "username": row.username,
        "displayName": row.display_name,
    }


def create_app(engine):
    app = FastAPI(title="知径", version="0.3.0")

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

    def has_legacy_demo() -> bool:
        query = sa.select(sa.literal(1)).select_from(progress).where(progress.c.profile == PROFILE).limit(1)
        with engine.connect() as conn:
            return conn.scalar(query) is not None

    def issue_session(response: Response, user_id: str, old_token: str | None = None) -> None:
        raw_token, hashed = new_session_token()
        now = now_utc()
        expires = now + SESSION_TTL
        with engine.begin() as conn:
            if old_token:
                conn.execute(sa.delete(sessions).where(sessions.c.token_hash == hash_token(old_token)))
            conn.execute(
                sa.delete(sessions).where(
                    sa.and_(sessions.c.user_id == user_id, sessions.c.expires_at <= now)
                )
            )
            conn.execute(
                insert(sessions).values(
                    token_hash=hashed,
                    user_id=user_id,
                    created_at=now,
                    expires_at=expires,
                )
            )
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

    def write(user_id: str, pid: str, qid: str, **changes):
        q = PROJECTS[pid]["questions"][qid]
        now = now_utc()
        stmt = insert(user_progress).values(
            user_id=user_id,
            project_id=pid,
            question_id=qid,
            question_stable_id=q["stableId"],
            question_version=q["version"],
            updated_at=now,
            **changes,
        )
        with engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["user_id", "project_id", "question_id"],
                    set_={
                        "question_stable_id": q["stableId"],
                        "question_version": q["version"],
                        "updated_at": now,
                        **changes,
                    },
                )
            )

    def state(user_id: str, pid=None):
        query = sa.select(user_progress).where(user_progress.c.user_id == user_id)
        if pid is not None:
            query = query.where(user_progress.c.project_id == pid)
        with engine.connect() as conn:
            return {(row.project_id, row.question_id): row for row in conn.execute(query)}

    def rows(pid, records):
        for key, q in PROJECTS[pid]["questions"].items():
            record = records.get((pid, key))
            yield dict(
                id=key,
                stableId=q["stableId"],
                version=q["version"],
                chapterId=q["chapterId"],
                before=q["before"],
                after=q["after"],
                done=record is not None and record.correct is not None,
                wrong=record is not None and record.correct is False,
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
        except sa.exc.IntegrityError as exc:
            raise HTTPException(409, "用户名已被注册") from exc

        issue_session(response, uid, old_token=request.cookies.get(SESSION_COOKIE))
        return {
            "user": {"id": uid, "username": username, "displayName": display_name},
            "hasLegacyDemo": has_legacy_demo(),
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

        issue_session(response, row.id, old_token=request.cookies.get(SESSION_COOKIE))
        return {
            "user": _user_payload(row),
            "hasLegacyDemo": has_legacy_demo(),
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
        return {"user": user, "hasLegacyDemo": has_legacy_demo()}

    @app.post("/api/auth/claim-demo")
    def claim_demo(user: dict = Depends(require_user)):
        with engine.connect() as conn:
            legacy_rows = conn.execute(
                sa.select(
                    progress.c.project,
                    progress.c.question,
                    progress.c.correct,
                    progress.c.star,
                ).where(progress.c.profile == PROFILE)
            ).fetchall()
        imported = 0
        now = now_utc()
        with engine.begin() as conn:
            for pid, qid, correct, star in legacy_rows:
                q = PROJECTS.get(pid, {}).get("questions", {}).get(qid)
                if q is None:
                    continue
                stmt = insert(user_progress).values(
                    user_id=user["id"],
                    project_id=pid,
                    question_id=qid,
                    question_stable_id=q["stableId"],
                    question_version=q["version"],
                    correct=correct,
                    star=bool(star),
                    updated_at=now,
                )
                inserted = conn.scalar(stmt.on_conflict_do_nothing().returning(user_progress.c.question_id))
                imported += int(inserted is not None)
        return {"imported": imported}

    @app.get("/api/projects")
    def projects(user: dict = Depends(require_user)):
        records = state(user["id"])
        result = []
        for pid, p in PROJECTS.items():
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
        if pid not in PROJECTS:
            raise HTTPException(404, "项目不存在")
        p = PROJECTS[pid]
        return {
            "id": p["id"],
            "stableId": p["stableId"],
            "version": p["version"],
            "title": p["title"],
            "chapters": p["chapters"],
            "questions": list(rows(pid, state(user["id"], pid))),
        }

    @app.post("/api/projects/{pid}/questions/{qid}/answer")
    def answer(pid: str, qid: str, body: Answer, user: dict = Depends(require_user)):
        q = question(pid, qid)
        correct = body.answer.strip() == q["answer"]
        write(user["id"], pid, qid, correct=correct)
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
