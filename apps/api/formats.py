import json
import random
import re

from fastapi import HTTPException


def presentation(kind, qid, answer, source):
    if kind not in ("cloze", "single", "multi", "judge", "short", "card"):
        raise HTTPException(400, "未知题型")
    if kind in ("short", "card", "cloze"):
        return {"kind": kind}
    rng = random.Random(qid)
    correct = list(dict.fromkeys(answer)) if kind == "multi" else [answer]
    if kind == "multi" and not 2 <= len(correct) <= 12:
        raise HTTPException(400, "多选需要 2 到 12 个不同字符")
    size = 1 if kind == "multi" else len(answer)
    pool = list(dict.fromkeys(source[i:i+size] for i in range(len(source)-size+1)
                              if re.fullmatch(r"\w+", source[i:i+size])))
    others = [word for word in pool if word not in correct]
    if not others:
        raise HTTPException(400, "原文不足以构成备选项")
    if kind == "judge":
        return dict(kind=kind, proposal=rng.choice([answer, rng.choice(others)]))
    options = correct + rng.sample(others, min(3, len(others)))
    rng.shuffle(options)
    return dict(kind=kind, options=options)


def grade(q, value):
    kind = q.get("kind", "cloze")
    if kind == "multi":
        try:
            items = json.loads(value)
        except (ValueError, RecursionError):
            return False
        return (isinstance(items, list) and all(isinstance(x, str) for x in items)
                and len(items) == len(set(items)) and set(items) == set(q["answer"]))
    if kind == "judge":
        return value == ("是" if q["proposal"] == q["answer"] else "否")
    if kind == "card":
        return value == "__known__"
    return value.strip() == q["answer"]
