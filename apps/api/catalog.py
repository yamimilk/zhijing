import hashlib
import json
from .database import ROOT

CATALOG_VERSION = 1


def _stable_id(prefix: str, *parts: str, length: int = 12) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:length]}"


def load():
    projects = {}
    for i, (title, groups) in enumerate(json.loads((ROOT / "demo.json").read_text(encoding="utf-8-sig"))):
        pid = f"p{i}"
        project_stable_id = _stable_id("prj", "demo", title)
        chapters, questions = [], {}
        for j, (name, _, *rows) in enumerate(groups):
            cid = f"{pid}c{j}"
            chapter_stable_id = _stable_id("chp", title, name)
            chapters.append(dict(id=cid, stableId=chapter_stable_id, title=name))
            for k, row in enumerate(rows):
                before, answer, after = row.split("|")
                source = before + answer + after
                qid = f"{cid}q{k}"
                question_stable_id = _stable_id("qst", title, name, source, answer, length=16)
                questions[qid] = dict(
                    id=qid,
                    stableId=question_stable_id,
                    version=CATALOG_VERSION,
                    chapterId=cid,
                    before=before,
                    after=after,
                    answer=answer,
                    source=source,
                    location=f"演示讲义 · {name} · 第 {k + 1} 段",
                )
        projects[pid] = dict(
            id=pid,
            stableId=project_stable_id,
            version=CATALOG_VERSION,
            title=title,
            chapters=chapters,
            questions=questions,
        )
    return projects


PROJECTS = load()
