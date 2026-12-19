"""Classify current document revisions and import source-backed questions."""
from collections import Counter
import re

from fastapi import Depends, HTTPException
import sqlalchemy as sa

from .auth import now_utc
from .database import source_documents as docs, source_passages as passages, review_questions
from .review import content_hash, new_passage_id, verify_cloze_evidence

PREFIX = "试卷拆题 · "


def assemble(rows):
    pages = [p.content.splitlines() for p in rows]
    if len(pages) > 1 and all(re.search(r"第 \d+ 页", p.location) for p in rows):
        headers = Counter(lines[0] for lines in pages if lines)
        for i, lines in enumerate(pages, 1):
            if lines and headers[lines[0]] > len(pages) / 2 and not re.search(r"问题|试题|答案", lines[0]):
                header = lines.pop(0)
                if "OCR" in rows[i-1].location and ".com" in header.lower():
                    # Ignore isolated watermark fragments only with a repeated matching URL.
                    lines[:] = [x for x in lines if not (
                        (x in ("om", "com") or re.fullmatch(r"[a-z]{5,}", x))
                        and x in header)]
                    if i == len(pages) and any(re.match(r"(?:微信公众[号平台]|.{0,4}店铺[:：])", x)
                                               for x in lines[-6:]):
                        for j in range(max(0, len(lines)-7), len(lines)):
                            if "." in lines[j] and lines[j] in header:
                                del lines[j:]
                                break
            if lines and lines[-1].strip() == str(i):
                lines.pop()
    return "\n".join("\n".join(lines) for lines in pages)


def install(router, engine, require_user, store):
    path = "/projects/{pid}/documents/{did}/exam"

    def process(c, uid, pid, did, version=None):
        write = version is not None
        from .exam import analyze
        doc = c.execute(sa.select(docs).where(
            docs.c.id == did, docs.c.project_id == pid, docs.c.user_id == uid
        ).with_for_update()).first()
        if not doc:
            raise HTTPException(404, "未找到资料")
        if write and version != doc.version:
            raise HTTPException(409, "原件已更新，请重新预览")
        rows = c.execute(sa.select(passages).where(
            passages.c.document_id == did, passages.c.version == doc.version,
            passages.c.project_id == pid, passages.c.user_id == uid
        ).order_by(passages.c.created_at, passages.c.id).with_for_update()).all()
        raw = [p for p in rows if not p.location.startswith(PREFIX)]
        if len(raw) != doc.passage_count:
            raise HTTPException(409, "资料片段不完整，请重新上传")
        if write and len(raw) != len(rows):
            raise HTTPException(409, "该版本已拆题，请在题库中查看")
        if len({p.created_at for p in raw}) != len(raw):
            if all(re.search(r"第 (\d+) 页", p.location) for p in raw):
                raw.sort(key=lambda p: int(re.search(r"第 (\d+) 页", p.location)[1]))
            elif write:
                raise HTTPException(409, "旧版资料顺序不确定，请重新上传")
        text = assemble(raw)
        if len(text) > 200000 or text.count("\n") > 10000:
            raise HTTPException(413, "请将试卷拆分为较小文件")
        result = analyze(text)
        if len(result["items"]) > 500:
            raise HTTPException(413, "请分批上传，每份最多 500 题")
        # A cleaned preview must not promise an answer that cannot be
        # highlighted as one contiguous span in the original passages.
        original = "\n".join(p.content for p in raw)
        for item in result["items"]:
            if item["answer"] not in original:
                item["answer"] = ""
        if result["items"] and not any(x["answer"] for x in result["items"]):
            result["type"] = "exam"
        if not write:
            return dict(result, version=doc.version, imported=len(raw) != len(rows))
        items = [x for x in result["items"] if x["answer"].strip()]
        if not 0 < len(items) <= 500:
            raise HTTPException(400, "需有 1 至 500 道可定位答案的题目")
        if any(p.has_conflict and p.conflict_note != doc.parse_error for p in raw):
            raise HTTPException(409, "请先处理原文冲突")
        risk = any(p.has_conflict for p in raw)
        for index, item in enumerate(items, 1):
            answer = item["answer"]
            prefix = item["question"].strip() + "\n【参考答案】\n"
            body = prefix + answer
            evidence = verify_cloze_evidence(body, len(prefix), len(body))
            if not evidence["publishable"] or answer not in original or len(body) > 20000:
                raise HTTPException(409, "题目过长或原文证据不足，已停止导入")
            title = item["title"][:120]
            row = c.execute(passages.insert().values(
                id=new_passage_id(), user_id=uid, project_id=pid, document_id=did,
                version=doc.version, chapter_title=doc.filename[:120],
                location=f"{PREFIX}{index} · {title}", content=body, source_hash=content_hash(body),
                has_conflict=risk, conflict_note=doc.parse_error if risk else "", created_at=now_utc()
            ).returning(passages)).first()
            candidate = dict(**evidence, startOffset=len(prefix), endOffset=len(body),
                             keypointTitle=title, reason="试卷原文拆题，请核对原件")
            q = store(c, row, uid, [candidate], "import_bank")[0]
            c.execute(review_questions.update().where(review_questions.c.id == q["id"]).values(
                kind="short", verdict=dict(passed=False, reason="导入题需独立审核")))
        return dict(count=len(items))

    @router.get(path)
    def preview(pid: str, did: str, user=Depends(require_user)):
        with engine.begin() as c:
            return process(c, user["id"], pid, did)

    @router.post(path)
    def confirm(pid: str, did: str, version: int, user=Depends(require_user)):
        with engine.begin() as c:
            return process(c, user["id"], pid, did, version)
