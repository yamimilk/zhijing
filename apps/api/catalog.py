import json
from .database import ROOT


def load():
    projects = {}
    for i, (title, groups) in enumerate(json.loads((ROOT / "demo.json").read_text(encoding="utf-8-sig"))):
        pid = f"p{i}"
        chapters, questions = [], {}
        for j, (name, _, *rows) in enumerate(groups):
            cid = f"{pid}c{j}"
            chapters.append(dict(id=cid, title=name))
            for k, row in enumerate(rows):
                before, answer, after = row.split("|")
                qid = f"{cid}q{k}"
                questions[qid] = dict(id=qid, chapterId=cid, before=before, after=after,
                                      answer=answer, source=before + answer + after,
                                      location=f"演示讲义 · {name} · 第 {k + 1} 段")
        projects[pid] = dict(id=pid, title=title, chapters=chapters, questions=questions)
    return projects


PROJECTS = load()
