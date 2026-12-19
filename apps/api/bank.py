"""Bulk operations use project-owned immutable passages, never imported answer keys."""
from fastapi import Depends, HTTPException

from .learning import field, require, sql, excluded_ids
from .formats import presentation
from .review import verify_cloze_evidence, new_audit_id


def optional_text(data, name, limit=500):
    value = data.get(name, "")
    require(isinstance(value, str) and len(value) <= limit and "\0" not in value)
    return value.strip()


def install(router, engine, require_user, owner, lock, spans, store):
    @router.patch("/projects/{pid}")
    def change(pid: str, data: dict, user=Depends(require_user)):
        with engine.begin() as c:
            p = sql(c, "SELECT * FROM user_projects WHERE id=:p AND user_id=:u FOR UPDATE",
                    p=pid, u=user["id"]).first()
            if not p:
                raise HTTPException(404, "个人项目不存在")
            require(data and set(data) <= {"title", "description", "archived"})
            title = field(data, "title") if "title" in data else p.title
            description = optional_text(data, "description") if "description" in data else p.description
            archived = data.get("archived", p.archived)
            require(type(archived) is bool)
            if archived:
                sql(c, """UPDATE learning_jobs SET status='cancelled',message='项目已归档'
                       WHERE project_id=:p AND status IN ('queued','running')""", p=pid)
                sql(c, "DELETE FROM study_sessions WHERE uid=:u AND pid=:p", u=user["id"], p=pid)
            sql(c, """UPDATE user_projects SET title=:t,description=:d,archived=:a,
                   version=version+1 WHERE id=:p""", t=title, d=description, a=archived, p=pid)
            return dict(id=pid, title=title, description=description, archived=archived)

    def import_one(c, uid, pid, item):
        require(isinstance(item, dict), "题目必须是对象")
        sid = field(item, "passageId")
        s, old = lock(c, uid, pid, sid)
        require(not old and not s.has_conflict, "原文已隔离")
        a, b = item.get("startOffset"), item.get("endOffset")
        require(type(a) is int and type(b) is int and 0 <= a < b <= len(s.content))
        check = verify_cloze_evidence(s.content, a, b)
        require(check["publishable"] and item.get("quote") == check["answer"], "引用与原文位置不符")
        require((a, b) not in spans(c, uid, sid), "重复题目")
        kind = item.get("kind", "cloze")
        presentation(kind, sid, check["answer"], s.content)
        candidate = dict(**check, startOffset=a, endOffset=b, keypointTitle=field(item, "keypointTitle"),
                         reason=optional_text(item, "reason"))
        q = store(c, s, uid, [candidate], "import_bank")[0]
        sql(c, """UPDATE review_questions SET chapter_title=:t,kind=:k,
            verdict=jsonb_build_object('passed',false,'reason','导入题需独立审核') WHERE id=:i""",
            i=q["id"], t=field(item, "chapterTitle"), k=kind)

    @router.post("/projects/{pid}/bank")
    def bank(pid: str, data: dict, user=Depends(require_user)):
        uid = user["id"]
        with engine.begin() as c:
            owner(c, uid, pid)
            action = field(data, "action")
            if action == "import":
                items = data.get("items")
                require(isinstance(items, list) and 0 < len(items) <= 500, "每次导入 1 至 500 题")
                errors = []
                for n, item in enumerate(items, 1):
                    try:
                        with c.begin_nested():
                            import_one(c, uid, pid, item)
                    except HTTPException as exc:
                        errors.append(dict(row=n, error=exc.detail))
                return dict(count=len(items)-len(errors), errors=errors)
            ids = data.get("ids")
            if action == "export" and ids is None:
                ids = sql(c, """SELECT id FROM review_questions WHERE project_id=:p
                          AND user_id=:u ORDER BY id LIMIT 501""", p=pid, u=uid).scalars().all()
                require(len(ids) <= 500, "请分批选择，每次最多导出 500 题")
            require(isinstance(ids, list) and 0 < len(ids) <= 500 and all(
                isinstance(i, str) and 0 < len(i) <= 40 and "\0" not in i for i in ids)
                and len(set(ids)) == len(ids), "请选择 1 至 500 道不同题目")
            questions = sql(c, """SELECT * FROM review_questions WHERE project_id=:p AND user_id=:u
                AND id=ANY(:ids) ORDER BY id FOR UPDATE""", p=pid, u=uid, ids=ids).all()
            require(len(questions) == len(ids), "包含不可用题目")
            if action == "export":
                return dict(items=[dict(passageId=q.passage_id, quote=q.answer_text,
                    startOffset=q.start_offset, endOffset=q.end_offset, chapterTitle=q.chapter_title,
                    keypointTitle=q.keypoint_title, kind=q.kind, reason=q.reason) for q in questions])
            if action == "delete":
                sql(c, "DELETE FROM review_questions WHERE id=ANY(:ids)", ids=ids)
                sql(c, """DELETE FROM user_progress WHERE user_id=:u AND project_stable_id=:p
                       AND question_stable_id=ANY(:ids)""", u=uid, p=pid, ids=ids)
                return dict(count=len(ids))
            require(action == "move" or (action == "edit" and len(ids) == 1))
            excluded = excluded_ids(c, pid)
            current = set(sql(c, """SELECT s.id FROM source_passages s
                LEFT JOIN source_documents d ON d.id=s.document_id
                WHERE s.project_id=:p AND NOT s.has_conflict
                AND (s.document_id IS NULL OR s.version=d.version)""", p=pid).scalars())
            for q in questions:
                require(q.status in ("pending_review", "approved") and q.passage_id in current
                        and q.passage_id not in excluded, "只能变更当前有效且无冲突的待审或已发布题")
                chapter = field(data, "chapterTitle") if action == "move" or "chapterTitle" in data else q.chapter_title
                title = field(data, "keypointTitle") if action == "edit" else q.keypoint_title
                reason = optional_text(data, "reason") if action == "edit" else q.reason
                sql(c, """UPDATE review_questions SET chapter_title=:ch,keypoint_title=:t,reason=:r,
                    version=version+1,updated_at=now(),status='pending_review',
                    verdict=CASE WHEN verdict IS NOT NULL THEN
                    jsonb_build_object('passed',false,'reason','题目变更需重审') END WHERE id=:i""",
                    i=q.id, ch=chapter, t=title, r=reason)
                sql(c, """INSERT INTO review_audit_logs
                    (id,question_id,user_id,action,from_status,to_status,note)
                    VALUES (:i,:q,:u,:a,:s,'pending_review',:n)""",
                    i=new_audit_id(), q=q.id, u=uid, a=action, s=q.status, n="题库变更 · " + chapter)
            return dict(count=len(ids))
