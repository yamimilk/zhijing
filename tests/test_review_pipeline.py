from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from apps.api.database import ROOT, upgrade, user_progress


def _assert_error(resp, status):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert isinstance(body, dict)
    assert isinstance(body.get("error"), str) and body["error"]


def test_programmatic_evidence_verification_gate(make_client):
    alice = make_client("rev_gate", "password123")
    proj = alice.post("/api/workspace/projects", json={"title": "证据校验项目"}).json()
    pid = proj["id"]
    passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "第一章", "content": "普通申请应在收到通知后7日内提交。"},
    ).json()
    sid = passage["id"]

    # Out of bounds, reversed, whitespace, and context-too-short are rejected with 400
    for start, end in ((-1, 2), (5, 5), (6, 4), (0, 99), (0, len(passage["content"]))):
        _assert_error(
            alice.post(
                f"/api/workspace/projects/{pid}/questions",
                json={
                    "passageId": sid,
                    "keypointTitle": "非法区间",
                    "startOffset": start,
                    "endOffset": end,
                },
            ),
            400,
        )

    # Whitespace-padded answer rejected
    ws_passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "第一章", "content": "示例文本 A B 结束文本。"},
    ).json()
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/questions",
            json={
                "passageId": ws_passage["id"],
                "keypointTitle": "含空白边界",
                "startOffset": 4,
                "endOffset": 7,
            },
        ),
        400,
    )

    # Answer exceeding practice API limit (8192 chars) is rejected at evidence gate
    long_content = "前缀上下文" + ("甲" * 8193) + "后缀上下文"
    long_passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "超长", "content": long_content},
    ).json()
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/questions",
            json={
                "passageId": long_passage["id"],
                "keypointTitle": "超长答案",
                "startOffset": 5,
                "endOffset": 5 + 8193,
            },
        ),
        400,
    )


def test_rule_extraction_and_gap_stop(make_client):
    alice = make_client("rev_extract", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "规则抽题"}).json()["id"]

    # Evidence-insufficient sentence stops extraction and returns explicit gapReason
    plain = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "背景", "content": "这是一段没有明确定义或数字限定的背景说明文字。"},
    ).json()
    gap = alice.post(f"/api/workspace/projects/{pid}/passages/{plain['id']}/extract")
    assert gap.status_code == 200
    assert gap.json()["created"] == []
    assert isinstance(gap.json()["gapReason"], str) and "停止出题" in gap.json()["gapReason"]

    # Verifiable synthetic sentence extracts candidates idempotently
    rich = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={
            "chapterTitle": "期限与术语",
            "location": "合成条款 · 第 1 条",
            "content": "普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。",
        },
    ).json()
    ex1 = alice.post(f"/api/workspace/projects/{pid}/passages/{rich['id']}/extract")
    assert ex1.status_code == 200
    created = ex1.json()["created"]
    assert len(created) == 2
    answers = {q["answer"] for q in created}
    assert answers == {"7日", "双阶段提交"}
    for q in created:
        assert q["before"] + q["answer"] + q["after"] == rich["content"]
        assert q["status"] == "pending_review"
        assert q["publishable"] is True

    # Second extract is idempotent (skips already-extracted spans)
    ex2 = alice.post(f"/api/workspace/projects/{pid}/passages/{rich['id']}/extract")
    assert ex2.status_code == 200
    assert ex2.json()["created"] == []
    assert ex2.json()["skipped"] == 2


def test_review_state_machine_and_practice_lifecycle(make_client):
    alice = make_client("rev_flow", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "状态机项目"}).json()["id"]
    content = "普通申请应在收到通知后7日内提交。"
    passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "期限", "location": "第 1 页", "content": content},
    ).json()
    start = content.index("7日")
    end = start + len("7日")

    # Create as draft
    q = alice.post(
        f"/api/workspace/projects/{pid}/questions",
        json={
            "passageId": passage["id"],
            "keypointTitle": "普通申请期限",
            "startOffset": start,
            "endOffset": end,
            "submitForReview": False,
        },
    ).json()
    qid = q["id"]
    assert q["status"] == "draft"

    # Cannot jump draft -> approved directly
    _assert_error(
        alice.post(f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "approve"}),
        400,
    )

    # Draft is NOT exposed in practice API
    detail_before = alice.get(f"/api/projects/{pid}").json()
    assert detail_before["isDemo"] is False
    assert detail_before["questions"] == []
    _assert_error(alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"}), 404)

    # Submit -> pending_review -> approve
    sub = alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "submit", "note": "提交审核"},
    )
    assert sub.status_code == 200 and sub.json()["status"] == "pending_review"
    _assert_error(alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"}), 404)

    app = alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "approve", "note": "原文核对一致"},
    )
    assert app.status_code == 200 and app.json()["status"] == "approved"
    assert len(app.json()["auditLogs"]) == 3

    # Now live in /api/projects and /api/projects/{pid} (answer hidden before submission)
    summary = next(p for p in alice.get("/api/projects").json() if p["id"] == pid)
    assert (summary["isDemo"], summary["total"], summary["done"]) == (False, 1, 0)
    detail_live = alice.get(f"/api/projects/{pid}").json()
    assert len(detail_live["questions"]) == 1
    assert "answer" not in detail_live["questions"][0]

    ans = alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"})
    assert ans.status_code == 200
    assert ans.json()["correct"] is True
    assert ans.json()["source"] == content
    assert ans.json()["location"] == "第 1 页"

    # Suspend removes from practice immediately
    sus = alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "suspend", "note": "存在例外争议"},
    )
    assert sus.status_code == 200 and sus.json()["status"] == "suspended"
    assert alice.get(f"/api/projects/{pid}").json()["questions"] == []
    _assert_error(alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"}), 404)


def test_conflict_auto_suspends_and_blocks_publish(make_client):
    alice = make_client("rev_conflict", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "冲突拦截"}).json()["id"]
    passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "通则", "content": "普通申请应在收到通知后7日内提交。"},
    ).json()
    ex = alice.post(f"/api/workspace/projects/{pid}/passages/{passage['id']}/extract").json()
    qid = ex["created"][0]["id"]
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "approve"}
    ).status_code == 200

    # Mark passage conflict -> auto-suspends dependent approved question
    conf = alice.put(
        f"/api/workspace/projects/{pid}/passages/{passage['id']}/conflict",
        json={"hasConflict": True, "conflictNote": "附录新增试点例外"},
    )
    assert conf.status_code == 200
    assert conf.json()["suspendedCount"] == 1
    assert alice.get(f"/api/projects/{pid}").json()["questions"] == []

    # Even after reopening to pending_review, approve MUST be blocked while conflict remains
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "reopen"}
    ).status_code == 200
    _assert_error(
        alice.post(f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "approve"}),
        400,
    )

    # Resolving conflict allows approval again
    assert alice.put(
        f"/api/workspace/projects/{pid}/passages/{passage['id']}/conflict",
        json={"hasConflict": False},
    ).status_code == 200
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "approve"}
    ).status_code == 200


def test_revise_bumps_version_preserves_star_resets_answer(make_client):
    alice = make_client("rev_ver", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "版本修订"}).json()["id"]
    content = "数据库事务具有原子性、一致性、隔离性和持久性四个基本特性。"
    passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "事务", "content": content},
    ).json()
    s1 = content.index("持久性")
    q = alice.post(
        f"/api/workspace/projects/{pid}/questions",
        json={
            "passageId": passage["id"],
            "keypointTitle": "事务特性",
            "startOffset": s1,
            "endOffset": s1 + len("持久性"),
            "submitForReview": True,
        },
    ).json()
    qid = q["id"]
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "approve"}
    ).status_code == 200

    # Answer and star v1
    assert alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "持久性"}).json()["correct"] is True
    assert alice.put(f"/api/projects/{pid}/questions/{qid}/star", json={"star": True}).status_code == 200

    # Revise cloze span to "隔离性" -> version becomes 2, resets to pending_review
    s2 = content.index("隔离性")
    rev = alice.patch(
        f"/api/workspace/projects/{pid}/questions/{qid}",
        json={"startOffset": s2, "endOffset": s2 + len("隔离性"), "note": "改考隔离性"},
    )
    assert rev.status_code == 200
    assert rev.json()["version"] == 2
    assert rev.json()["status"] == "pending_review"
    assert alice.get(f"/api/projects/{pid}").json()["questions"] == []

    # Stale approval referencing old version=1 MUST be rejected with 409
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/questions/{qid}/transition",
            json={"action": "approve", "expectedVersion": 1},
        ),
        409,
    )

    # Re-approve v2 with matching expectedVersion=2 -> star is preserved while done/wrong reset for v2
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "approve", "expectedVersion": 2},
    ).status_code == 200
    q_live = alice.get(f"/api/projects/{pid}").json()["questions"][0]
    assert (q_live["version"], q_live["done"], q_live["wrong"], q_live["star"]) == (2, False, False, True)


def test_cross_user_workspace_isolation_and_delete_cleanup(engine, make_client):
    alice = make_client("rev_alice", "password123")
    bob = make_client("rev_bob", "password123")

    pid = alice.post("/api/workspace/projects", json={"title": "甲专属项目"}).json()["id"]
    passage = alice.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": "专属", "content": "普通申请应在收到通知后7日内提交。"},
    ).json()
    qid = alice.post(f"/api/workspace/projects/{pid}/passages/{passage['id']}/extract").json()["created"][0]["id"]
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "approve"}
    ).status_code == 200
    assert alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"}).status_code == 200

    # Bob cannot see or touch Alice's project/passage/question anywhere
    assert all(p["id"] != pid for p in bob.get("/api/projects").json())
    assert bob.get("/api/workspace/projects").json() == []
    _assert_error(bob.get(f"/api/projects/{pid}"), 404)
    _assert_error(bob.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"}), 404)
    _assert_error(bob.get(f"/api/workspace/projects/{pid}"), 404)
    _assert_error(
        bob.post(f"/api/workspace/projects/{pid}/passages/{passage['id']}/extract"),
        404,
    )
    _assert_error(
        bob.post(f"/api/workspace/projects/{pid}/questions/{qid}/transition", json={"action": "suspend"}),
        404,
    )
    _assert_error(bob.delete(f"/api/workspace/projects/{pid}"), 404)

    # Deleting Alice's passage removes dependent questions AND cleans user_progress
    deleted = alice.delete(f"/api/workspace/projects/{pid}/passages/{passage['id']}")
    assert deleted.status_code == 200 and deleted.json()["removedQuestions"] == 1
    with engine.connect() as conn:
        leftover = conn.execute(
            sa.select(user_progress).where(user_progress.c.project_stable_id == pid)
        ).fetchall()
    assert leftover == []


def test_migration_003_downgrade_and_reupgrade(engine, make_client):
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "002")
    upgrade(engine)
    alice = make_client("after_003", "password123")
    resp = alice.post("/api/workspace/projects", json={"title": "迁移复验"})
    assert resp.status_code == 201
