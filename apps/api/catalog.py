import json
from .database import ROOT

CATALOG_VERSION = 1


def load(raw=None):
    data = json.loads((ROOT / "demo.json").read_text(encoding="utf-8-sig")) if raw is None else raw
    projects = {}
    seen_project_stable = set()
    for i, entry in enumerate(data):
        pid = f"p{i}"
        project_stable_id = entry["stableId"]
        if not project_stable_id or project_stable_id in seen_project_stable:
            raise ValueError(f"Duplicate or empty project stableId: {project_stable_id}")
        seen_project_stable.add(project_stable_id)
        project_version = int(entry.get("version", CATALOG_VERSION))
        title = entry["title"]

        chapters, questions = [], {}
        seen_chapter_stable = set()
        seen_question_stable = set()
        for j, ch in enumerate(entry["chapters"]):
            cid = f"{pid}c{j}"
            chapter_stable_id = ch["stableId"]
            if not chapter_stable_id or chapter_stable_id in seen_chapter_stable:
                raise ValueError(f"Duplicate or empty chapter stableId: {chapter_stable_id}")
            seen_chapter_stable.add(chapter_stable_id)
            name = ch["title"]
            chapters.append(dict(id=cid, stableId=chapter_stable_id, title=name))

            for k, row in enumerate(ch["questions"]):
                question_stable_id = row["stableId"]
                if not question_stable_id or question_stable_id in seen_question_stable:
                    raise ValueError(f"Duplicate or empty question stableId: {question_stable_id}")
                seen_question_stable.add(question_stable_id)
                question_version = int(row.get("version", project_version))
                before, answer, after = row["text"].split("|")
                source = before + answer + after
                qid = f"{cid}q{k}"
                questions[qid] = dict(
                    id=qid,
                    stableId=question_stable_id,
                    version=question_version,
                    chapterId=cid,
                    before=before,
                    after=after,
                    answer=answer,
                    source=source,
                    location=row.get("location", f"演示讲义 · {name} · 第 {k + 1} 段"),
                )
        projects[pid] = dict(
            id=pid,
            stableId=project_stable_id,
            version=project_version,
            title=title,
            chapters=chapters,
            questions=questions,
        )
    return projects


PROJECTS = load()
