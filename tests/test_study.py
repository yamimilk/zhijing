"""Black-box acceptance tests for P1 study, bank-management, and model APIs."""

import json
import re
from datetime import datetime, timedelta

ALLOWED_KINDS = ("cloze", "single", "multi", "judge", "short", "card")
EXAM_KINDS = ("cloze", "single", "multi", "judge", "short")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|access[_-]?key|secret|token|password|authorization|credential|private[_-]?key)",
    re.I,
)

# Question payloads must not expose the answer key before submission.
HIDDEN_QUESTION_KEYS = {
    "answer",
    "correct",
    "correctanswer",
    "rightanswer",
    "solution",
    "source",
    "location",
    "explanation",
    "analysis",
}

# All passages follow the extraction-friendly pattern already used by
# test_learning.py (a deadline phrase plus a bracketed term).
SEED_PASSAGES = (
    (
        "第一章",
        "合成条款一",
        "普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。",
    ),
    (
        "第二章",
        "合成条款二",
        "项目验收应在完成后3个工作日内申请，关键要求称为【书面验收】。",
    ),
    (
        "第三章",
        "合成条款三",
        "变更申请应在收到通知后10日内提出，审批流程称为【变更评审】。",
    ),
    (
        "第四章",
        "合成条款四",
        "异议应在收到答复后15日内提出，处理机制称为【异议复核】。",
    ),
    (
        "第五章",
        "合成条款五",
        "材料应在受理后20日内补齐，补正要求称为【一次性告知】。",
    ),
)


def _assert_error(resp, *statuses):
    allowed = statuses or tuple(range(400, 500))
    assert resp.status_code in allowed, f"expected error, got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert isinstance(body, dict), resp.text
    assert isinstance(body.get("error"), str) and body["error"], resp.text


def _assert_no_secret_leak(resp):
    text = resp.text or ""
    lowered = text.lower()
    assert "sk-" not in lowered, f"response looks like it leaks an API key: {text}"
    assert "bearer " not in lowered, f"response leaks a bearer token: {text}"
    stack = [resp.json()]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                assert not SECRET_KEY_RE.search(str(key)), (
                    f"response exposes secret-like field {key!r}: {text}"
                )
                stack.append(child)
        elif isinstance(value, list):
            stack.extend(value)


def _parse_utc_iso(value):
    assert isinstance(value, str) and value, f"invalid ISO timestamp: {value!r}"
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(text)
    assert parsed.tzinfo is not None, f"timestamp missing timezone: {value!r}"
    assert parsed.utcoffset() == timedelta(0), f"timestamp is not UTC: {value!r}"
    return parsed


def _parse_iso_lenient(value):
    assert isinstance(value, str) and value, f"invalid ISO timestamp: {value!r}"
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(text)


def _validate_workspace_summary(item):
    assert isinstance(item, dict), item
    for key in ("id", "stableId", "title", "description", "createdAt"):
        assert isinstance(item.get(key), str), f"summary.{key} must be a string: {item}"
    assert item["id"], item
    assert item["stableId"], item
    assert isinstance(item.get("version"), int) and not isinstance(item["version"], bool)
    assert (
        isinstance(item.get("passageCount"), int)
        and not isinstance(item["passageCount"], bool)
        and item["passageCount"] >= 0
    ), item
    counts = item.get("counts")
    assert isinstance(counts, dict), item
    for key in ("draft", "pending_review", "approved", "rejected", "suspended"):
        assert (
            isinstance(counts.get(key), int)
            and not isinstance(counts[key], bool)
            and counts[key] >= 0
        ), f"summary.counts.{key} must be a non-negative int: {item}"
    return item


def _project(client, title="合成学习项目"):
    resp = client.post("/api/workspace/projects", json={"title": title})
    assert resp.status_code in (200, 201), resp.text
    body = resp.json()
    assert isinstance(body.get("id"), str) and body["id"], body
    return body["id"]


def _project_list(client, archived=False):
    url = "/api/workspace/projects" + ("?archived=true" if archived else "")
    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    if archived:
        assert isinstance(body, list), f"archived projects must be a list: {body!r}"
        items = body
    elif isinstance(body, list):
        items = body
    else:
        assert isinstance(body, dict) and isinstance(body.get("projects"), list), body
        items = body["projects"]
    for item in items:
        _validate_workspace_summary(item)
    return items


def _workspace_detail(client, pid):
    resp = client.get(f"/api/workspace/projects/{pid}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body, dict), body
    assert isinstance(body.get("questions"), list), body
    return body


def _workspace_questions(client, pid):
    return _workspace_detail(client, pid)["questions"]


def _study_project(client, pid):
    resp = client.get(f"/api/projects/{pid}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body, dict), body
    assert body.get("id") == pid, body
    assert isinstance(body.get("chapters"), list), body
    assert isinstance(body.get("questions"), list), body
    return body


def _passage(client, pid, content, chapter_title="第一章", location="合成条款"):
    resp = client.post(
        f"/api/workspace/projects/{pid}/passages",
        json={
            "chapterTitle": chapter_title,
            "location": location,
            "content": content,
        },
    )
    assert resp.status_code in (200, 201), resp.text
    body = resp.json()
    assert isinstance(body.get("id"), str) and body["id"], body
    return body


def _seed_questions(client, pid, kinds):
    """Create, format and approve synthetic questions covering the given kinds."""
    assert kinds
    collected = []
    for chapter, location, content in SEED_PASSAGES:
        if len(collected) >= len(kinds):
            break
        passage = _passage(client, pid, content, chapter_title=chapter, location=location)
        extracted = client.post(
            f"/api/workspace/projects/{pid}/passages/{passage['id']}/extract"
        )
        assert extracted.status_code == 200, extracted.text
        created = extracted.json().get("created")
        assert isinstance(created, list), extracted.text
        for question in created:
            collected.append((question, passage, chapter, content))

    assert len(collected) >= len(kinds), (
        f"extraction produced only {len(collected)} questions, need {len(kinds)}"
    )

    records = []
    for index, (question, passage, chapter, content) in enumerate(collected):
        kind = kinds[index % len(kinds)]
        qid = question["id"]
        formatted = client.post(
            f"/api/workspace/projects/{pid}/learning/format",
            json={"id": qid, "kind": kind},
        )
        assert formatted.status_code == 200, formatted.text
        approved = client.post(
            f"/api/workspace/projects/{pid}/questions/{qid}/transition",
            json={"action": "approve"},
        )
        assert approved.status_code == 200, approved.text
        records.append(
            {
                "id": qid,
                "kind": kind,
                "passageId": passage["id"],
                "chapter": chapter,
                "content": content,
            }
        )
    return records


def _bank(client, pid, payload):
    return client.post(f"/api/workspace/projects/{pid}/bank", json=payload)


def _assert_export_item(item, passages):
    assert isinstance(item, dict), item
    expected = {
        "passageId",
        "quote",
        "startOffset",
        "endOffset",
        "chapterTitle",
        "keypointTitle",
        "kind",
        "reason",
    }
    assert expected.issubset(item.keys()), f"export item missing fields: {item}"
    for key in ("passageId", "quote", "chapterTitle", "keypointTitle", "kind", "reason"):
        assert isinstance(item.get(key), str), f"export item.{key} must be a string: {item}"
    assert item["passageId"] in passages, f"unknown passageId in export: {item}"
    assert item["quote"], item
    content = passages[item["passageId"]]["content"]
    assert item["quote"] in content, f"export quote not found in passage: {item}"
    start = item["startOffset"]
    end = item["endOffset"]
    assert isinstance(start, int) and not isinstance(start, bool), item
    assert isinstance(end, int) and not isinstance(end, bool), item
    assert 0 <= start < end <= len(content), f"invalid export offsets: {item}"
    assert item["kind"] in ALLOWED_KINDS, item


def _assert_import_rejected(resp):
    if 400 <= resp.status_code < 500:
        _assert_error(resp)
        return
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body, dict), body
    assert isinstance(body.get("count"), int) and not isinstance(body["count"], bool)
    assert body["count"] == 0, f"cross-project import must not create rows: {body}"
    errors = body.get("errors")
    assert isinstance(errors, list) and errors, body
    for error in errors:
        assert isinstance(error, dict), error
        assert isinstance(error.get("row"), int) and not isinstance(error["row"], bool)
        assert error["row"] >= 0
        assert isinstance(error.get("error"), str) and error["error"], error


def _answer_for(question, tag=""):
    kind = question.get("kind")
    if kind == "multi":
        return json.dumps(["A"], separators=(",", ":"))
    if kind == "single":
        return "A"
    if kind == "judge":
        return "是"
    return f"合成答案{tag}"


def _validate_session(session, expected_mode, expect_deadline):
    assert isinstance(session, dict), session
    assert isinstance(session.get("id"), str) and session["id"], session
    assert session.get("mode") == expected_mode, session
    questions = session.get("questions")
    assert isinstance(questions, list), session
    seen = set()
    for question in questions:
        assert isinstance(question, dict), question
        qid = question.get("id")
        assert isinstance(qid, str) and qid, question
        assert qid not in seen, f"duplicate question in session: {qid}"
        seen.add(qid)
        for key in question:
            assert str(key).lower() not in HIDDEN_QUESTION_KEYS, (
                f"session question leaks {key!r} before submission: {question}"
            )
    answers = session.get("answers")
    assert isinstance(answers, dict), session
    for key, value in answers.items():
        assert isinstance(key, str) and isinstance(value, str), answers
    deadline = session.get("deadline")
    deadline_dt = None
    if expect_deadline:
        assert deadline is not None, session
        deadline_dt = _parse_utc_iso(deadline)
    else:
        assert deadline is None, session
    server_now = _parse_utc_iso(session.get("serverNow"))
    if deadline_dt is not None:
        assert deadline_dt > server_now, (deadline, session.get("serverNow"))
    return session


def _validate_submit_result(result, question_ids):
    assert isinstance(result, dict), result
    total = result.get("total")
    correct = result.get("correct")
    expired = result.get("expired")
    results = result.get("results")
    assert isinstance(total, int) and not isinstance(total, bool) and total >= 0, result
    assert (
        isinstance(correct, int)
        and not isinstance(correct, bool)
        and 0 <= correct <= total
    ), result
    assert isinstance(expired, bool), result
    assert isinstance(results, list), result
    assert len(results) == total, result
    expected_ids = set(question_ids)
    assert len(expected_ids) == len(question_ids), question_ids
    seen = set()
    for item in results:
        assert isinstance(item, dict), item
        rid = item.get("id")
        assert isinstance(rid, str) and rid in expected_ids, item
        assert rid not in seen, f"duplicate result row: {rid}"
        seen.add(rid)
        assert isinstance(item.get("answer"), str), item
        assert isinstance(item.get("correct"), bool), item
        assert isinstance(item.get("source"), str), item
        assert isinstance(item.get("location"), str), item
        assert "submitted" in item, item
        assert isinstance(item.get("submitted"), (bool, str)), item
    assert seen == expected_ids, result
    return result


def _validate_history(body, allow_empty=False):
    assert isinstance(body, dict), body
    for key in ("days", "points", "attempts"):
        assert isinstance(body.get(key), list), body

    for day in body["days"]:
        assert isinstance(day, dict), day
        assert isinstance(day.get("date"), str) and DATE_RE.match(day["date"]), day
        for key in ("total", "correct"):
            value = day.get(key)
            assert isinstance(value, int) and not isinstance(value, bool) and value >= 0, day
        assert day["correct"] <= day["total"], day
        seconds = day.get("seconds")
        assert (
            isinstance(seconds, (int, float))
            and not isinstance(seconds, bool)
            and seconds >= 0
        ), day

    for point in body["points"]:
        assert isinstance(point, dict), point
        assert isinstance(point.get("title"), str), point
        for key in ("total", "correct"):
            value = point.get(key)
            assert isinstance(value, int) and not isinstance(value, bool) and value >= 0, point
        assert point["correct"] <= point["total"], point
        seconds = point.get("seconds")
        assert (
            isinstance(seconds, (int, float))
            and not isinstance(seconds, bool)
            and seconds >= 0
        ), point

    for attempt in body["attempts"]:
        assert isinstance(attempt, dict), attempt
        assert isinstance(attempt.get("title"), str), attempt
        assert isinstance(attempt.get("at"), str) and attempt["at"], attempt
        _parse_iso_lenient(attempt["at"])
        seconds = attempt.get("seconds")
        assert (
            isinstance(seconds, (int, float))
            and not isinstance(seconds, bool)
            and seconds >= 0
        ), attempt
        assert isinstance(attempt.get("correct"), bool), attempt
        assert isinstance(attempt.get("mode"), str) and attempt["mode"], attempt
        assert isinstance(attempt.get("submitted"), (bool, str)), attempt

    if not allow_empty:
        assert body["attempts"], "expected at least one history attempt"
    return body


def _validate_answer_response(body):
    assert isinstance(body, dict), body
    assert isinstance(body.get("correct"), bool), body
    assert isinstance(body.get("answer"), str), body
    assert isinstance(body.get("source"), str), body
    assert isinstance(body.get("location"), str), body
    assert isinstance(body.get("questionStableId"), str), body
    assert isinstance(body.get("version"), int) and not isinstance(body["version"], bool), body
    return body


def _submit_session(client, pid, session, tag="提交"):
    answers = {q["id"]: _answer_for(q, tag) for q in session["questions"]}
    saved = client.put(
        f"/api/projects/{pid}/sessions/{session['id']}",
        json={"answers": answers},
    )
    assert saved.status_code == 200, saved.text
    submitted = client.post(
        f"/api/projects/{pid}/sessions/{session['id']}/submit",
        json={"answers": answers},
    )
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()
    _validate_submit_result(result, [q["id"] for q in session["questions"]])
    return result


def test_project_crud_archive_restore_and_delete_confirmation(make_client):
    alice = make_client("manage_crud", "password123")
    fresh = make_client("manage_fresh", "password123")

    pid = _project(alice, "初始项目标题")
    detail = _workspace_detail(alice, pid)
    assert detail["project"]["id"] == pid
    assert detail["project"]["title"] == "初始项目标题"
    assert pid in {item["id"] for item in _project_list(alice)}

    # Update title/description while keeping the project active.
    patched = alice.patch(
        f"/api/workspace/projects/{pid}",
        json={"title": "更新后的标题", "description": "更新后的描述", "archived": False},
    )
    assert patched.status_code == 200, patched.text
    detail = _workspace_detail(alice, pid)
    assert detail["project"]["title"] == "更新后的标题"
    assert detail["project"]["description"] == "更新后的描述"

    # Archive it: active list hides it, archived list exposes it.
    archived_resp = alice.patch(
        f"/api/workspace/projects/{pid}",
        json={"title": "更新后的标题", "description": "更新后的描述", "archived": True},
    )
    assert archived_resp.status_code == 200, archived_resp.text
    assert pid not in {item["id"] for item in _project_list(alice)}
    archived = {item["id"]: item for item in _project_list(alice, archived=True)}
    assert pid in archived
    assert archived[pid]["title"] == "更新后的标题"
    assert archived[pid]["description"] == "更新后的描述"

    # A user without any current project can still load the independent archive list.
    assert _project_list(fresh, archived=True) == []

    # Restore through PATCH archived=false.
    restored = alice.patch(
        f"/api/workspace/projects/{pid}",
        json={"title": "更新后的标题", "description": "更新后的描述", "archived": False},
    )
    assert restored.status_code == 200, restored.text
    assert pid in {item["id"] for item in _project_list(alice)}
    assert pid not in {item["id"] for item in _project_list(alice, archived=True)}

    # Delete requires the exact project title as confirmation.
    target = _project(alice, "确认删除项目")
    _assert_error(alice.request("DELETE", f"/api/workspace/projects/{target}", json={}))
    _assert_error(
        alice.request("DELETE", f"/api/workspace/projects/{target}", json={"confirmTitle": "确认删除"})
    )
    _assert_error(
        alice.request("DELETE",
            f"/api/workspace/projects/{target}", json={"confirmTitle": "确认删除项目 "}
        )
    )
    assert target in {item["id"] for item in _project_list(alice)}

    deleted = alice.request("DELETE",
        f"/api/workspace/projects/{target}", json={"confirmTitle": "确认删除项目"}
    )
    assert deleted.status_code == 200, deleted.text
    assert target not in {item["id"] for item in _project_list(alice)}


def test_bank_move_edit_delete_export_import_and_duplicate_guards(make_client):
    alice = make_client("bank_ops", "password123")
    pid = _project(alice, "题库管理")
    seeds = _seed_questions(alice, pid, ["single", "multi", "judge", "short"])
    by_id = {q["id"]: q for q in _workspace_questions(alice, pid)}
    assert all(seed["id"] in by_id for seed in seeds)

    # move: changes the chapter title of selected questions only.
    moved_ids = [seeds[0]["id"], seeds[1]["id"]]
    moved = _bank(
        alice,
        pid,
        {"action": "move", "ids": moved_ids, "chapterTitle": "合并章节"},
    )
    assert moved.status_code == 200, moved.text
    by_id = {q["id"]: q for q in _workspace_questions(alice, pid)}
    for qid in moved_ids:
        assert by_id[qid]["chapterTitle"] == "合并章节"
    if len(seeds) > 2:
        assert by_id[seeds[2]["id"]]["chapterTitle"] != "合并章节"
    _assert_error(
        _bank(
            alice,
            pid,
            {"action": "move", "ids": ["missing-question"], "chapterTitle": "无"},
        )
    )

    # edit: rewrites keypoint title, reason and chapter; result is pending review.
    edited_resp = _bank(
        alice,
        pid,
        {
            "action": "edit",
            "ids": [seeds[0]["id"]],
            "chapterTitle": "修订章节",
            "keypointTitle": "修订知识点",
            "reason": "修订理由",
        },
    )
    assert edited_resp.status_code == 200, edited_resp.text
    by_id = {q["id"]: q for q in _workspace_questions(alice, pid)}
    edited = by_id[seeds[0]["id"]]
    assert edited["chapterTitle"] == "修订章节"
    assert edited["keypointTitle"] == "修订知识点"
    assert edited["reason"] == "修订理由"
    assert edited["status"] == "pending_review"
    assert edited["kind"] == seeds[0]["kind"]
    _assert_error(
        _bank(
            alice,
            pid,
            {
                "action": "edit",
                "ids": ["missing-question"],
                "chapterTitle": "x",
                "keypointTitle": "y",
                "reason": "z",
            },
        )
    )
    _assert_error(
        _bank(
            alice,
            pid,
            {"action": "unknown-action", "ids": [seeds[0]["id"]]},
        )
    )

    # export: full portable item shape, derived from project passages.
    export_resp = _bank(alice, pid, {"action": "export"})
    assert export_resp.status_code == 200, export_resp.text
    export_body = export_resp.json()
    items = export_body.get("items")
    assert isinstance(items, list) and items, export_body
    passages = {
        p["id"]: p for p in _workspace_detail(alice, pid)["passages"]
    }
    for item in items:
        _assert_export_item(item, passages)
    edited_matches = [
        item
        for item in items
        if item["chapterTitle"] == "修订章节" and item["keypointTitle"] == "修订知识点"
    ]
    assert edited_matches, f"edited question missing from export: {items}"
    assert any(
        item["reason"] == "修订理由" and item["kind"] == seeds[0]["kind"]
        for item in edited_matches
    ), edited_matches

    # import back into the original project returns {count, errors}.
    import_resp = _bank(alice, pid, {"action": "import", "items": items})
    assert import_resp.status_code == 200, import_resp.text
    imported = import_resp.json()
    assert isinstance(imported, dict), imported
    assert (
        isinstance(imported.get("count"), int)
        and not isinstance(imported["count"], bool)
        and imported["count"] >= 0
    ), imported
    errors = imported.get("errors")
    assert isinstance(errors, list), imported
    for error in errors:
        assert isinstance(error, dict), error
        assert isinstance(error.get("row"), int) and not isinstance(error["row"], bool)
        assert error["row"] >= 0
        assert isinstance(error.get("error"), str) and error["error"], error

    # Invalid rows are reported as per-row errors (or rejected with 4xx).
    bad_item = dict(items[0])
    bad_item["passageId"] = "missing-passage"
    _assert_import_rejected(
        _bank(alice, pid, {"action": "import", "items": [bad_item]})
    )

    # Repeating an import must stay within the documented response contract.
    repeated_import = _bank(alice, pid, {"action": "import", "items": items})
    if repeated_import.status_code == 200:
        repeated_body = repeated_import.json()
        assert isinstance(repeated_body.get("count"), int)
        assert isinstance(repeated_body.get("errors"), list)
    else:
        _assert_error(repeated_import)

    # delete: batch deletion requires an explicit confirmation flag on the client.
    delete_id = seeds[1]["id"]
    deleted = _bank(
        alice, pid, {"action": "delete", "ids": [delete_id], "confirm": True}
    )
    assert deleted.status_code == 200, deleted.text
    remaining = {q["id"] for q in _workspace_questions(alice, pid)}
    assert delete_id not in remaining

    # Repeating the same deletion is either rejected or an idempotent no-op.
    repeated_delete = _bank(
        alice, pid, {"action": "delete", "ids": [delete_id], "confirm": True}
    )
    if 400 <= repeated_delete.status_code < 500:
        _assert_error(repeated_delete)
    else:
        assert repeated_delete.status_code == 200, repeated_delete.text
    assert delete_id not in {q["id"] for q in _workspace_questions(alice, pid)}


def test_bank_and_study_cross_account_isolation(make_client, anon_client):
    alice = make_client("iso_alice", "password123")
    bob = make_client("iso_bob", "password123")
    pid = _project(alice, "甲项目")
    seeds = _seed_questions(alice, pid, ["single", "multi"])

    # Bob cannot read or mutate Alice's project or bank.
    _assert_error(bob.get(f"/api/workspace/projects/{pid}"))
    _assert_error(
        bob.patch(
            f"/api/workspace/projects/{pid}",
            json={"title": "篡改", "description": "", "archived": False},
        )
    )
    _assert_error(
        bob.request("DELETE",
            f"/api/workspace/projects/{pid}", json={"confirmTitle": "甲项目"}
        )
    )
    exported = _bank(alice, pid, {"action": "export"}).json()["items"]
    for payload in (
        {"action": "export"},
        {"action": "move", "ids": [seeds[0]["id"]], "chapterTitle": "越权章节"},
        {
            "action": "edit",
            "ids": [seeds[0]["id"]],
            "chapterTitle": "越权章节",
            "keypointTitle": "越权知识点",
            "reason": "越权理由",
        },
        {"action": "delete", "ids": [seeds[0]["id"]], "confirm": True},
    ):
        _assert_error(_bank(bob, pid, payload))
    by_id = {q["id"]: q for q in _workspace_questions(alice, pid)}
    assert all(seed["id"] in by_id for seed in seeds)
    assert by_id[seeds[0]["id"]]["chapterTitle"] != "越权章节"

    # Alice starts a session; Bob cannot touch any study endpoint.
    start = alice.post(
        f"/api/projects/{pid}/sessions",
        json={"mode": "exam", "count": 1, "chapterIds": [], "kinds": [], "minutes": 10},
    )
    assert start.status_code == 200, start.text
    session = start.json()["session"]
    assert session
    sid = session["id"]
    qid = session["questions"][0]["id"]
    draft = {q["id"]: _answer_for(q, "隔离") for q in session["questions"]}
    saved = alice.put(
        f"/api/projects/{pid}/sessions/{sid}", json={"answers": draft}
    )
    assert saved.status_code == 200, saved.text

    bob_pid = _project(bob, "乙项目")
    _passage(
        bob,
        bob_pid,
        "普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。",
    )
    bob_start_payload = {
        "mode": "exam",
        "count": 1,
        "chapterIds": [],
        "kinds": [],
        "minutes": 10,
    }
    _assert_error(bob.get(f"/api/projects/{pid}/sessions/current"))
    _assert_error(bob.post(f"/api/projects/{pid}/sessions", json=bob_start_payload))
    _assert_error(
        bob.put(f"/api/projects/{pid}/sessions/{sid}", json={"answers": draft})
    )
    _assert_error(
        bob.post(
            f"/api/projects/{pid}/sessions/{sid}/submit", json={"answers": draft}
        )
    )
    _assert_error(bob.get(f"/api/projects/{pid}/history"))
    _assert_error(
        bob.post(
            f"/api/projects/{pid}/questions/{qid}/answer",
            json={"answer": "A", "durationSeconds": 1},
        )
    )

    # Alice's session id cannot be used through Bob's project path either.
    _assert_error(
        bob.put(f"/api/projects/{bob_pid}/sessions/{sid}", json={"answers": draft})
    )
    _assert_error(
        bob.post(
            f"/api/projects/{bob_pid}/sessions/{sid}/submit", json={"answers": draft}
        )
    )
    bob_current = bob.get(f"/api/projects/{bob_pid}/sessions/current")
    assert bob_current.status_code == 200, bob_current.text
    assert bob_current.json().get("session") is None

    # Alice's draft must be untouched after Bob's failed attempts.
    current = alice.get(f"/api/projects/{pid}/sessions/current")
    assert current.status_code == 200, current.text
    current_body = current.json()["session"]
    assert current_body["id"] == sid
    assert current_body["answers"] == draft

    # Exported bank items only import back to the original project.
    _assert_import_rejected(
        _bank(bob, bob_pid, {"action": "import", "items": exported})
    )
    other_pid = _project(alice, "甲第二项目")
    _passage(
        alice,
        other_pid,
        "普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。",
    )
    _assert_import_rejected(
        _bank(alice, other_pid, {"action": "import", "items": exported})
    )

    # Archived projects stay private per account.
    archived_resp = alice.patch(
        f"/api/workspace/projects/{pid}",
        json={"title": "甲项目", "description": "", "archived": True},
    )
    assert archived_resp.status_code == 200, archived_resp.text
    assert pid not in {item["id"] for item in _project_list(bob, archived=True)}
    assert pid in {item["id"] for item in _project_list(alice, archived=True)}
    _assert_error(
        bob.patch(
            f"/api/workspace/projects/{pid}",
            json={"title": "甲项目", "description": "", "archived": False},
        )
    )

    # Unauthenticated requests are rejected for protected endpoints.
    _assert_error(anon_client.get(f"/api/projects/{pid}/history"))
    _assert_error(anon_client.get("/api/workspace/models"))


def test_models_presets_probe_confirmation_and_secret_protection(make_client, monkeypatch):
    for prefix in ("LLM", "REVIEW"):
        monkeypatch.setenv(f"ZHIJING_{prefix}_BASE_URL", "http://localhost:17499")
        monkeypatch.setenv(f"ZHIJING_{prefix}_MODEL", "synthetic-" + prefix)
    monkeypatch.setattr("apps.api.llm.suggest", lambda *_: (_ for _ in ()).throw(AssertionError("unexpected request")))
    alice = make_client("model_alice", "password123")

    resp = alice.get("/api/workspace/models")
    assert resp.status_code == 200, resp.text
    _assert_no_secret_leak(resp)
    body = resp.json()
    profiles = body.get("profiles")
    assert isinstance(profiles, list), body
    assert isinstance(body.get("generate"), str), body
    assert isinstance(body.get("review"), str), body
    seen = set()
    for profile in profiles:
        assert isinstance(profile, dict), profile
        for key in ("id", "title", "model", "host"):
            assert isinstance(profile.get(key), str), f"profile.{key}: {profile}"
        assert profile["id"] and profile["id"] not in seen, profile
        seen.add(profile["id"])
        assert isinstance(profile.get("configured"), bool), profile

    # Unknown preset ids and malformed payloads are rejected without mutating state.
    bad_put = alice.put(
        "/api/workspace/models",
        json={"generate": "__missing_preset__", "review": "__missing_preset__"},
    )
    _assert_error(bad_put)
    _assert_no_secret_leak(bad_put)
    after_bad = alice.get("/api/workspace/models")
    assert after_bad.status_code == 200, after_bad.text
    after_bad_body = after_bad.json()
    assert after_bad_body["generate"] == body["generate"]
    assert after_bad_body["review"] == body["review"]

    bad_types = alice.put(
        "/api/workspace/models", json={"generate": 123, "review": ["x"]}
    )
    _assert_error(bad_types)
    _assert_no_secret_leak(bad_types)

    if profiles:
        generate_id = profiles[0]["id"]
        review_id = profiles[-1]["id"]
        ok_put = alice.put(
            "/api/workspace/models",
            json={"generate": generate_id, "review": review_id},
        )
        assert ok_put.status_code == 200, ok_put.text
        _assert_no_secret_leak(ok_put)
        after = alice.get("/api/workspace/models")
        assert after.status_code == 200, after.text
        _assert_no_secret_leak(after)
        after_body = after.json()
        assert after_body["generate"] == generate_id
        assert after_body["review"] == review_id

        probe_id = next(
            (p["id"] for p in profiles if not p["configured"]), generate_id
        )
        # Probing without host confirmation must fail closed.
        probe_missing = alice.post(
            "/api/workspace/models/probe", json={"id": probe_id}
        )
        _assert_error(probe_missing)
        _assert_no_secret_leak(probe_missing)

        # A mismatched confirmation host must also fail closed (and never hit network).
        probe_wrong = alice.post(
            "/api/workspace/models/probe",
            json={
                "id": probe_id,
                "confirmedHost": "https://unconfirmed.invalid",
            },
        )
        _assert_error(probe_wrong)
        _assert_no_secret_leak(probe_wrong)

    bad_probe = alice.post(
        "/api/workspace/models/probe",
        json={
            "id": "__missing_preset__",
            "confirmedHost": "https://unconfirmed.invalid",
        },
    )
    _assert_error(bad_probe)
    _assert_no_secret_leak(bad_probe)


def test_session_validation_custom_filters_and_fewer_questions(make_client):
    alice = make_client("session_filters", "password123")
    pid = _project(alice, "组卷过滤")
    seeds = _seed_questions(
        alice, pid, ["single", "multi", "judge", "short", "cloze", "card"]
    )
    project = _study_project(alice, pid)
    project_questions = {q["id"]: q for q in project["questions"]}
    assert all(seed["id"] in project_questions for seed in seeds)

    base = {
        "mode": "exam",
        "count": 10,
        "chapterIds": [],
        "kinds": [],
        "minutes": 30,
    }
    invalid_payloads = (
        {**base, "count": 0},
        {**base, "count": 101},
        {**base, "minutes": 0},
        {**base, "minutes": 181},
        {**base, "mode": "practice"},
        {**base, "chapterIds": "not-a-list"},
        {**base, "kinds": "single"},
        {"mode": "exam", "count": 5, "chapterIds": [], "kinds": []},
    )
    for payload in invalid_payloads:
        _assert_error(alice.post(f"/api/projects/{pid}/sessions", json=payload))
    no_session = alice.get(f"/api/projects/{pid}/sessions/current")
    assert no_session.status_code == 200, no_session.text
    assert no_session.json().get("session") is None

    # Kind filter: only compatible non-card questions, fewer than requested if needed.
    single_ids = {seed["id"] for seed in seeds if seed["kind"] == "single"}
    assert single_ids and len(single_ids) < 100
    kind_start = alice.post(
        f"/api/projects/{pid}/sessions",
        json={
            "mode": "custom",
            "count": 100,
            "chapterIds": [],
            "kinds": ["single"],
            "minutes": 30,
        },
    )
    assert kind_start.status_code == 200, kind_start.text
    kind_session = kind_start.json()["session"]
    assert kind_session, kind_start.text
    _validate_session(kind_session, "custom", False)
    returned_ids = {q["id"] for q in kind_session["questions"]}
    assert returned_ids <= single_ids, returned_ids
    assert returned_ids == single_ids, (
        f"expected all {len(single_ids)} single questions, got {returned_ids}"
    )
    _submit_session(alice, pid, kind_session, "题型过滤")

    # Chapter filter: all returned questions belong to the selected chapter.
    first_non_card = next(seed for seed in seeds if seed["kind"] != "card")
    chapter_id = project_questions[first_non_card["id"]]["chapterId"]
    assert isinstance(chapter_id, str) and chapter_id
    expected_chapter_ids = {
        qid
        for qid, question in project_questions.items()
        if question.get("chapterId") == chapter_id and question.get("kind") != "card"
    }
    assert expected_chapter_ids
    chapter_start = alice.post(
        f"/api/projects/{pid}/sessions",
        json={
            "mode": "custom",
            "count": 100,
            "chapterIds": [chapter_id],
            "kinds": [],
            "minutes": 30,
        },
    )
    assert chapter_start.status_code == 200, chapter_start.text
    chapter_session = chapter_start.json()["session"]
    assert chapter_session, chapter_start.text
    _validate_session(chapter_session, "custom", False)
    chapter_returned = {q["id"] for q in chapter_session["questions"]}
    assert chapter_returned, chapter_session
    assert chapter_returned <= expected_chapter_ids, chapter_returned
    assert chapter_returned == expected_chapter_ids, (
        f"expected all {len(expected_chapter_ids)} chapter questions, got {chapter_returned}"
    )
    _submit_session(alice, pid, chapter_session, "章节过滤")


def test_exam_session_answer_hiding_draft_submit_and_duplicate_submit(make_client):
    alice = make_client("exam_life", "password123")
    pid = _project(alice, "考试流程")
    seeds = _seed_questions(
        alice, pid, ["single", "multi", "judge", "short", "cloze", "card"]
    )
    seed_map = {seed["id"]: seed for seed in seeds}
    project = _study_project(alice, pid)
    project_kinds = {q["id"]: q.get("kind") for q in project["questions"]}

    empty_current = alice.get(f"/api/projects/{pid}/sessions/current")
    assert empty_current.status_code == 200, empty_current.text
    assert empty_current.json().get("session") is None

    started = alice.post(
        f"/api/projects/{pid}/sessions",
        json={"mode": "exam", "count": 4, "chapterIds": [], "kinds": [], "minutes": 30},
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert isinstance(body, dict) and "session" in body, body
    session = body["session"]
    assert session, body
    _validate_session(session, "exam", True)
    sid = session["id"]
    qids = [q["id"] for q in session["questions"]]
    assert len(qids) == 4, qids
    assert len(set(qids)) == len(qids)
    for qid in qids:
        assert qid in seed_map, qid
        assert seed_map[qid]["kind"] != "card", qid
        assert project_kinds.get(qid) != "card", qid
    assert all(value == "" for value in session["answers"].values()), session["answers"]

    # GET current restores the same session, deadline and hidden questions.
    restored = alice.get(f"/api/projects/{pid}/sessions/current")
    assert restored.status_code == 200, restored.text
    restored_session = restored.json()["session"]
    assert restored_session
    _validate_session(restored_session, "exam", True)
    assert restored_session["id"] == sid
    assert [q["id"] for q in restored_session["questions"]] == qids
    assert restored_session["deadline"] == session["deadline"]

    # Draft save stores the full answers map and replaces older drafts.
    draft_one = {q["id"]: _answer_for(q, "草稿一") for q in restored_session["questions"]}
    put_one = alice.put(
        f"/api/projects/{pid}/sessions/{sid}", json={"answers": draft_one}
    )
    assert put_one.status_code == 200, put_one.text
    current_one = alice.get(f"/api/projects/{pid}/sessions/current").json()["session"]
    assert current_one["answers"] == draft_one

    first_question = restored_session["questions"][0]
    partial = {first_question["id"]: _answer_for(first_question, "草稿二")}
    put_two = alice.put(
        f"/api/projects/{pid}/sessions/{sid}", json={"answers": partial}
    )
    assert put_two.status_code == 200, put_two.text
    current_two = alice.get(f"/api/projects/{pid}/sessions/current").json()["session"]
    assert current_two["answers"] == partial

    final_answers = {
        q["id"]: _answer_for(q, "交卷") for q in restored_session["questions"]
    }
    put_final = alice.put(
        f"/api/projects/{pid}/sessions/{sid}", json={"answers": final_answers}
    )
    assert put_final.status_code == 200, put_final.text
    current_final = alice.get(f"/api/projects/{pid}/sessions/current").json()["session"]
    assert current_final["answers"] == final_answers

    submitted = alice.post(
        f"/api/projects/{pid}/sessions/{sid}/submit",
        json={"answers": final_answers},
    )
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()
    _validate_submit_result(result, qids)
    assert result["total"] == len(qids)
    assert result["expired"] is False
    assert {row["id"] for row in result["results"]} == set(qids)
    for row in result["results"]:
        if isinstance(row["submitted"], bool):
            assert row["submitted"] is True, row

    # After submission there is no active session to restore.
    after_submit = alice.get(f"/api/projects/{pid}/sessions/current")
    assert after_submit.status_code == 200, after_submit.text
    assert after_submit.json().get("session") is None

    history_one = alice.get(f"/api/projects/{pid}/history")
    assert history_one.status_code == 200, history_one.text
    first_history = _validate_history(history_one.json())
    attempt_count = len(first_history["attempts"])
    assert any(attempt["mode"] == "exam" for attempt in first_history["attempts"])
    assert sum(day["total"] for day in first_history["days"]) == result["total"]
    assert sum(day["correct"] for day in first_history["days"]) == result["correct"]

    # Duplicate submit must be rejected or idempotent, never double-counted.
    duplicate = alice.post(
        f"/api/projects/{pid}/sessions/{sid}/submit",
        json={"answers": final_answers},
    )
    if 400 <= duplicate.status_code < 500:
        _assert_error(duplicate)
    else:
        assert duplicate.status_code == 200, duplicate.text
        duplicate_result = duplicate.json()
        _validate_submit_result(duplicate_result, qids)
        assert duplicate_result["total"] == result["total"]
        assert duplicate_result["correct"] == result["correct"]

    history_two = alice.get(f"/api/projects/{pid}/history")
    assert history_two.status_code == 200, history_two.text
    second_history = _validate_history(history_two.json())
    assert len(second_history["attempts"]) == attempt_count
    assert sum(day["total"] for day in second_history["days"]) == result["total"]
    assert sum(day["correct"] for day in second_history["days"]) == result["correct"]


def test_history_statistics_aggregate_and_attempts(make_client):
    alice = make_client("history_stats", "password123")
    pid = _project(alice, "统计趋势")
    _seed_questions(alice, pid, ["single", "multi", "judge", "short"])

    initial = alice.get(f"/api/projects/{pid}/history")
    assert initial.status_code == 200, initial.text
    _validate_history(initial.json(), allow_empty=True)

    exam_start = alice.post(
        f"/api/projects/{pid}/sessions",
        json={"mode": "exam", "count": 2, "chapterIds": [], "kinds": [], "minutes": 20},
    )
    assert exam_start.status_code == 200, exam_start.text
    exam_session = exam_start.json()["session"]
    assert exam_session
    _validate_session(exam_session, "exam", True)
    exam_result = _submit_session(alice, pid, exam_session, "统计一")
    assert exam_result["expired"] is False

    custom_start = alice.post(
        f"/api/projects/{pid}/sessions",
        json={"mode": "custom", "count": 2, "chapterIds": [], "kinds": [], "minutes": 20},
    )
    assert custom_start.status_code == 200, custom_start.text
    custom_session = custom_start.json()["session"]
    assert custom_session
    _validate_session(custom_session, "custom", False)
    custom_result = _submit_session(alice, pid, custom_session, "统计二")
    assert custom_result["expired"] is False

    history_resp = alice.get(f"/api/projects/{pid}/history")
    assert history_resp.status_code == 200, history_resp.text
    history = _validate_history(history_resp.json())
    total_expected = exam_result["total"] + custom_result["total"]
    correct_expected = exam_result["correct"] + custom_result["correct"]
    assert sum(day["total"] for day in history["days"]) == total_expected
    assert sum(day["correct"] for day in history["days"]) == correct_expected
    assert sum(point["total"] for point in history["points"]) == total_expected
    assert sum(point["correct"] for point in history["points"]) == correct_expected
    modes = {attempt["mode"] for attempt in history["attempts"]}
    assert "exam" in modes and "custom" in modes
    assert len(history["attempts"]) >= 2


def test_ordinary_answer_records_history_and_validation(make_client):
    alice = make_client("normal_answer", "password123")
    pid = _project(alice, "普通作答")
    seeds = _seed_questions(alice, pid, ["single", "multi", "judge", "short"])
    project = _study_project(alice, pid)
    qid = seeds[0]["id"]
    assert any(q["id"] == qid for q in project["questions"])

    wrong = alice.post(
        f"/api/projects/{pid}/questions/{qid}/answer",
        json={"answer": "__definitely_wrong__", "durationSeconds": 3},
    )
    assert wrong.status_code == 200, wrong.text
    wrong_body = _validate_answer_response(wrong.json())
    assert wrong_body["correct"] is False
    correct_answer = wrong_body["answer"]
    assert isinstance(correct_answer, str) and correct_answer

    right = alice.post(
        f"/api/projects/{pid}/questions/{qid}/answer",
        json={"answer": correct_answer, "durationSeconds": 5},
    )
    assert right.status_code == 200, right.text
    right_body = _validate_answer_response(right.json())
    assert right_body["correct"] is True
    assert right_body["answer"] == correct_answer

    # Missing/unknown question and malformed payloads fail closed.
    _assert_error(
        alice.post(
            f"/api/projects/{pid}/questions/missing-question/answer",
            json={"answer": "A", "durationSeconds": 1},
        )
    )
    _assert_error(
        alice.post(
            f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "A", "durationSeconds": -1}
        )
    )
    _assert_error(
        alice.post(
            f"/api/projects/{pid}/questions/{qid}/answer",
            json={"durationSeconds": 1},
        )
    )
    _assert_error(
        alice.post(
            f"/api/projects/{pid}/questions/{qid}/answer",
            json={"answer": "A", "durationSeconds": "三"},
        )
    )

    history_resp = alice.get(f"/api/projects/{pid}/history")
    assert history_resp.status_code == 200, history_resp.text
    history = _validate_history(history_resp.json())
    assert history["attempts"]
    assert any(attempt["correct"] is True for attempt in history["attempts"])
    assert sum(day["total"] for day in history["days"]) >= 1
