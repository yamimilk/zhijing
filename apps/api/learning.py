"""Project-owned syllabus, evidence coverage and publication gates."""
import hashlib
import json
import re
import threading
from collections import OrderedDict
from collections import defaultdict
from uuid import uuid4

import sqlalchemy as sa
from fastapi import Depends, HTTPException

from . import llm
from .formats import presentation


def sql(c, query, **params):
    return c.execute(sa.text(query), params)


def require(condition, message="请求参数无效"):
    if not condition:
        raise HTTPException(400, message)


def field(data, name, limit=120):
    value = data.get(name)
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit and "\0" not in value)
    return value.strip()


def corpus(c, pid):
    return {s.id: s for s in sql(c, """
        SELECT s.* FROM source_passages s LEFT JOIN source_documents d ON s.document_id=d.id
        WHERE s.project_id=:p AND (s.document_id IS NULL OR s.version=d.version)
        ORDER BY s.id""", p=pid)}


def sentences(content):
    for part in re.finditer(r"(?:[^。！？；\n.!?;]|\.(?=\d)){1,500}", content):
        quote = part.group().strip()
        if quote:
            yield quote


MODIFIERS = re.compile(r"不得|不应|不允许|禁止|不可|允许|可以|应当|必须|应|可|不|无|有")
EXCEPT = re.compile(r"但|除非|除了|，除|例外|except\b", re.I)


def conflicts(c, pid, sources):
    resolved = set(sql(c, "SELECT resolved FROM learning_state WHERE project_id=:p", p=pid).scalar() or [])
    groups = defaultdict(dict)
    found = {}
    for s in sources.values():
        for quote in dict.fromkeys(sentences(s.content)):
            base = EXCEPT.split(quote)[0].strip("，, ")
            key = MODIFIERS.sub("", re.sub(r"\d+(?:\.\d+)?", "#", re.sub(r"\s", "", base)))
            if len(key) < 2 or not base:
                continue
            variants = groups[key]
            for other, text in variants.values():
                if (s.document_id or s.id) == (other.document_id or other.id) or quote == text:
                    continue
                labels = []
                if re.findall(r"\d+", quote) != re.findall(r"\d+", text):
                    labels.append("数字")
                if MODIFIERS.findall(quote) != MODIFIERS.findall(text):
                    labels.append("否定或条件")
                if (EXCEPT.search(quote) or EXCEPT.search(text)) and quote != text:
                    labels.append("例外")
                if not labels:
                    continue
                cid = hashlib.sha256(repr((s.id, quote, other.id, text)).encode()).hexdigest()
                if cid not in resolved:
                    found[cid] = dict(id=cid, leftId=other.id, rightId=s.id,
                                      leftQuote=text, rightQuote=quote, leftLocation=other.location,
                                      rightLocation=s.location, reason="、".join(labels) + "存在差异，请对照原文")
            variants[(s.document_id or s.id, quote)] = (s, quote)
    return found


def blocked(items):
    return {x[k] for x in items.values() for k in ("leftId", "rightId")}


_cache = OrderedDict()
_lock = threading.Lock()


def excluded_ids(c, pid):
    # Immutable passage IDs + version hashes. Only cache identifiers, never source text.
    rows = sql(c, """SELECT s.id,s.source_hash FROM source_passages s
        LEFT JOIN source_documents d ON d.id=s.document_id WHERE s.project_id=:p AND
        (s.document_id IS NULL OR s.version=d.version) ORDER BY s.id""", p=pid).all()
    if len(rows) < 2:
        return set()
    resolved = sql(c, "SELECT resolved FROM learning_state WHERE project_id=:p", p=pid).scalar()
    key = (pid, tuple(rows), tuple(resolved or []))
    with _lock:
        if key in _cache:
            return _cache[key]
    result = blocked(conflicts(c, pid, corpus(c, pid)))
    with _lock:
        _cache[key] = result
        if len(_cache) > 128:
            _cache.popitem(last=False)
    return result


def check_publication(c, pid, q):
    require(q.passage_id not in blocked(conflicts(c, pid, corpus(c, pid))), "存在未决跨资料冲突")
    require(q.verdict is None or q.verdict["passed"], "独立语义审核尚未通过")
    source = sql(c, "SELECT content FROM source_passages WHERE id=:s", s=q.passage_id).scalar()
    presentation(q.kind, q.id, q.answer_text, source)


def chapters(c, pid):
    return {r.id: dict(id=r.id, title=r.title, position=r.position, parentId=r.parent_id)
            for r in sql(c, "SELECT * FROM chapters WHERE project_id=:p ORDER BY position,title,id", p=pid)}


def scan(c, pid, sources):
    roots = {ch["title"]: ch["id"] for ch in chapters(c, pid).values() if not ch["parentId"]}
    for s in sources.values():
        if s.chapter_title not in roots:
            roots[s.chapter_title] = uuid4().hex
            sql(c, "INSERT INTO chapters VALUES (:id,:p,:t,NULL,:n)",
                id=roots[s.chapter_title], p=pid, t=s.chapter_title, n=len(roots))
        batch = []
        for quote in dict.fromkeys(sentences(s.content)):
            labels = [label for pattern, label in [(r"【|重点|重要", "显式强调"), (r"\d", "数字"),
                      (r"是|指|定义|称为|包括", "定义"), (r"必须|不得|除|仅|应当", "条件")]
                      if re.search(pattern, quote)]
            batch.append(dict(i=uuid4().hex, ch=roots[s.chapter_title], s=s.id,
                              t=quote[:36], q=quote, score=20 + len(labels)*20,
                              r="正文基础分 20" + "".join(" · " + x + " +20" for x in labels)))
        if batch:
            c.execute(sa.text("""INSERT INTO knowledge_points VALUES (:i,:ch,:s,:t,:q,:score,:r)
                       ON CONFLICT (passage_id,quote) DO NOTHING"""), batch)
    sql(c, "UPDATE learning_state SET scanned=CAST(:ids AS jsonb) WHERE project_id=:p",
        ids=json.dumps(list(sources)), p=pid)


def manage(c, pid, sources, action, data):
    tree = chapters(c, pid)
    key = field(data, "id") if data.get("id") is not None else None
    if action == "scan":
        scan(c, pid, sources)
    elif action == "resolve":
        require(key in conflicts(c, pid, sources), "冲突不存在")
        sql(c, "UPDATE learning_state SET resolved=resolved || CAST(:v AS jsonb) WHERE project_id=:p",
            v=json.dumps([key]), p=pid)
    elif action == "chapter":
        require(not key or key in tree)
        parent, pos = data.get("parentId"), data.get("position")
        require(type(pos) is int and 0 <= pos <= 2147483647)
        node = parent
        while node is not None:
            require(isinstance(node, str) and node in tree and node != key, "无效父章节或循环引用")
            node = tree[node]["parentId"]
        sql(c, """INSERT INTO chapters VALUES (:i,:p,:t,:parent,:pos)
            ON CONFLICT(id) DO UPDATE SET title=:t,parent_id=:parent,position=:pos""",
            i=key or uuid4().hex, p=pid, t=field(data, "title"), parent=parent, pos=pos)
        if "order" in data:
            order = data["order"]
            siblings = {x["id"] for x in tree.values() if x["parentId"] == parent}
            require(key in siblings and isinstance(order, list)
                    and all(isinstance(i, str) for i in order)
                    and len(order) == len(siblings) and set(order) == siblings, "章节列表已变更，请刷新")
            c.execute(sa.text("UPDATE chapters SET position=:pos WHERE id=:id"),
                      [dict(id=i, pos=index) for index, i in enumerate(order)])
    elif action == "remove-chapter":
        require(key in tree and not any(ch["parentId"] == key for ch in tree.values())
                and not sql(c, "SELECT 1 FROM knowledge_points WHERE chapter_id=:k", k=key).first(),
                "仅允许删除空章节")
        sql(c, "DELETE FROM chapters WHERE id=:k", k=key)
    elif action in ("point", "remove-point"):
        if key:
            require(sql(c, """SELECT 1 FROM knowledge_points k JOIN chapters h ON h.id=k.chapter_id
                            WHERE k.id=:k AND h.project_id=:p""", k=key, p=pid).first())
            sql(c, "DELETE FROM knowledge_points WHERE id=:k", k=key)
        if action == "remove-point":
            require(key)
            return
        ch, sid = field(data, "chapterId"), field(data, "passageId")
        quote = field(data, "quote", 500)
        require(ch in tree and sid in sources and quote in sources[sid].content, "请引用所选当前片段的原文")
        require(sql(c, """INSERT INTO knowledge_points VALUES (:id,:ch,:s,:t,:q,100,'人工标注')
            ON CONFLICT DO NOTHING""", id=key or uuid4().hex, ch=ch, s=sid,
            t=field(data, "title"), q=quote).rowcount, "已有相同引用")
    elif action == "format":
        kind = field(data, "kind")
        q = sql(c, "SELECT * FROM review_questions WHERE project_id=:p AND id=:k FOR UPDATE",
                p=pid, k=key).first()
        require(q and q.status == "pending_review" and q.passage_id in sources, "只能修改当前待审题")
        presentation(kind, key, q.answer_text, sources[q.passage_id].content)
        if kind != q.kind:
            sql(c, """UPDATE review_questions SET kind=:kind,version=version+1,updated_at=now(),
                verdict=CASE WHEN verdict IS NOT NULL THEN jsonb_build_object('passed',false,'reason','题型变更请重审') END
                WHERE id=:k""", kind=kind, k=key)
    else:
        raise HTTPException(400, "未知操作")


def config(kind, c, pid):
    from .profiles import selected
    uid = sql(c, "SELECT user_id FROM user_projects WHERE id=:p", p=pid).scalar()
    try:
        model = selected(c, uid, "generate", pid)
        if kind == "generate":
            return model if not model.reason else None
        reviewer = selected(c, uid, "review", pid)
    except HTTPException:
        return None
    if kind == "review" and not reviewer.reason and (
            model.reason or reviewer.model.casefold() != model.model.casefold()):
        return reviewer


def panel(c, pid, sources):
    pairs = conflicts(c, pid, sources)
    excluded = blocked(pairs)
    answers = defaultdict(list)
    checks = []
    for q in sql(c, "SELECT * FROM review_questions WHERE project_id=:p", p=pid):
        if q.passage_id not in sources:
            continue
        if q.verdict:
            checks.append(dict(questionId=q.id, **q.verdict))
        if q.status == "approved" and q.passage_id not in excluded and not sources[q.passage_id].has_conflict:
            answers[q.passage_id].append((q.start_offset, q.end_offset))
    points = []
    for row in sql(c, """SELECT k.* FROM knowledge_points k JOIN chapters h ON h.id=k.chapter_id
            WHERE h.project_id=:p ORDER BY score DESC,k.id""", p=pid):
        s = sources.get(row.passage_id)
        if not s:
            continue
        covered = any(row.quote in s.content[a:b] or
                      s.content.rfind(row.quote, max(0, b-len(row.quote)), a+len(row.quote)) >= 0
                      for a, b in answers[s.id])
        points.append(dict(id=row.id, chapterId=row.chapter_id, title=row.title, passageId=s.id,
                           quote=row.quote, score=row.score, reason=row.reason, covered=covered))
    scanned = sql(c, "SELECT scanned FROM learning_state WHERE project_id=:p", p=pid).scalar() or []
    coverage = dict(total=len(points), covered=sum(x["covered"] for x in points),
                    scanned=len(set(scanned).intersection(sources)), passages=len(sources))
    jobs = [dict(r._mapping) for r in sql(c, """SELECT id,kind,
        CASE WHEN status IN ('queued','running') AND touched < now()-interval '10 minutes'
        THEN 'failed' ELSE status END AS status,total,
        total-jsonb_array_length(remaining) AS done,failed,created,message
        FROM learning_jobs WHERE project_id=:p ORDER BY created DESC""", p=pid)]
    return dict(chapters=list(chapters(c, pid).values()), points=points, conflicts=list(pairs.values()),
                coverage=coverage, checks=checks, jobs=jobs,
                modelHost=getattr(config("generate", c, pid), "host", ""),
                reviewHost=getattr(config("review", c, pid), "host", ""))


def install(router, engine, require_user, owner, lock, spans, store):
    from .jobs import schedule, launch

    @router.get("/projects/{pid}/learning")
    def read(pid: str, user=Depends(require_user)):
        with engine.connect() as c:
            owner(c, user["id"], pid)
            return panel(c, pid, corpus(c, pid))

    @router.post("/projects/{pid}/learning/{action}")
    def change(pid: str, action: str, data: dict, user=Depends(require_user)):
        uid = user["id"]
        task = None
        with engine.begin() as c:
            owner(c, uid, pid)
            sql(c, "INSERT INTO learning_state(project_id) VALUES (:p) ON CONFLICT DO NOTHING", p=pid)
            sql(c, "SELECT project_id FROM learning_state WHERE project_id=:p FOR UPDATE", p=pid)
            sources = corpus(c, pid)
            if action in ("start", "cancel", "retry"):
                task = schedule(c, pid, sources, action, data)
            else:
                manage(c, pid, sources, action, data)
            result = panel(c, pid, sources)
        if task:
            launch(engine, pid, uid, lock, spans, store, *task)
        return result
