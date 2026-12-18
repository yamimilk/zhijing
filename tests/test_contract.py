from copy import deepcopy
from datetime import timedelta
import json
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from apps.api.auth import now_utc
from apps.api.catalog import load as load_catalog
from apps.api.database import ROOT, sessions, user_progress
from apps.api.main import create_app

ANSWER_URL = "/api/projects/p0/questions/p0c0q0/answer"
STAR_URL = "/api/projects/p0/questions/p0c0q0/star"


def _project(client, project_id="p0"):
    resp = client.get(f"/api/projects/{project_id}")
    assert resp.status_code == 200
    return resp.json()


def _question(client, project_id="p0", question_id="p0c0q0"):
    questions = _project(client, project_id)["questions"]
    return next(q for q in questions if q["id"] == question_id)


def _assert_error(resp, status):
    assert resp.status_code == status
    body = resp.json()
    assert isinstance(body, dict)
    assert isinstance(body.get("error"), str)


def test_projects_list_contract(client):
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    projects = resp.json()
    assert isinstance(projects, list)
    required = {"id", "stableId", "version", "title", "total", "done", "wrong", "star"}
    for project in projects:
        assert isinstance(project, dict) and required <= project.keys()
        assert isinstance(project["id"], str)
        assert isinstance(project["stableId"], str) and project["stableId"].startswith("prj_")
        assert isinstance(project["version"], int) and not isinstance(project["version"], bool)
        assert project["version"] >= 1
        assert isinstance(project["title"], str)
        for key in ("total", "done", "wrong", "star"):
            assert isinstance(project[key], int) and not isinstance(project[key], bool)
            assert project[key] >= 0

    assert {"p0", "p1"} <= {project["id"] for project in projects}
    by_id = {project["id"]: project for project in projects}
    assert by_id["p0"]["stableId"] == "prj_084d6408bd7c"
    assert by_id["p1"]["stableId"] == "prj_91ca73de1dd7"


def test_project_detail_contract(client):
    detail = _project(client, "p0")
    assert detail["id"] == "p0"
    assert isinstance(detail["stableId"], str) and detail["stableId"].startswith("prj_")
    assert isinstance(detail["version"], int) and detail["version"] >= 1
    assert isinstance(detail["title"], str)
    assert isinstance(detail["chapters"], list)
    for chapter in detail["chapters"]:
        assert isinstance(chapter, dict)
        assert isinstance(chapter["id"], str)
        assert isinstance(chapter["stableId"], str) and chapter["stableId"].startswith("chp_")
        assert isinstance(chapter["title"], str)
    chapter_ids = {chapter["id"] for chapter in detail["chapters"]}
    assert isinstance(detail["questions"], list)
    for question in detail["questions"]:
        assert isinstance(question, dict)
        for key in ("id", "stableId", "version", "chapterId", "before", "after", "done", "wrong", "star"):
            assert key in question
        assert isinstance(question["id"], str)
        assert isinstance(question["stableId"], str) and question["stableId"].startswith("qst_")
        assert isinstance(question["version"], int) and question["version"] >= 1
        assert isinstance(question["chapterId"], str)
        assert question["chapterId"] in chapter_ids
        assert isinstance(question["before"], str)
        assert isinstance(question["after"], str)
        assert isinstance(question["done"], bool)
        assert isinstance(question["wrong"], bool)
        assert isinstance(question["star"], bool)
    assert "p0c0q0" in {question["id"] for question in detail["questions"]}


def test_answer_contract(client):
    resp = client.post(ANSWER_URL, json={"answer": ""})
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("correct") is False
    for key in ("answer", "source", "location", "questionStableId"):
        assert isinstance(body.get(key), str)
    assert body["questionStableId"].startswith("qst_")
    assert isinstance(body.get("version"), int) and body["version"] >= 1
    correct_answer = body["answer"]
    assert correct_answer

    resp = client.post(ANSWER_URL, json={"answer": correct_answer})
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("correct") is True
    for key in ("answer", "source", "location", "questionStableId"):
        assert isinstance(body.get(key), str)


def test_star_contract(client):
    original = _question(client)["star"]
    target = not original

    resp = client.put(STAR_URL, json={"star": target})
    assert resp.status_code == 200
    assert resp.json().get("star") is target
    assert _question(client)["star"] is target

    resp = client.put(STAR_URL, json={"star": original})
    assert resp.status_code == 200
    assert resp.json().get("star") is original
    assert _question(client)["star"] is original


@pytest.mark.parametrize("bad_star", ["true", "false", "yes", "1", 1, 0, None, []])
def test_star_rejects_non_boolean(client, bad_star):
    original = _question(client)["star"]
    _assert_error(client.put(STAR_URL, json={"star": bad_star}), 400)
    assert _question(client)["star"] == original


def test_answer_rejects_wrong_type_and_bad_json_without_writing(client):
    before_project = _project(client)
    before_question = _question(client)

    for payload in ({"answer": 123}, {"answer": ["A"]}, {"answer": None}):
        _assert_error(client.post(ANSWER_URL, json=payload), 400)

    _assert_error(
        client.post(
            ANSWER_URL,
            content="{not valid json",
            headers={"Content-Type": "application/json"},
        ),
        400,
    )

    assert _project(client) == before_project
    assert _question(client) == before_question


def test_cross_project_question_returns_404(client):
    before = _question(client)
    _assert_error(
        client.post("/api/projects/p1/questions/p0c0q0/answer", json={"answer": ""}),
        404,
    )
    _assert_error(
        client.put("/api/projects/p1/questions/p0c0q0/star", json={"star": True}),
        404,
    )
    assert _question(client) == before


def test_unauthenticated_access_returns_401(anon_client):
    _assert_error(anon_client.get("/api/auth/me"), 401)
    _assert_error(anon_client.get("/api/projects"), 401)
    _assert_error(anon_client.get("/api/projects/p0"), 401)
    _assert_error(anon_client.post(ANSWER_URL, json={"answer": ""}), 401)
    _assert_error(anon_client.put(STAR_URL, json={"star": True}), 401)
    assert anon_client.post("/api/auth/claim-demo").status_code == 404


def test_register_login_logout_and_validation(make_client):
    anon = make_client()
    for bad in (
        {"username": "ab", "password": "password123"},
        {"username": "bad user", "password": "password123"},
        {"username": "valid_user", "password": "123"},
        {"username": 123, "password": "password123"},
    ):
        _assert_error(anon.post("/api/auth/register", json=bad), 400)

    reg = anon.post(
        "/api/auth/register",
        json={"username": "Alice_01", "password": "secret123", "displayName": "爱丽丝"},
    )
    assert reg.status_code == 201
    user = reg.json()["user"]
    assert user["username"] == "alice_01"
    assert user["displayName"] == "爱丽丝"
    assert user["id"].startswith("usr_")

    # Duplicate username (case-insensitive) returns 409
    other = make_client()
    _assert_error(
        other.post("/api/auth/register", json={"username": "alice_01", "password": "another123"}),
        409,
    )

    # Logout invalidates session immediately
    out = anon.post("/api/auth/logout")
    assert out.status_code == 200
    assert out.json() == {"ok": True}
    _assert_error(anon.get("/api/auth/me"), 401)
    _assert_error(anon.get("/api/projects"), 401)

    # Wrong password and unknown user both return 401
    _assert_error(anon.post("/api/auth/login", json={"username": "alice_01", "password": "wrong"}), 401)
    _assert_error(anon.post("/api/auth/login", json={"username": "nobody_99", "password": "wrong"}), 401)

    # Forged cookie is rejected without emitting Set-Cookie (avoids wiping another session on race)
    forged = anon.get("/api/projects", headers={"Cookie": "zhijing_session=forged-token"})
    _assert_error(forged, 401)
    assert "set-cookie" not in forged.headers

    # Re-login succeeds
    login = anon.post("/api/auth/login", json={"username": "ALICE_01", "password": "secret123"})
    assert login.status_code == 200
    assert login.json()["user"]["id"] == user["id"]
    assert anon.get("/api/auth/me").status_code == 200


def test_multi_user_isolation_and_stable_id_persistence(engine, make_client):
    alice = make_client("alice_iso", "pass1234", "甲")
    bob = make_client("bob_iso", "pass1234", "乙")

    # Alice answers p0c0q0 wrong and stars p0c0q0 + p0c0q1
    r_wrong = alice.post(ANSWER_URL, json={"answer": "错误答案"})
    assert r_wrong.status_code == 200
    correct_answer = r_wrong.json()["answer"]
    expected_stable_id = r_wrong.json()["questionStableId"]
    assert alice.put(STAR_URL, json={"star": True}).status_code == 200
    assert alice.put("/api/projects/p0/questions/p0c0q1/star", json={"star": True}).status_code == 200

    # Bob answers p0c0q0 right and stars p1c0q0
    r_right = bob.post(ANSWER_URL, json={"answer": correct_answer})
    assert r_right.status_code == 200
    assert r_right.json()["correct"] is True
    assert r_right.json()["questionStableId"] == expected_stable_id
    assert bob.put("/api/projects/p1/questions/p1c0q0/star", json={"star": True}).status_code == 200

    alice_projects = {p["id"]: p for p in alice.get("/api/projects").json()}
    bob_projects = {p["id"]: p for p in bob.get("/api/projects").json()}

    assert (alice_projects["p0"]["done"], alice_projects["p0"]["wrong"], alice_projects["p0"]["star"]) == (1, 1, 2)
    assert (alice_projects["p1"]["done"], alice_projects["p1"]["wrong"], alice_projects["p1"]["star"]) == (0, 0, 0)
    assert (bob_projects["p0"]["done"], bob_projects["p0"]["wrong"], bob_projects["p0"]["star"]) == (1, 0, 0)
    assert (bob_projects["p1"]["done"], bob_projects["p1"]["wrong"], bob_projects["p1"]["star"]) == (0, 0, 1)

    with engine.connect() as conn:
        stored = conn.execute(
            sa.select(user_progress.c.question_stable_id, user_progress.c.question_version)
            .where(user_progress.c.question_stable_id == expected_stable_id)
        ).fetchall()
    assert len(stored) == 2
    assert all(row.question_stable_id == expected_stable_id and row.question_version == 1 for row in stored)


def test_stable_id_survives_reorder_insert_and_real_content_revision(engine):
    raw_v1 = json.loads((ROOT / "demo.json").read_text(encoding="utf-8-sig"))
    catalog_v1 = load_catalog(raw_v1)

    with TestClient(create_app(engine, catalog=catalog_v1)) as client:
        assert client.post(
            "/api/auth/register", json={"username": "stable_u", "password": "password123"}
        ).status_code == 201
        orig_detail = client.get("/api/projects/p0").json()
        q0_stable = orig_detail["questions"][0]["stableId"]
        q1_stable = orig_detail["questions"][1]["stableId"]

        # Answer q0 wrong and star it; leave q1 untouched
        resp = client.post(ANSWER_URL, json={"answer": "错误答案"})
        assert resp.status_code == 200
        assert client.put(STAR_URL, json={"star": True}).status_code == 200

    # 1) Mutate raw catalog JSON: insert a new question at index 0 and swap q0 & q1, then load via catalog.load()
    raw_reordered = deepcopy(raw_v1)
    db_qs = raw_reordered[0]["chapters"][0]["questions"]
    inserted = {
        "stableId": "qst_inserted_00000001",
        "version": 1,
        "text": "新增题目：|新答案|。",
    }
    raw_reordered[0]["chapters"][0]["questions"] = [inserted, db_qs[1], db_qs[0], *db_qs[2:]]
    catalog_reordered = load_catalog(raw_reordered)

    with TestClient(create_app(engine, catalog=catalog_reordered)) as client:
        assert client.post(
            "/api/auth/login", json={"username": "stable_u", "password": "password123"}
        ).status_code == 200
        after = client.get("/api/projects/p0").json()["questions"]
        by_stable = {q["stableId"]: q for q in after}

        assert by_stable["qst_inserted_00000001"]["id"] == "p0c0q0"
        assert (
            by_stable["qst_inserted_00000001"]["done"],
            by_stable["qst_inserted_00000001"]["wrong"],
            by_stable["qst_inserted_00000001"]["star"],
        ) == (False, False, False)

        assert by_stable[q1_stable]["id"] == "p0c0q1"
        assert (by_stable[q1_stable]["done"], by_stable[q1_stable]["wrong"], by_stable[q1_stable]["star"]) == (False, False, False)

        assert by_stable[q0_stable]["id"] == "p0c0q2"
        assert (by_stable[q0_stable]["done"], by_stable[q0_stable]["wrong"], by_stable[q0_stable]["star"]) == (True, True, True)

    # 2) Real content revision through catalog.load(): change q0's wording AND answer text and bump version to 2
    raw_v2 = deepcopy(raw_reordered)
    revised_q0 = raw_v2[0]["chapters"][0]["questions"][2]
    assert revised_q0["stableId"] == q0_stable
    revised_q0["version"] = 2
    revised_q0["text"] = "数据库事务的四大 ACID 特性中，D 代表|持久性(Durability)|。"
    catalog_v2 = load_catalog(raw_v2)

    with TestClient(create_app(engine, catalog=catalog_v2)) as client:
        assert client.post(
            "/api/auth/login", json={"username": "stable_u", "password": "password123"}
        ).status_code == 200
        q0_v2 = next(q for q in client.get("/api/projects/p0").json()["questions"] if q["stableId"] == q0_stable)
        assert q0_v2["id"] == "p0c0q2"
        assert q0_v2["version"] == 2
        assert "ACID" in q0_v2["before"]
        # Star is preserved across real content revision, while done/wrong reset for v2
        assert (q0_v2["done"], q0_v2["wrong"], q0_v2["star"]) == (False, False, True)

        # Old v1 answer no longer passes; revised v2 answer passes and persists v2 progress
        old_ans = client.post("/api/projects/p0/questions/p0c0q2/answer", json={"answer": "持久性"})
        assert old_ans.status_code == 200
        assert old_ans.json()["correct"] is False

        new_ans = client.post("/api/projects/p0/questions/p0c0q2/answer", json={"answer": "持久性(Durability)"})
        assert new_ans.status_code == 200
        assert new_ans.json()["correct"] is True
        assert new_ans.json()["version"] == 2
        assert new_ans.json()["questionStableId"] == q0_stable

        q0_v2_after = next(q for q in client.get("/api/projects/p0").json()["questions"] if q["stableId"] == q0_stable)
        assert (q0_v2_after["done"], q0_v2_after["wrong"], q0_v2_after["star"]) == (True, False, True)


def test_expired_session_rejected_and_cleaned_without_wiping_cookie(engine, make_client):
    alice = make_client("alice_exp", "pass1234")
    assert alice.get("/api/projects").status_code == 200

    with engine.begin() as conn:
        conn.execute(sa.update(sessions).values(expires_at=now_utc() - timedelta(minutes=1)))

    resp = alice.get("/api/projects")
    _assert_error(resp, 401)
    assert "set-cookie" not in resp.headers
    with engine.connect() as conn:
        remaining = conn.execute(sa.select(sessions)).fetchall()
    assert remaining == []
