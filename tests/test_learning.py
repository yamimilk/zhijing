"""Black-box tests for the workspace learning-management panel API."""

PANEL_KEYS = (
    "chapters",
    "points",
    "coverage",
    "conflicts",
    "jobs",
    "checks",
    "reviewHost",
    "modelHost",
)
JOB_STATUSES = {"queued", "running", "cancelled", "failed", "completed"}
FORMAT_KINDS = ("cloze", "single", "multi", "judge", "short", "card")


def _assert_error(resp, *statuses):
    assert resp.status_code in statuses, resp.text
    body = resp.json()
    assert isinstance(body, dict)
    assert isinstance(body.get("error"), str) and body["error"]


def _validate_panel(panel):
    assert isinstance(panel, dict)
    for key in PANEL_KEYS:
        assert key in panel, f"missing panel key: {key}"

    assert isinstance(panel["chapters"], list)
    seen_chapter_ids = set()
    for chapter in panel["chapters"]:
        assert isinstance(chapter["id"], str) and chapter["id"]
        assert chapter["id"] not in seen_chapter_ids
        seen_chapter_ids.add(chapter["id"])
        assert isinstance(chapter["title"], str)
        assert chapter["parentId"] is None or isinstance(chapter["parentId"], str)
        assert isinstance(chapter["position"], int) and not isinstance(chapter["position"], bool)

    assert isinstance(panel["points"], list)
    seen_point_ids = set()
    for point in panel["points"]:
        for key in ("id", "chapterId", "title", "passageId", "quote", "reason"):
            assert isinstance(point[key], str), f"point.{key} must be a string"
        assert point["id"] and point["id"] not in seen_point_ids
        seen_point_ids.add(point["id"])
        assert isinstance(point["score"], (int, float)) and not isinstance(point["score"], bool)
        assert isinstance(point["covered"], bool)

    coverage = panel["coverage"]
    assert isinstance(coverage, dict)
    for key in ("total", "covered", "scanned", "passages"):
        assert isinstance(coverage[key], int) and coverage[key] >= 0
    assert coverage["covered"] <= coverage["total"]
    assert coverage["scanned"] <= coverage["passages"]

    assert isinstance(panel["conflicts"], list)
    for conflict in panel["conflicts"]:
        for key in (
            "id",
            "leftId",
            "rightId",
            "leftQuote",
            "rightQuote",
            "leftLocation",
            "rightLocation",
            "reason",
        ):
            assert isinstance(conflict[key], str), f"conflict.{key} must be a string"
        assert conflict["id"] and conflict["leftId"] and conflict["rightId"]

    assert isinstance(panel["jobs"], list)
    for job in panel["jobs"]:
        assert isinstance(job["id"], str) and job["id"]
        assert isinstance(job["kind"], str) and job["kind"]
        assert job["status"] in JOB_STATUSES
        for key in ("total", "done", "failed"):
            assert isinstance(job[key], int) and job[key] >= 0
        assert "created" in job and job["created"] is not None
        assert "message" in job

    assert isinstance(panel["checks"], list)
    for check in panel["checks"]:
        assert isinstance(check["questionId"], str) and check["questionId"]
        assert isinstance(check["passed"], bool)
        assert isinstance(check["reason"], str)

    assert isinstance(panel["reviewHost"], str)
    assert isinstance(panel["modelHost"], str)
    return panel


def _project(client, title="学习管理项目"):
    resp = client.post("/api/workspace/projects", json={"title": title})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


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
    return resp.json()


def _learning(client, pid):
    resp = client.get(f"/api/workspace/projects/{pid}/learning")
    assert resp.status_code == 200, resp.text
    return _validate_panel(resp.json())


def _act(client, pid, action, payload):
    resp = client.post(f"/api/workspace/projects/{pid}/learning/{action}", json=payload)
    return resp


def _ok_act(client, pid, action, payload):
    resp = _act(client, pid, action, payload)
    assert resp.status_code == 200, resp.text
    return _validate_panel(resp.json())


def _workbench_questions(client, pid):
    resp = client.get(f"/api/workspace/projects/{pid}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    questions = body.get("questions")
    assert isinstance(questions, list), f"workbench detail has no questions: {list(body)}"
    return questions


def _chapter_id(panel, title):
    matches = [ch["id"] for ch in panel["chapters"] if ch["title"] == title]
    assert matches, f"chapter {title!r} not found in {panel['chapters']}"
    return matches[0]


def test_learning_isolation_and_empty_panel(make_client):
    alice = make_client("learn_iso_a", "password123")
    bob = make_client("learn_iso_b", "password123")
    pid = _project(alice, "甲的学习项目")

    panel = _learning(alice, pid)
    assert panel["chapters"] == []
    assert panel["points"] == []
    assert panel["conflicts"] == []
    assert panel["jobs"] == []

    root = _ok_act(
        alice,
        pid,
        "chapter",
        {"title": "第一章", "parentId": None, "position": 0},
    )
    chapter_id = _chapter_id(root, "第一章")
    assert _ok_act(
        alice, pid, "chapter", {"title": "子节", "parentId": chapter_id, "position": 0}
    )

    # Bob must not read or mutate Alice's learning panel through any action.
    _assert_error(bob.get(f"/api/workspace/projects/{pid}/learning"), 404)
    for action, payload in (
        ("chapter", {"title": "越权", "parentId": None, "position": 0}),
        ("scan", {}),
        ("start", {"kind": "generate", "confirmedHost": ""}),
        ("format", {"id": "missing", "kind": "cloze"}),
    ):
        _assert_error(_act(bob, pid, action, payload), 404)

    bob_pid = _project(bob, "乙的学习项目")
    bob_panel = _learning(bob, bob_pid)
    assert bob_panel["chapters"] == []
    assert all(chapter["title"] != "越权" for chapter in bob_panel["chapters"])


def test_tree_hierarchy_move_reorder_and_cycle_rejection(make_client):
    alice = make_client("learn_tree", "password123")
    pid = _project(alice, "章节树")

    root_panel = _ok_act(
        alice, pid, "chapter", {"title": "第一章", "parentId": None, "position": 0}
    )
    root_id = _chapter_id(root_panel, "第一章")
    child_panel = _ok_act(
        alice,
        pid,
        "chapter",
        {"title": "第一节", "parentId": root_id, "position": 0},
    )
    child_id = _chapter_id(child_panel, "第一节")
    grandchild_panel = _ok_act(
        alice,
        pid,
        "chapter",
        {"title": "第一小节", "parentId": child_id, "position": 0},
    )
    grandchild_id = _chapter_id(grandchild_panel, "第一小节")
    by_id = {ch["id"]: ch for ch in grandchild_panel["chapters"]}
    assert (by_id[child_id]["parentId"], by_id[grandchild_id]["parentId"]) == (
        root_id,
        child_id,
    )
    # Self-parenting, parenting to a descendant, and nonexistent parents are rejected.
    for bad_parent in (root_id, child_id, grandchild_id, "missing-chapter"):
        _assert_error(
            _act(
                alice,
                pid,
                "chapter",
                {
                    "id": root_id,
                    "title": "第一章",
                    "parentId": bad_parent,
                    "position": 0,
                },
            ),
            400,
        )

    # Move grandchild under root and reorder siblings within the new parent.
    moved = _ok_act(
        alice,
        pid,
        "chapter",
        {
            "id": grandchild_id,
            "title": "第一小节",
            "parentId": root_id,
            "position": 1,
        },
    )
    reordered = _ok_act(
        alice, pid, "chapter", {"id": child_id, "title": "第一节", "parentId": root_id, "position": 2}
    )
    by_id = {ch["id"]: ch for ch in reordered["chapters"]}
    assert by_id[grandchild_id]["parentId"] == root_id
    assert (by_id[child_id]["position"], by_id[grandchild_id]["position"]) == (2, 1)
    assert by_id[root_id]["parentId"] is None
    assert all(isinstance(ch["id"], str) for ch in moved["chapters"])

    # Only empty nodes can be removed: root still has children.
    _assert_error(_act(alice, pid, "remove-chapter", {"id": root_id}), 400)
    _assert_error(_act(alice, pid, "remove-chapter", {"id": "missing-chapter"}), 400, 404)

    # Deleting the empty leaves succeeds.
    leaf = _ok_act(
        alice,
        pid,
        "chapter",
        {"title": "空章", "parentId": root_id, "position": 3},
    )
    empty_id = _chapter_id(leaf, "空章")
    after = _ok_act(alice, pid, "remove-chapter", {"id": empty_id})
    assert empty_id not in {ch["id"] for ch in after["chapters"]}


def test_point_quote_must_come_from_selected_passage(make_client):
    alice = make_client("learn_point", "password123")
    bob = make_client("learn_point_b", "password123")
    pid = _project(alice, "知识点校验")
    bob_pid = _project(bob, "他人项目")

    chapter_panel = _ok_act(
        alice, pid, "chapter", {"title": "期限知识点章", "parentId": None, "position": 0}
    )
    chapter_id = _chapter_id(chapter_panel, "期限知识点章")
    bob_chapter_panel = _ok_act(
        bob, bob_pid, "chapter", {"title": "乙章", "parentId": None, "position": 0}
    )
    bob_chapter_id = _chapter_id(bob_chapter_panel, "乙章")

    content_a = "普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。"
    content_b = "项目验收应在完成后3个工作日内申请。"
    passage_a = _passage(alice, pid, content_a, chapter_title="原文A", location="条款A")
    passage_b = _passage(alice, pid, content_b, chapter_title="原文B", location="条款B")
    bob_passage = _passage(bob, bob_pid, "乙的片段内容。", chapter_title="乙原文", location="乙条款")

    # Quote absent from the selected passage, or present only in another passage, is rejected.
    for quote in ("完全不存在", "3个工作日内"):
        _assert_error(
            _act(
                alice,
                pid,
                "point",
                {
                    "chapterId": chapter_id,
                    "passageId": passage_a["id"],
                    "title": "非法引文",
                    "quote": quote,
                },
            ),
            400,
        )
    # Cross-project passage/chapter references are rejected.
    _assert_error(
        _act(
            alice,
            pid,
            "point",
            {
                "chapterId": chapter_id,
                "passageId": bob_passage["id"],
                "title": "越权片段",
                "quote": "乙的片段内容",
            },
        ),
        400,
        404,
    )
    _assert_error(
        _act(
            alice,
            pid,
            "point",
            {
                "chapterId": bob_chapter_id,
                "passageId": passage_a["id"],
                "title": "越权章节",
                "quote": "7日",
            },
        ),
        400,
        404,
    )

    created_panel = _ok_act(
        alice,
        pid,
        "point",
        {
            "chapterId": chapter_id,
            "passageId": passage_a["id"],
            "title": "提交期限",
            "quote": "7日",
        },
    )
    point = created_panel["points"][0]
    assert point["quote"] == "7日"
    assert point["passageId"] == passage_a["id"]
    assert point["chapterId"] == chapter_id
    assert isinstance(point["score"], (int, float))
    assert isinstance(point["covered"], bool)

    # Updating a point keeps its id and must still satisfy quote-origin validation.
    updated_panel = _ok_act(
        alice,
        pid,
        "point",
        {
            "id": point["id"],
            "chapterId": chapter_id,
            "passageId": passage_a["id"],
            "title": "核心机制",
            "quote": "双阶段提交",
        },
    )
    updated = next(p for p in updated_panel["points"] if p["id"] == point["id"])
    assert updated["title"] == "核心机制"
    assert updated["quote"] == "双阶段提交"
    _assert_error(
        _act(
            alice,
            pid,
            "point",
            {
                "id": point["id"],
                "chapterId": chapter_id,
                "passageId": passage_a["id"],
                "title": "改坏引文",
                "quote": "不存在的引文",
            },
        ),
        400,
    )

    # A chapter containing a point is not empty and cannot be removed.
    _assert_error(_act(alice, pid, "remove-chapter", {"id": chapter_id}), 400)
    removed = _ok_act(alice, pid, "remove-point", {"id": point["id"]})
    assert point["id"] not in {p["id"] for p in removed["points"]}
    _assert_error(_act(alice, pid, "remove-point", {"id": point["id"]}), 400, 404)
    # Now empty again.
    emptied = _ok_act(alice, pid, "remove-chapter", {"id": chapter_id})
    assert chapter_id not in {ch["id"] for ch in emptied["chapters"]}


def test_full_scan_scores_detects_conflicts_and_deduplicates(make_client):
    alice = make_client("learn_scan", "password123")
    pid = _project(alice, "全量扫描")
    chapters = _ok_act(
        alice, pid, "chapter", {"title": "第一章", "parentId": None, "position": 0}
    )
    chapter1 = _chapter_id(chapters, "第一章")
    chapters = _ok_act(
        alice, pid, "chapter", {"title": "第二章", "parentId": None, "position": 1}
    )
    chapter2 = _chapter_id(chapters, "第二章")

    contents = {}
    locs = {}
    specs = [
        ("第一章", "条款一A", "普通申请应在收到通知后7日内提交。"),
        ("第一章", "条款一B", "普通申请应在收到通知后15日内提交。"),
        ("第二章", "条款二A", "质保期不得少于2年。"),
        ("第二章", "条款二B", "质保期不得少于5年。"),
    ]
    for chapter_title, location, content in specs:
        p = _passage(alice, pid, content, chapter_title=chapter_title, location=location)
        contents[p["id"]] = content
        locs[p["id"]] = location
    assert len(contents) == 4

    first = _ok_act(alice, pid, "scan", {})
    coverage = first["coverage"]
    assert coverage["passages"] == 4
    assert coverage["scanned"] == 4
    assert coverage["total"] == len(first["points"])
    assert coverage["total"] >= 4
    assert coverage["covered"] <= coverage["total"]
    assert first["points"], "scan should locally extract points from all passages"

    chapter_ids = {chapter1, chapter2}
    point_ids = [p["id"] for p in first["points"]]
    assert len(point_ids) == len(set(point_ids))
    for point in first["points"]:
        assert point["passageId"] in contents
        assert point["quote"] in contents[point["passageId"]]
        assert point["chapterId"] in chapter_ids
        assert isinstance(point["reason"], str) and point["reason"]
        assert point["score"] > 0

    def conflict_for(panel, loc_a, loc_b):
        for conflict in panel["conflicts"]:
            left = conflict["leftLocation"]
            right = conflict["rightLocation"]
            if (loc_a in left and loc_b in right) or (loc_a in right and loc_b in left):
                return conflict
        raise AssertionError(f"missing conflict between {loc_a} and {loc_b}: {panel['conflicts']}")

    conflict_a = conflict_for(first, "条款一A", "条款一B")
    conflict_b = conflict_for(first, "条款二A", "条款二B")
    assert conflict_a["id"] != conflict_b["id"]
    for conflict in (conflict_a, conflict_b):
        assert conflict["leftQuote"] and conflict["rightQuote"]
        assert conflict["reason"]

    # Re-running full scan must be idempotent: no duplicate points or conflicts.
    second = _ok_act(alice, pid, "scan", {})
    assert second["coverage"] == first["coverage"]
    assert sorted(p["id"] for p in second["points"]) == sorted(point_ids)
    assert len({p["id"] for p in second["points"]}) == len(second["points"])
    assert len(second["conflicts"]) == len(first["conflicts"])
    assert {c["id"] for c in second["conflicts"]} == {
        c["id"] for c in first["conflicts"]
    }
    assert conflict_for(second, "条款一A", "条款一B")["id"] == conflict_a["id"]
    assert conflict_for(second, "条款二A", "条款二B")["id"] == conflict_b["id"]

    # Resolving one conflict acknowledges only that conflict; the other stays active.
    resolved = _ok_act(alice, pid, "resolve", {"id": conflict_a["id"]})
    remaining_ids = {c["id"] for c in resolved["conflicts"]}
    assert conflict_a["id"] not in remaining_ids
    assert conflict_b["id"] in remaining_ids
    assert conflict_for(resolved, "条款二A", "条款二B")["id"] == conflict_b["id"]
    _assert_error(_act(alice, pid, "resolve", {"id": "missing-conflict"}), 400, 404)
    # Persisted on subsequent GET and not regenerated by a later scan.
    resent = _learning(alice, pid)
    assert conflict_a["id"] not in {c["id"] for c in resent["conflicts"]}
    assert conflict_b["id"] in {c["id"] for c in resent["conflicts"]}
    third = _ok_act(alice, pid, "scan", {})
    assert conflict_a["id"] not in {c["id"] for c in third["conflicts"]}
    assert conflict_b["id"] in {c["id"] for c in third["conflicts"]}


def test_start_rejected_when_hosts_unconfigured(make_client):
    alice = make_client("learn_nohost", "password123")
    pid = _project(alice, "缺配置拒绝")
    _passage(alice, pid, "普通申请应在收到通知后7日内提交。")
    panel = _learning(alice, pid)
    assert panel["modelHost"] == ""
    assert panel["reviewHost"] == ""
    jobs_before = list(panel["jobs"])

    # Both external actions must fail closed without creating a job when host is empty.
    _assert_error(_act(alice, pid, "start", {"kind": "generate", "confirmedHost": ""}), 400)
    _assert_error(_act(alice, pid, "start", {"kind": "review", "confirmedHost": ""}), 400)
    # A mismatched confirmation host is rejected even if a dummy value is supplied.
    _assert_error(
        _act(
            alice,
            pid,
            "start",
            {"kind": "generate", "confirmedHost": "https://unconfirmed.example"},
        ),
        400,
    )
    _assert_error(
        _act(
            alice,
            pid,
            "start",
            {"kind": "review", "confirmedHost": "https://unconfirmed.example"},
        ),
        400,
    )
    _assert_error(_act(alice, pid, "start", {"kind": "unknown", "confirmedHost": ""}), 400)
    _assert_error(_act(alice, pid, "cancel", {"id": "missing-job"}), 400, 404)
    _assert_error(
        _act(alice, pid, "retry", {"id": "missing-job", "confirmedHost": ""}), 400, 404
    )

    after = _learning(alice, pid)
    assert after["jobs"] == jobs_before
    assert after["points"] == panel["points"]


def test_question_format_switch_only_while_pending(make_client):
    alice = make_client("learn_format", "password123")
    pid = _project(alice, "题型切换")
    content = "普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。"
    passage = _passage(alice, pid, content)
    extracted = alice.post(f"/api/workspace/projects/{pid}/passages/{passage['id']}/extract")
    assert extracted.status_code == 200, extracted.text
    created = extracted.json()["created"]
    assert len(created) == 2
    qid = created[0]["id"]

    # Workbench questions expose kind; newly extracted questions are pending.
    questions = _workbench_questions(alice, pid)
    target = next(q for q in questions if q["id"] == qid)
    assert isinstance(target.get("kind"), str) and target["kind"]
    assert target["status"] == "pending_review"

    # Each supported format can be selected while the question is pending, and
    # refreshing the workbench reflects the selected kind.
    for kind in FORMAT_KINDS:
        _ok_act(alice, pid, "format", {"id": qid, "kind": kind})
        questions = _workbench_questions(alice, pid)
        target = next(q for q in questions if q["id"] == qid)
        assert target["kind"] == kind
        assert target["status"] == "pending_review"

    _assert_error(_act(alice, pid, "format", {"id": qid, "kind": "essay"}), 400)
    _assert_error(
        _act(alice, pid, "format", {"id": "missing-question", "kind": "cloze"}),
        400,
        404,
    )

    # After approval the question is no longer pending and format is locked.
    approved = alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "approve"},
    )
    assert approved.status_code == 200, approved.text
    _assert_error(_act(alice, pid, "format", {"id": qid, "kind": "single"}), 400, 409)
    questions = _workbench_questions(alice, pid)
    target = next(q for q in questions if q["id"] == qid)
    assert target["kind"] == FORMAT_KINDS[-1]
