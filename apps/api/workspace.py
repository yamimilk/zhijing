from datetime import timedelta
import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr
from sqlalchemy.dialects.postgresql import insert

from starlette.concurrency import run_in_threadpool
from . import llm, profiles, bank
from .auth import now_utc
from .database import (
    review_audit_logs,
    review_questions,
    source_documents,
    source_passages,
    user_progress,
    user_projects,
)
from .parser import (
    MAX_UPLOAD_BYTES,
    PARSER_VERSION,
    bytes_sha256,
    delete_private_blob,
    new_document_id,
    parse_document,
    sanitize_filename,
    store_private_blob,
)
from .review import (
    ALLOWED_TRANSITIONS,
    chapter_stable_id,
    content_hash,
    extract_rule_candidates,
    new_audit_id,
    new_passage_id,
    new_project_id,
    new_question_id,
    verify_cloze_evidence,
)


class GenerateRequest(BaseModel):
    confirmedHost: StrictStr


class CreateProjectRequest(BaseModel):
    title: StrictStr = Field(max_length=120)
    description: StrictStr = Field(default="", max_length=500)


class CreatePassageRequest(BaseModel):
    chapterTitle: StrictStr = Field(max_length=120)
    location: StrictStr = Field(default="", max_length=200)
    content: StrictStr = Field(max_length=20000)


class ConflictUpdateRequest(BaseModel):
    hasConflict: StrictBool
    conflictNote: StrictStr = Field(default="", max_length=500)


class CreateQuestionRequest(BaseModel):
    passageId: StrictStr = Field(max_length=40)
    keypointTitle: StrictStr = Field(max_length=120)
    startOffset: StrictInt
    endOffset: StrictInt
    reason: StrictStr = Field(default="", max_length=500)
    submitForReview: StrictBool = False


class ReviseQuestionRequest(BaseModel):
    keypointTitle: StrictStr | None = Field(default=None, max_length=120)
    startOffset: StrictInt | None = None
    endOffset: StrictInt | None = None
    reason: StrictStr | None = Field(default=None, max_length=500)
    note: StrictStr = Field(default="", max_length=500)


class TransitionRequest(BaseModel):
    action: StrictStr = Field(max_length=32)
    note: StrictStr = Field(default="", max_length=500)
    expectedVersion: StrictInt | None = None


def _non_empty(value: str, label: str, max_len: int) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(400, f"{label}不能为空")
    if len(cleaned) > max_len:
        raise HTTPException(400, f"{label}不能超过 {max_len} 字")
    return cleaned


def _iso(dt) -> str:
    return dt.isoformat() if dt is not None else ""


async def _read_upload_bytes(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "文件大小超过 50 MB 限制")
        except ValueError:
            pass
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "文件大小超过 50 MB 限制")
        buf.extend(chunk)
    if not buf:
        raise HTTPException(400, "上传文件内容为空")
    return bytes(buf)


from . import learning
from .formats import presentation


def load_user_practice_projects(engine, user_id: str) -> dict:
    """Load current user's personal projects with ONLY approved questions for practice endpoints."""
    with engine.connect() as conn:
        proj_rows = conn.execute(
            sa.select(user_projects)
            .where(user_projects.c.user_id == user_id, user_projects.c.archived.is_(False))
            .order_by(user_projects.c.created_at.asc(), user_projects.c.id.asc())
        ).fetchall()
        if not proj_rows:
            return {}
        proj_ids = [r.id for r in proj_rows]
        excluded = set()
        for pid in proj_ids:
            excluded.update(learning.excluded_ids(conn, pid))
        q_rows = conn.execute(
            sa.select(
                review_questions,
                source_passages.c.content.label("passage_content"),
                source_passages.c.location.label("passage_location"),
                source_passages.c.has_conflict.label("passage_conflict"),
            )
            .select_from(
                review_questions.join(
                    source_passages, review_questions.c.passage_id == source_passages.c.id
                ).outerjoin(
                    source_documents, source_passages.c.document_id == source_documents.c.id
                )
            )
            .where(
                sa.and_(
                    review_questions.c.user_id == user_id,
                    review_questions.c.project_id.in_(proj_ids),
                    review_questions.c.status == "approved",
                    source_passages.c.has_conflict.is_(False),
                    sa.or_(
                        source_passages.c.document_id.is_(None),
                        source_passages.c.version == source_documents.c.version,
                    ),
                )
            )
            .order_by(review_questions.c.created_at.asc(), review_questions.c.id.asc())
        ).fetchall()

    grouped_q: dict[str, list] = {pid: [] for pid in proj_ids}
    for row in q_rows:
        if row.passage_id not in excluded:
            grouped_q[row.project_id].append(row)

    result = {}
    for p in proj_rows:
        chapters_map: dict[str, dict] = {}
        questions_map: dict[str, dict] = {}
        for q in grouped_q[p.id]:
            cid = chapter_stable_id(p.id, q.chapter_title)
            if cid not in chapters_map:
                chapters_map[cid] = dict(id=cid, stableId=cid, title=q.chapter_title)
            questions_map[q.id] = dict(
                id=q.id,
                stableId=q.id,
                version=q.version,
                chapterId=cid,
                before=q.before_text,
                after=q.after_text,
                **presentation(q.kind, q.id, q.answer_text, q.passage_content),
                answer=q.answer_text,
                keypoint=q.keypoint_title,
                source=q.passage_content,
                location=q.passage_location or f"{q.chapter_title}",
            )
        result[p.id] = dict(
            id=p.id,
            stableId=p.id,
            version=p.version,
            title=p.title,
            isDemo=False,
            chapters=list(chapters_map.values()),
            questions=questions_map,
        )
    return result


def build_workspace_router(engine, require_user) -> APIRouter:
    def active_project(request: Request, user=Depends(require_user)):
        pid = request.path_params.get("pid")
        lifecycle = request.method in {"PATCH", "DELETE"} and set(request.path_params) == {"pid"}
        if pid and not lifecycle:
            with engine.connect() as c:
                _get_owned_project(c, user["id"], pid)

    router = APIRouter(prefix="/api/workspace", tags=["workspace"], dependencies=[Depends(active_project)])

    def _get_owned_project(conn, user_id: str, pid: str):
        row = conn.execute(
            sa.select(user_projects).where(
                sa.and_(user_projects.c.id == pid, user_projects.c.user_id == user_id)
            )
        ).first()
        if row is None or row.archived:
            raise HTTPException(404, "个人项目不存在")
        return row

    def _get_owned_passage(conn, user_id: str, pid: str, sid: str):
        row = conn.execute(
            sa.select(source_passages).where(
                sa.and_(
                    source_passages.c.id == sid,
                    source_passages.c.project_id == pid,
                    source_passages.c.user_id == user_id,
                )
            )
        ).first()
        if row is None:
            raise HTTPException(404, "原文片段不存在")
        return row

    def _serialize_document(row) -> dict:
        return {
            "id": row.id,
            "projectId": row.project_id,
            "filename": row.filename,
            "fileExt": row.file_ext,
            "fileHash": row.file_hash,
            "byteSize": row.byte_size,
            "parserVersion": row.parser_version,
            "parseStatus": row.parse_status,
            "parseError": row.parse_error,
            "passageCount": row.passage_count,
            "version": row.version,
            "createdAt": _iso(row.created_at),
            "updatedAt": _iso(row.updated_at),
        }

    def _lock_passage_with_doc(conn, user_id: str, pid: str, sid: str):
        """Acquire locks in canonical order: source_documents -> source_passages."""
        doc_id = conn.scalar(
            sa.select(source_passages.c.document_id).where(
                sa.and_(
                    source_passages.c.id == sid,
                    source_passages.c.project_id == pid,
                    source_passages.c.user_id == user_id,
                )
            )
        )
        doc_version = None
        if doc_id:
            doc_version = conn.scalar(
                sa.select(source_documents.c.version)
                .where(
                    sa.and_(
                        source_documents.c.id == doc_id,
                        source_documents.c.project_id == pid,
                        source_documents.c.user_id == user_id,
                    )
                )
                .with_for_update()
            )
        passage = conn.execute(
            sa.select(source_passages)
            .where(
                sa.and_(
                    source_passages.c.id == sid,
                    source_passages.c.project_id == pid,
                    source_passages.c.user_id == user_id,
                )
            )
            .with_for_update()
        ).first()
        if passage is None:
            raise HTTPException(404, "原文片段不存在")
        superseded = bool(passage.document_id) and (
            doc_version is None or passage.version < doc_version
        )
        return passage, superseded

    def _serialize_passage(row, *, superseded: bool = False) -> dict:
        return {
            "id": row.id,
            "projectId": row.project_id,
            "documentId": row.document_id,
            "chapterTitle": row.chapter_title,
            "location": row.location,
            "content": row.content,
            "sourceHash": row.source_hash,
            "hasConflict": bool(row.has_conflict) or superseded,
            "conflictNote": row.conflict_note,
            "superseded": superseded,
            "version": row.version,
            "createdAt": _iso(row.created_at),
        }

    def _serialize_question(q_row, passage_row, audits: list, *, superseded: bool = False, cross=False) -> dict:
        effective_conflict = bool(passage_row.has_conflict) or superseded
        effective_note = (
            passage_row.conflict_note
            if passage_row.conflict_note
            else ("原件已替换，旧版片段不可发布" if superseded else "")
        )
        check = verify_cloze_evidence(
            passage_row.content,
            q_row.start_offset,
            q_row.end_offset,
            passage_has_conflict=effective_conflict,
            conflict_note=effective_note,
        )
        extra = {"kind": q_row.kind}
        try:
            extra = presentation(q_row.kind, q_row.id, q_row.answer_text, passage_row.content)
        except HTTPException as exc:
            check["blockReasons"].append(exc.detail)
        if cross:
            check["blockReasons"].append("存在未决跨文档冲突")
        if q_row.verdict and not q_row.verdict["passed"]:
            check["blockReasons"].append("独立审核未通过：" + q_row.verdict["reason"])
        if check["blockReasons"]:
            check["publishable"] = False
        return {
            "id": q_row.id,
            "verdict": q_row.verdict,
            **extra,
            "stableId": q_row.id,
            "projectId": q_row.project_id,
            "passageId": q_row.passage_id,
            "chapterTitle": q_row.chapter_title,
            "keypointTitle": q_row.keypoint_title,
            "reason": q_row.reason,
            "startOffset": q_row.start_offset,
            "endOffset": q_row.end_offset,
            "before": q_row.before_text,
            "answer": q_row.answer_text,
            "after": q_row.after_text,
            "source": passage_row.content,
            "location": passage_row.location,
            "status": q_row.status,
            "reviewNote": q_row.review_note,
            "version": q_row.version,
            "evidenceOk": check["evidenceOk"],
            "publishable": check["publishable"],
            "blockReasons": check["blockReasons"],
            "createdAt": _iso(q_row.created_at),
            "updatedAt": _iso(q_row.updated_at),
            "auditLogs": [
                {
                    "id": a.id,
                    "action": a.action,
                    "fromStatus": a.from_status,
                    "toStatus": a.to_status,
                    "note": a.note,
                    "createdAt": _iso(a.created_at),
                }
                for a in audits
            ],
        }

    @router.post("/projects", status_code=201)
    def create_project(body: CreateProjectRequest, user: dict = Depends(require_user)):
        title = _non_empty(body.title, "项目名称", 120)
        description = body.description.strip()
        pid = new_project_id()
        now = now_utc()
        with engine.begin() as conn:
            conn.execute(
                insert(user_projects).values(
                    id=pid,
                    user_id=user["id"],
                    title=title,
                    description=description,
                    version=1,
                    created_at=now,
                )
            )
        return {
            "id": pid,
            "stableId": pid,
            "title": title,
            "description": description,
            "version": 1,
            "passageCount": 0,
            "counts": {"draft": 0, "pending_review": 0, "approved": 0, "rejected": 0, "suspended": 0},
            "createdAt": _iso(now),
        }

    @router.get("/projects")
    def list_projects(archived: bool = False, user: dict = Depends(require_user)):
        with engine.connect() as conn:
            proj_rows = conn.execute(
                sa.select(user_projects)
                .where(user_projects.c.user_id == user["id"], user_projects.c.archived == archived)
                .order_by(user_projects.c.created_at.desc(), user_projects.c.id.asc())
            ).fetchall()
            if not proj_rows:
                return []
            pids = [r.id for r in proj_rows]
            p_counts = dict(
                conn.execute(
                    sa.select(source_passages.c.project_id, sa.func.count())
                    .where(
                        sa.and_(
                            source_passages.c.user_id == user["id"],
                            source_passages.c.project_id.in_(pids),
                        )
                    )
                    .group_by(source_passages.c.project_id)
                ).fetchall()
            )
            q_rows = conn.execute(
                sa.select(review_questions.c.project_id, review_questions.c.status, sa.func.count())
                .where(
                    sa.and_(
                        review_questions.c.user_id == user["id"],
                        review_questions.c.project_id.in_(pids),
                    )
                )
                .group_by(review_questions.c.project_id, review_questions.c.status)
            ).fetchall()

        status_map = {
            pid: {"draft": 0, "pending_review": 0, "approved": 0, "rejected": 0, "suspended": 0}
            for pid in pids
        }
        for pid, st, cnt in q_rows:
            if st in status_map[pid]:
                status_map[pid][st] = int(cnt)

        return [
            {
                "id": r.id,
                "stableId": r.id,
                "title": r.title,
                "description": r.description,
                "version": r.version,
                "passageCount": int(p_counts.get(r.id, 0)),
                "counts": status_map[r.id],
                "createdAt": _iso(r.created_at),
            }
            for r in proj_rows
        ]

    @router.get("/projects/{pid}")
    def get_project_workspace(pid: str, user: dict = Depends(require_user)):
        with engine.connect() as conn:
            proj = _get_owned_project(conn, user["id"], pid)
            documents = conn.execute(
                sa.select(source_documents)
                .where(
                    sa.and_(
                        source_documents.c.user_id == user["id"],
                        source_documents.c.project_id == pid,
                    )
                )
                .order_by(source_documents.c.created_at.desc(), source_documents.c.id.asc())
            ).fetchall()
            passages = conn.execute(
                sa.select(source_passages)
                .where(
                    sa.and_(
                        source_passages.c.user_id == user["id"],
                        source_passages.c.project_id == pid,
                    )
                )
                .order_by(source_passages.c.created_at.desc(), source_passages.c.id.asc())
            ).fetchall()
            questions = conn.execute(
                sa.select(review_questions)
                .where(
                    sa.and_(
                        review_questions.c.user_id == user["id"],
                        review_questions.c.project_id == pid,
                    )
                )
                .order_by(review_questions.c.created_at.desc(), review_questions.c.id.asc())
            ).fetchall()
            excluded = learning.excluded_ids(conn, pid)
            qids = [q.id for q in questions]
            audits_by_q: dict[str, list] = {qid: [] for qid in qids}
            if qids:
                audit_rows = conn.execute(
                    sa.select(review_audit_logs)
                    .where(review_audit_logs.c.question_id.in_(qids))
                    .order_by(review_audit_logs.c.created_at.asc(), review_audit_logs.c.id.asc())
                ).fetchall()
                for a in audit_rows:
                    audits_by_q[a.question_id].append(a)

        doc_versions = {d.id: d.version for d in documents}
        superseded_by_pid = {
            p.id: (p.document_id is not None and p.version < doc_versions.get(p.document_id, p.version + 1))
            for p in passages
        }
        passages_by_id = {p.id: p for p in passages}
        counts = {"draft": 0, "pending_review": 0, "approved": 0, "rejected": 0, "suspended": 0}
        serialized_questions = []
        for q in questions:
            if q.status in counts:
                counts[q.status] += 1
            passage_row = passages_by_id.get(q.passage_id)
            if passage_row is not None:
                serialized_questions.append(
                    _serialize_question(
                        q, passage_row, audits_by_q[q.id], superseded=superseded_by_pid[passage_row.id],
                        cross=q.passage_id in excluded,
                    )
                )

        return {
            "project": {
                "id": proj.id,
                "stableId": proj.id,
                "title": proj.title,
                "description": proj.description,
                "version": proj.version,
                "passageCount": len(passages),
                "counts": counts,
                "createdAt": _iso(proj.created_at),
            },
            "documents": [_serialize_document(d) for d in documents],
            "passages": [_serialize_passage(p, superseded=superseded_by_pid[p.id]) for p in passages],
            "questions": serialized_questions,
        }

    @router.delete("/projects/{pid}")
    def delete_project(pid: str, body: dict | None = None, user: dict = Depends(require_user)):
        blobs_to_delete: list[str] = []
        with engine.begin() as conn:
            project = learning.sql(conn, "SELECT * FROM user_projects WHERE id=:p AND user_id=:u FOR UPDATE",
                                   p=pid, u=user["id"]).first()
            if project is None:
                raise HTTPException(404, "个人项目不存在")
            learning.require(body and body.get("confirmTitle") == project.title,
                             "请输入完整项目名称确认删除")
            learning.sql(conn, "DELETE FROM attempts WHERE pid=:p AND uid=:u", p=pid, u=user["id"])
            learning.sql(conn, "DELETE FROM study_sessions WHERE pid=:p AND uid=:u", p=pid, u=user["id"])
            blobs_to_delete = [
                r[0]
                for r in conn.execute(
                    sa.select(source_documents.c.storage_relpath).where(
                        sa.and_(
                            source_documents.c.user_id == user["id"],
                            source_documents.c.project_id == pid,
                        )
                    )
                ).fetchall()
            ]
            conn.execute(
                sa.delete(user_progress).where(
                    sa.and_(
                        user_progress.c.user_id == user["id"],
                        user_progress.c.project_stable_id == pid,
                    )
                )
            )
            conn.execute(
                sa.delete(user_projects).where(
                    sa.and_(user_projects.c.id == pid, user_projects.c.user_id == user["id"])
                )
            )
        import os
        for slot in project.personal_models.values():
            os.environ.pop(slot["ref"], None)
        for relpath in blobs_to_delete:
            delete_private_blob(relpath)
        return {"ok": True}

    @router.post("/projects/{pid}/documents", status_code=201)
    async def upload_document(
        pid: str,
        request: Request,
        filename: str = Query(..., min_length=1, max_length=255),
        user: dict = Depends(require_user),
    ):
        try:
            clean_name, ext = sanitize_filename(filename)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        data = await _read_upload_bytes(request)
        with engine.connect() as conn:
            _get_owned_project(conn, user["id"], pid)

        file_hash = bytes_sha256(data)
        doc_id = new_document_id()
        parsed = await run_in_threadpool(parse_document, clean_name, ext, data)
        relpath = store_private_blob(user["id"], pid, doc_id, 1, data)
        now = now_utc()
        created_passages = []
        try:
            with engine.begin() as conn:
                _get_owned_project(conn, user["id"], pid)
                conn.execute(
                    insert(source_documents).values(
                        id=doc_id,
                        user_id=user["id"],
                        project_id=pid,
                        filename=clean_name,
                        file_ext=ext,
                        file_hash=file_hash,
                        byte_size=len(data),
                        storage_relpath=relpath,
                        parser_version=PARSER_VERSION,
                        parse_status=parsed["status"],
                        parse_error=parsed["error"],
                        passage_count=len(parsed["passages"]),
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                mark_conflict = parsed["status"] == "needs_review"
                for position, item in enumerate(parsed["passages"]):
                    sid = new_passage_id()
                    conn.execute(
                        insert(source_passages).values(
                            id=sid,
                            user_id=user["id"],
                            project_id=pid,
                            document_id=doc_id,
                            chapter_title=item["chapterTitle"],
                            location=item["location"],
                            content=item["content"],
                            source_hash=content_hash(item["content"]),
                            has_conflict=mark_conflict,
                            conflict_note=parsed["error"] if mark_conflict else "",
                            version=1,
                            created_at=now + timedelta(microseconds=position),
                        )
                    )
                    created_passages.append(_serialize_passage(_get_owned_passage(conn, user["id"], pid, sid)))
                doc_row = conn.execute(
                    sa.select(source_documents).where(source_documents.c.id == doc_id)
                ).first()
        except sa.exc.IntegrityError as exc:
            delete_private_blob(relpath)
            raise HTTPException(409, "该项目已上传过相同内容的文件（哈希一致）") from exc
        except Exception:
            delete_private_blob(relpath)
            raise

        return {"document": _serialize_document(doc_row), "passages": created_passages}

    @router.put("/projects/{pid}/documents/{doc_id}/replace")
    async def replace_document(
        pid: str,
        doc_id: str,
        request: Request,
        filename: str = Query(..., min_length=1, max_length=255),
        user: dict = Depends(require_user),
    ):
        try:
            clean_name, ext = sanitize_filename(filename)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        data = await _read_upload_bytes(request)
        with engine.connect() as conn:
            existing = conn.execute(
                sa.select(source_documents).where(
                    sa.and_(
                        source_documents.c.id == doc_id,
                        source_documents.c.project_id == pid,
                        source_documents.c.user_id == user["id"],
                    )
                )
            ).first()
            if existing is None:
                raise HTTPException(404, "资料文件不存在")

        file_hash = bytes_sha256(data)
        parsed = await run_in_threadpool(parse_document, clean_name, ext, data)
        now = now_utc()
        new_relpath = ""
        old_relpath = ""
        suspended_count = 0
        created_passages = []
        try:
            with engine.begin() as conn:
                doc_row = conn.execute(
                    sa.select(source_documents)
                    .where(
                        sa.and_(
                            source_documents.c.id == doc_id,
                            source_documents.c.project_id == pid,
                            source_documents.c.user_id == user["id"],
                        )
                    )
                    .with_for_update()
                ).first()
                if doc_row is None:
                    raise HTTPException(404, "资料文件不存在")

                next_version = doc_row.version + 1
                old_relpath = doc_row.storage_relpath
                new_relpath = store_private_blob(user["id"], pid, doc_id, next_version, data)

                # Isolate previous version passages and auto-suspend dependent questions
                old_passages = conn.execute(
                    sa.select(source_passages)
                    .where(
                        sa.and_(
                            source_passages.c.document_id == doc_id,
                            source_passages.c.user_id == user["id"],
                        )
                    )
                    .with_for_update()
                ).fetchall()
                old_passage_ids = [p.id for p in old_passages]
                if old_passage_ids:
                    isolate_note = f"原件已替换为 v{next_version}，旧片段已隔离"
                    conn.execute(
                        sa.update(source_passages)
                        .where(source_passages.c.id.in_(old_passage_ids))
                        .values(has_conflict=True, conflict_note=isolate_note)
                    )
                    affected_qs = conn.execute(
                        sa.select(review_questions)
                        .where(
                            sa.and_(
                                review_questions.c.passage_id.in_(old_passage_ids),
                                review_questions.c.user_id == user["id"],
                                review_questions.c.status.in_(["approved", "pending_review"]),
                            )
                        )
                        .with_for_update()
                    ).fetchall()
                    for q in affected_qs:
                        conn.execute(
                            sa.update(review_questions)
                            .where(review_questions.c.id == q.id)
                            .values(status="suspended", review_note=isolate_note, updated_at=now)
                        )
                        conn.execute(
                            insert(review_audit_logs).values(
                                id=new_audit_id(),
                                question_id=q.id,
                                user_id=user["id"],
                                action="auto_suspend_doc_replace",
                                from_status=q.status,
                                to_status="suspended",
                                note=isolate_note,
                                created_at=now,
                            )
                        )
                        suspended_count += 1

                conn.execute(
                    sa.update(source_documents)
                    .where(source_documents.c.id == doc_id)
                    .values(
                        filename=clean_name,
                        file_ext=ext,
                        file_hash=file_hash,
                        byte_size=len(data),
                        storage_relpath=new_relpath,
                        parser_version=PARSER_VERSION,
                        parse_status=parsed["status"],
                        parse_error=parsed["error"],
                        passage_count=len(parsed["passages"]),
                        version=next_version,
                        updated_at=now,
                    )
                )

                mark_conflict = parsed["status"] == "needs_review"
                for position, item in enumerate(parsed["passages"]):
                    sid = new_passage_id()
                    conn.execute(
                        insert(source_passages).values(
                            id=sid,
                            user_id=user["id"],
                            project_id=pid,
                            document_id=doc_id,
                            chapter_title=item["chapterTitle"],
                            location=item["location"],
                            content=item["content"],
                            source_hash=content_hash(item["content"]),
                            has_conflict=mark_conflict,
                            conflict_note=parsed["error"] if mark_conflict else "",
                            version=next_version,
                            created_at=now + timedelta(microseconds=position),
                        )
                    )
                    created_passages.append(_serialize_passage(_get_owned_passage(conn, user["id"], pid, sid)))

                updated_doc = conn.execute(
                    sa.select(source_documents).where(source_documents.c.id == doc_id)
                ).first()
        except sa.exc.IntegrityError as exc:
            delete_private_blob(new_relpath)
            raise HTTPException(409, "项目中已存在相同哈希的其他文件") from exc
        except Exception:
            delete_private_blob(new_relpath)
            raise

        if old_relpath and old_relpath != new_relpath:
            delete_private_blob(old_relpath)
        return {
            "document": _serialize_document(updated_doc),
            "passages": created_passages,
            "suspendedCount": suspended_count,
        }

    @router.delete("/projects/{pid}/documents/{doc_id}")
    def delete_document(pid: str, doc_id: str, user: dict = Depends(require_user)):
        relpath = ""
        removed_questions = 0
        with engine.begin() as conn:
            doc_row = conn.execute(
                sa.select(source_documents)
                .where(
                    sa.and_(
                        source_documents.c.id == doc_id,
                        source_documents.c.project_id == pid,
                        source_documents.c.user_id == user["id"],
                    )
                )
                .with_for_update()
            ).first()
            if doc_row is None:
                raise HTTPException(404, "资料文件不存在")
            relpath = doc_row.storage_relpath
            passage_ids = [
                r[0]
                for r in conn.execute(
                    sa.select(source_passages.c.id)
                    .where(
                        sa.and_(
                            source_passages.c.document_id == doc_id,
                            source_passages.c.user_id == user["id"],
                        )
                    )
                    .with_for_update()
                ).fetchall()
            ]
            if passage_ids:
                qids = [
                    r[0]
                    for r in conn.execute(
                        sa.select(review_questions.c.id).where(
                            sa.and_(
                                review_questions.c.passage_id.in_(passage_ids),
                                review_questions.c.user_id == user["id"],
                            )
                        )
                    ).fetchall()
                ]
                removed_questions = len(qids)
                if qids:
                    conn.execute(
                        sa.delete(user_progress).where(
                            sa.and_(
                                user_progress.c.user_id == user["id"],
                                user_progress.c.project_stable_id == pid,
                                user_progress.c.question_stable_id.in_(qids),
                            )
                        )
                    )
            conn.execute(
                sa.delete(source_documents).where(
                    sa.and_(
                        source_documents.c.id == doc_id,
                        source_documents.c.project_id == pid,
                        source_documents.c.user_id == user["id"],
                    )
                )
            )
        delete_private_blob(relpath)
        return {"ok": True, "removedQuestions": removed_questions}

    @router.post("/projects/{pid}/passages", status_code=201)
    def create_passage(pid: str, body: CreatePassageRequest, user: dict = Depends(require_user)):
        chapter_title = _non_empty(body.chapterTitle, "章节名称", 120)
        content = _non_empty(body.content, "原文内容", 20000)
        location = body.location.strip() or f"{chapter_title} · 原文片段"
        sid = new_passage_id()
        now = now_utc()
        with engine.begin() as conn:
            _get_owned_project(conn, user["id"], pid)
            conn.execute(
                insert(source_passages).values(
                    id=sid,
                    user_id=user["id"],
                    project_id=pid,
                    chapter_title=chapter_title,
                    location=location,
                    content=content,
                    source_hash=content_hash(content),
                    has_conflict=False,
                    conflict_note="",
                    version=1,
                    created_at=now,
                )
            )
            row = _get_owned_passage(conn, user["id"], pid, sid)
        return _serialize_passage(row)

    @router.put("/projects/{pid}/passages/{sid}/conflict")
    def set_passage_conflict(
        pid: str, sid: str, body: ConflictUpdateRequest, user: dict = Depends(require_user)
    ):
        note = body.conflictNote.strip()
        now = now_utc()
        suspended_count = 0
        with engine.begin() as conn:
            passage, superseded = _lock_passage_with_doc(conn, user["id"], pid, sid)
            if not body.hasConflict and superseded:
                raise HTTPException(400, "该原文片段来自已被替换的旧版原件，不可解除隔离")
            conn.execute(
                sa.update(source_passages)
                .where(
                    sa.and_(
                        source_passages.c.id == sid,
                        source_passages.c.project_id == pid,
                        source_passages.c.user_id == user["id"],
                    )
                )
                .values(has_conflict=body.hasConflict, conflict_note=note if body.hasConflict else "")
            )
            if body.hasConflict:
                affected = conn.execute(
                    sa.select(review_questions)
                    .where(
                        sa.and_(
                            review_questions.c.passage_id == sid,
                            review_questions.c.user_id == user["id"],
                            review_questions.c.status.in_(["approved", "pending_review"]),
                        )
                    )
                    .with_for_update()
                ).fetchall()
                suspend_note = note or "关联原文标记为存在冲突，已自动挂起"
                for q in affected:
                    conn.execute(
                        sa.update(review_questions)
                        .where(review_questions.c.id == q.id)
                        .values(status="suspended", review_note=suspend_note, updated_at=now)
                    )
                    conn.execute(
                        insert(review_audit_logs).values(
                            id=new_audit_id(),
                            question_id=q.id,
                            user_id=user["id"],
                            action="auto_suspend_conflict",
                            from_status=q.status,
                            to_status="suspended",
                            note=suspend_note,
                            created_at=now,
                        )
                    )
                    suspended_count += 1
            row = _get_owned_passage(conn, user["id"], pid, sid)
        return {"passage": _serialize_passage(row), "suspendedCount": suspended_count}

    @router.delete("/projects/{pid}/passages/{sid}")
    def delete_passage(pid: str, sid: str, user: dict = Depends(require_user)):
        with engine.begin() as conn:
            _get_owned_passage(conn, user["id"], pid, sid)
            dependent_ids = [
                r[0]
                for r in conn.execute(
                    sa.select(review_questions.c.id).where(
                        sa.and_(
                            review_questions.c.passage_id == sid,
                            review_questions.c.user_id == user["id"],
                        )
                    )
                ).fetchall()
            ]
            if dependent_ids:
                conn.execute(
                    sa.delete(user_progress).where(
                        sa.and_(
                            user_progress.c.user_id == user["id"],
                            user_progress.c.project_stable_id == pid,
                            user_progress.c.question_stable_id.in_(dependent_ids),
                        )
                    )
                )
            conn.execute(
                sa.delete(source_passages).where(
                    sa.and_(
                        source_passages.c.id == sid,
                        source_passages.c.project_id == pid,
                        source_passages.c.user_id == user["id"],
                    )
                )
            )
        return {"ok": True, "removedQuestions": len(dependent_ids)}

    @router.post("/projects/{pid}/passages/{sid}/extract")
    def extract_candidates(pid: str, sid: str, user: dict = Depends(require_user)):
        with engine.begin() as conn:
            passage, superseded = _lock_passage_with_doc(conn, user["id"], pid, sid)
            if superseded:
                raise HTTPException(400, "旧版原件片段已隔离，不可继续抽取题目")
            candidates = extract_rule_candidates(
                passage.content,
                passage_has_conflict=bool(passage.has_conflict),
                conflict_note=passage.conflict_note,
            )
            if not candidates:
                return {
                    "created": [],
                    "skipped": 0,
                    "gapReason": "原文中未检测到可唯一回读的考点证据，已停止出题",
                }
            existing = _spans(conn, user["id"], sid)
            selected = []
            for cand in candidates:
                span = (cand["startOffset"], cand["endOffset"])
                if span not in existing:
                    selected.append(cand)
                    existing.add(span)
            created = _store(conn, passage, user["id"], selected, "extract_rule")
            return dict(created=created, skipped=len(candidates) - len(selected), gapReason=None)

    def _spans(conn, uid, sid):
        return {
            (r.start_offset, r.end_offset)
            for r in conn.execute(
                sa.select(review_questions.c.start_offset, review_questions.c.end_offset).where(
                    sa.and_(
                        review_questions.c.passage_id == sid,
                        review_questions.c.user_id == uid,
                        review_questions.c.status != "rejected",
                    )
                )
            ).fetchall()
        }

    def _store(conn, passage, uid, candidates, action, model=""):
        pid, sid = passage.project_id, passage.id
        created_items = []
        now = now_utc()
        for cand in candidates:
            qid = new_question_id()
            initial_status = "suspended" if passage.has_conflict else "pending_review"
            note = (
                "关联原文存在未决冲突，候选已隔离挂起"
                if passage.has_conflict
                else "规则抽取候选并已通过原文回读检查" if action == "extract_rule" else "原文回读通过"
            )
            if action == "extract_llm":
                note = f"AI 提议 · {model} · {note}"[:500]
            conn.execute(
                insert(review_questions).values(
                    id=qid,
                    user_id=uid,
                    project_id=pid,
                    passage_id=sid,
                    chapter_title=passage.chapter_title,
                    verdict=({"passed": False, "reason": "需要独立模型复核"}
                             if action == "extract_llm" else sa.null()),
                    keypoint_title=cand["keypointTitle"],
                    reason=cand["reason"],
                    start_offset=cand["startOffset"],
                    end_offset=cand["endOffset"],
                    before_text=cand["before"],
                    answer_text=cand["answer"],
                    after_text=cand["after"],
                    status=initial_status,
                    review_note=note if passage.has_conflict else "",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            audit_id = new_audit_id()
            conn.execute(
                insert(review_audit_logs).values(
                    id=audit_id,
                    question_id=qid,
                    user_id=uid,
                    action=action,
                    from_status="none",
                    to_status=initial_status,
                    note=note,
                    created_at=now,
                )
            )
            q_row = conn.execute(
                sa.select(review_questions).where(review_questions.c.id == qid)
            ).first()
            audits = conn.execute(
                sa.select(review_audit_logs).where(review_audit_logs.c.question_id == qid)
            ).fetchall()
            created_items.append(_serialize_question(q_row, passage, audits,
                                                      cross=sid in learning.excluded_ids(conn, pid)))
        return created_items

    @router.get("/llm/status")
    def model_status(pid: str | None = None, user: dict = Depends(require_user)):
        with engine.connect() as c:
            try:
                return profiles.selected(c, user["id"], "generate", pid).status()
            except HTTPException as exc:
                return dict(configured=False, model="", host="", reason=exc.detail)

    def _snapshot(row):
        return (row.source_hash, content_hash(row.content), row.has_conflict, row.conflict_note)

    @router.post("/projects/{pid}/passages/{sid}/generate")
    def generate(pid: str, sid: str, body: GenerateRequest, user: dict = Depends(require_user)):
        uid = user["id"]
        with engine.begin() as conn:
            passage, old = _lock_passage_with_doc(conn, uid, pid, sid)
            if old:
                raise HTTPException(400, "旧版原件片段已隔离")
            if len(passage.content) > 6000:
                raise HTTPException(400, "原文超过 6000 字，请拆分后再生成")
            snapshot = _snapshot(passage)
            cfg = profiles.selected(conn, uid, "generate", pid)
        if cfg.reason:
            raise HTTPException(503, cfg.reason)
        if body.confirmedHost != cfg.host:
            raise HTTPException(409, "接收方已变更，请重新确认")

        with llm.generation_slot(uid):
            with engine.connect() as conn:
                if profiles.selected(conn, uid, "generate", pid) != cfg:
                    raise HTTPException(409, "模型配置已变更，请重试")
            proposals = llm.suggest(cfg, passage.content)
            with engine.begin() as conn:
                try:
                    current, old = _lock_passage_with_doc(conn, uid, pid, sid)
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    raise HTTPException(409, "片段已删除，请刷新") from None
                if old or _snapshot(current) != snapshot:
                    raise HTTPException(409, "片段状态已变更，请刷新后重试")
                valid, rejected, skipped = llm.validate(current, proposals, _spans(conn, uid, sid))
                created = _store(conn, current, uid, valid, "extract_llm", cfg.model)
                gap = None if created or skipped else "模型候选均未通过原文证据校验，已停止出题"
                return dict(created=created, skipped=skipped, rejected=rejected,
                            gapReason=gap, model=cfg.model)

    @router.post("/projects/{pid}/questions", status_code=201)
    def create_question(pid: str, body: CreateQuestionRequest, user: dict = Depends(require_user)):
        keypoint_title = _non_empty(body.keypointTitle, "考点名称", 120)
        reason = body.reason.strip()
        now = now_utc()
        with engine.begin() as conn:
            passage, superseded = _lock_passage_with_doc(conn, user["id"], pid, body.passageId)
            if superseded:
                raise HTTPException(400, "旧版原件片段已隔离，不可基于旧版创建题目")
            check = verify_cloze_evidence(
                passage.content,
                body.startOffset,
                body.endOffset,
                passage_has_conflict=bool(passage.has_conflict),
                conflict_note=passage.conflict_note,
            )
            if not check["evidenceOk"]:
                raise HTTPException(400, "原文证据校验未通过：" + "；".join(check["blockReasons"]))
            initial_status = "pending_review" if body.submitForReview else "draft"
            qid = new_question_id()
            conn.execute(
                insert(review_questions).values(
                    id=qid,
                    user_id=user["id"],
                    project_id=pid,
                    passage_id=passage.id,
                    chapter_title=passage.chapter_title,
                    keypoint_title=keypoint_title,
                    reason=reason,
                    start_offset=body.startOffset,
                    end_offset=body.endOffset,
                    before_text=check["before"],
                    answer_text=check["answer"],
                    after_text=check["after"],
                    status=initial_status,
                    review_note="",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            conn.execute(
                insert(review_audit_logs).values(
                    id=new_audit_id(),
                    question_id=qid,
                    user_id=user["id"],
                    action="create",
                    from_status="none",
                    to_status=initial_status,
                    note="手工圈选原文创建挖空题",
                    created_at=now,
                )
            )
            q_row = conn.execute(sa.select(review_questions).where(review_questions.c.id == qid)).first()
            audits = conn.execute(
                sa.select(review_audit_logs).where(review_audit_logs.c.question_id == qid)
            ).fetchall()
            cross = passage.id in learning.excluded_ids(conn, pid)
        return _serialize_question(q_row, passage, audits, cross=cross)

    @router.patch("/projects/{pid}/questions/{qid}")
    def revise_question(
        pid: str, qid: str, body: ReviseQuestionRequest, user: dict = Depends(require_user)
    ):
        now = now_utc()
        with engine.begin() as conn:
            passage_id = conn.scalar(
                sa.select(review_questions.c.passage_id).where(
                    sa.and_(
                        review_questions.c.id == qid,
                        review_questions.c.project_id == pid,
                        review_questions.c.user_id == user["id"],
                    )
                )
            )
            if passage_id is None:
                raise HTTPException(404, "审核题目不存在")
            passage, superseded = _lock_passage_with_doc(conn, user["id"], pid, passage_id)
            if superseded:
                raise HTTPException(400, "旧版原件片段已隔离，不可修订旧版题目")
            q_row = conn.execute(
                sa.select(review_questions)
                .where(
                    sa.and_(
                        review_questions.c.id == qid,
                        review_questions.c.project_id == pid,
                        review_questions.c.user_id == user["id"],
                    )
                )
                .with_for_update()
            ).first()
            if q_row is None:
                raise HTTPException(404, "审核题目不存在")
            next_start = q_row.start_offset if body.startOffset is None else body.startOffset
            next_end = q_row.end_offset if body.endOffset is None else body.endOffset
            next_title = (
                q_row.keypoint_title
                if body.keypointTitle is None
                else _non_empty(body.keypointTitle, "考点名称", 120)
            )
            next_reason = q_row.reason if body.reason is None else body.reason.strip()
            check = verify_cloze_evidence(
                passage.content,
                next_start,
                next_end,
                passage_has_conflict=bool(passage.has_conflict),
                conflict_note=passage.conflict_note,
            )
            if not check["evidenceOk"]:
                raise HTTPException(400, "修订后原文证据校验未通过：" + "；".join(check["blockReasons"]))
            next_version = q_row.version + 1
            conn.execute(
                sa.update(review_questions)
                .where(review_questions.c.id == qid)
                .values(
                    verdict=({"passed": False, "reason": "修订后请重审"} if q_row.verdict else sa.null()),
                    keypoint_title=next_title,
                    reason=next_reason,
                    start_offset=next_start,
                    end_offset=next_end,
                    before_text=check["before"],
                    answer_text=check["answer"],
                    after_text=check["after"],
                    status="pending_review",
                    review_note=body.note.strip(),
                    version=next_version,
                    updated_at=now,
                )
            )
            conn.execute(
                insert(review_audit_logs).values(
                    id=new_audit_id(),
                    question_id=qid,
                    user_id=user["id"],
                    action="revise",
                    from_status=q_row.status,
                    to_status="pending_review",
                    note=body.note.strip() or f"修订为 v{next_version}，重新进入待审核",
                    created_at=now,
                )
            )
            updated = conn.execute(sa.select(review_questions).where(review_questions.c.id == qid)).first()
            audits = conn.execute(
                sa.select(review_audit_logs)
                .where(review_audit_logs.c.question_id == qid)
                .order_by(review_audit_logs.c.created_at.asc(), review_audit_logs.c.id.asc())
            ).fetchall()
            cross = passage.id in learning.excluded_ids(conn, pid)
        return _serialize_question(updated, passage, audits, cross=cross)

    @router.post("/projects/{pid}/questions/{qid}/transition")
    def transition_question(
        pid: str, qid: str, body: TransitionRequest, user: dict = Depends(require_user)
    ):
        action = body.action.strip().lower()
        note = body.note.strip()
        now = now_utc()
        with engine.begin() as conn:
            passage_id = conn.scalar(
                sa.select(review_questions.c.passage_id).where(
                    sa.and_(
                        review_questions.c.id == qid,
                        review_questions.c.project_id == pid,
                        review_questions.c.user_id == user["id"],
                    )
                )
            )
            if passage_id is None:
                raise HTTPException(404, "审核题目不存在")
            passage, superseded = _lock_passage_with_doc(conn, user["id"], pid, passage_id)
            q_row = conn.execute(
                sa.select(review_questions)
                .where(
                    sa.and_(
                        review_questions.c.id == qid,
                        review_questions.c.project_id == pid,
                        review_questions.c.user_id == user["id"],
                    )
                )
                .with_for_update()
            ).first()
            if q_row is None:
                raise HTTPException(404, "审核题目不存在")
            if body.expectedVersion is not None and q_row.version != body.expectedVersion:
                raise HTTPException(409, "题目版本已变更，请刷新后复核")
            target_status = ALLOWED_TRANSITIONS.get((q_row.status, action))
            if target_status is None:
                raise HTTPException(400, f"当前状态（{q_row.status}）不允许执行操作：{action}")
            if superseded and action in {"approve", "submit", "reopen"}:
                raise HTTPException(400, "原件已被新版本替换，旧版关联题目已隔离，不可重新开启或发布")
            check = verify_cloze_evidence(
                passage.content,
                q_row.start_offset,
                q_row.end_offset,
                passage_has_conflict=bool(passage.has_conflict) or superseded,
                conflict_note=passage.conflict_note,
            )
            if action == "approve":
                learning.check_publication(conn, pid, q_row)
            if action == "approve" and not check["publishable"]:
                raise HTTPException(400, "发布校验未通过：" + "；".join(check["blockReasons"]))
            if action in {"submit", "reopen"} and not check["evidenceOk"]:
                raise HTTPException(400, "原文证据校验未通过：" + "；".join(check["blockReasons"]))
            res = conn.execute(
                sa.update(review_questions)
                .where(
                    sa.and_(
                        review_questions.c.id == qid,
                        review_questions.c.version == q_row.version,
                        review_questions.c.status == q_row.status,
                    )
                )
                .values(status=target_status, review_note=note, updated_at=now)
            )
            if res.rowcount != 1:
                raise HTTPException(409, "题目状态已被其他请求更新，请刷新后重试")
            conn.execute(
                insert(review_audit_logs).values(
                    id=new_audit_id(),
                    question_id=qid,
                    user_id=user["id"],
                    action=action,
                    from_status=q_row.status,
                    to_status=target_status,
                    note=note,
                    created_at=now,
                )
            )
            updated = conn.execute(sa.select(review_questions).where(review_questions.c.id == qid)).first()
            audits = conn.execute(
                sa.select(review_audit_logs)
                .where(review_audit_logs.c.question_id == qid)
                .order_by(review_audit_logs.c.created_at.asc(), review_audit_logs.c.id.asc())
            ).fetchall()
            cross = passage.id in learning.excluded_ids(conn, pid)
        return _serialize_question(updated, passage, audits, cross=cross)

    learning.install(router, engine, require_user, _get_owned_project, _lock_passage_with_doc, _spans, _store)
    bank.install(router, engine, require_user, _get_owned_project, _lock_passage_with_doc, _spans, _store)
    from . import personal, exam_import
    exam_import.install(router, engine, require_user, _store)
    personal.install(router, engine, require_user)
    profiles.install(router, engine, require_user)
    return router
