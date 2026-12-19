"""Spaced repetition scheduling, history pagination, and isolation checks."""
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import text
from apps.api import spaced
from apps.api.catalog import PROJECTS

P0 = "/api/projects/p0"
BJ = timezone(timedelta(hours=8))

def qids(client, pid="p0"):
    resp = client.get(f"/api/projects/{pid}")
    assert resp.status_code == 200, resp.text
    return [q["id"] for q in resp.json()["questions"]]

def answer(client, qid, value, pid="p0"):
    resp = client.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": value})
    assert resp.status_code == 200, resp.text
    return resp.json()

def wrong(client, qid, value, pid="p0"):
    reply = answer(client, qid, value, pid)
    assert reply["correct"] is False, reply
    return reply["answer"]

def spaced_get(client, pid="p0", **params):
    resp = client.get(f"/api/projects/{pid}/spaced", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()

def bj_day(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(BJ).date()

def db_day(engine):
    with engine.connect() as conn:
        raw = conn.execute(text(
            "SELECT to_char(now() AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD')"
        )).scalar()
    return date.fromisoformat(raw)

def set_today(monkeypatch, day):
    stamp = datetime(day.year, day.month, day.day, 4, tzinfo=timezone.utc)
    monkeypatch.setattr(spaced, "now_utc", lambda: stamp)

def test_spaced_isolation_validation_and_empty(make_client):
    alice, bob = make_client("spaced_aa"), make_client("spaced_bb")
    qid = qids(alice)[0]
    wrong(alice, qid, "隔离错误")
    data = spaced_get(alice)
    today = date.fromisoformat(data["today"])
    assert [item["id"] for item in data["items"]] == [qid]
    assert data["dueIds"] == [qid] and data["totalErrors"] == 1
    error = data["errors"][0]
    assert error["questionId"] == qid and error["submitted"] == "隔离错误"
    assert error["mode"] == "practice" and error["version"] == 1
    assert error["seconds"] >= 0 and bj_day(error["at"]) == today
    item = data["items"][0]
    assert item["wrongCount"] == 1 and item["streak"] == 0
    assert item["intervalDays"] == 0 and item["due"] is True
    assert item["dueDate"] == data["today"]
    assert bj_day(item["lastWrongAt"]) == today and bj_day(item["lastAt"]) == today
    empty = spaced_get(bob)
    assert empty["items"] == [] and empty["dueIds"] == [] and empty["errors"] == []
    assert empty["totalErrors"] == 0
    assert spaced_get(alice, "p1")["totalErrors"] == 0
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        resp = alice.get(P0 + "/spaced", params=params)
        assert resp.status_code in (400, 422) and "error" in resp.json()
    missing = alice.get("/api/projects/missing/spaced")
    assert missing.status_code == 404 and "error" in missing.json()

def test_spaced_repeat_wrong_and_error_pagination(client):
    first, second = qids(client)[:2]
    wrong(client, first, "bad-1")
    correct_answer = wrong(client, first, "bad-2")
    wrong(client, second, "bad-3")
    page = spaced_get(client, limit=2, offset=0)
    assert page["totalErrors"] == 3
    assert [e["submitted"] for e in page["errors"]] == ["bad-3", "bad-2"]
    assert [e["submitted"] for e in spaced_get(client, limit=2, offset=2)["errors"]] == ["bad-1"]
    tail = spaced_get(client, limit=2, offset=3)
    assert tail["errors"] == [] and tail["totalErrors"] == 3
    assert len(spaced_get(client, limit=1, offset=1)["errors"]) == 1
    assert len(spaced_get(client, limit=100, offset=0)["errors"]) == 3
    item = {i["id"]: i for i in page["items"]}[first]
    assert item["wrongCount"] == 2 and item["streak"] == 0
    assert item["intervalDays"] == 0 and item["due"] is True
    assert answer(client, first, correct_answer)["correct"] is True
    after = {i["id"]: i for i in spaced_get(client)["items"]}[first]
    assert after["wrongCount"] == 2 and after["streak"] == 1
    assert after["intervalDays"] == 1 and after["due"] is False

def test_spaced_intervals_dates_and_reset(client, monkeypatch, engine):
    due_id, q1, q2, q3, q4, q5 = qids(client)[:6]
    wrong(client, due_id, "due-bad")
    plan = ((q1, 1, 1), (q2, 2, 3), (q3, 3, 7), (q4, 4, 14), (q5, 6, 30))
    for qid, times, _ in plan:
        good = wrong(client, qid, "w-" + qid)
        for _ in range(times):
            assert answer(client, qid, good)["correct"] is True
    day = db_day(engine)
    set_today(monkeypatch, day)
    data = spaced_get(client)
    assert data["today"] == day.isoformat()
    items = {item["id"]: item for item in data["items"]}
    for qid, times, interval in plan:
        item = items[qid]
        assert item["streak"] == times and item["intervalDays"] == interval
        assert item["dueDate"] == (day + timedelta(days=interval)).isoformat()
        assert item["due"] is False and item["wrongCount"] == 1
        assert bj_day(item["lastAt"]) == day and bj_day(item["lastWrongAt"]) == day
    due = items[due_id]
    assert due["dueDate"] == day.isoformat() and due["due"] is True
    assert due["intervalDays"] == 0 and data["dueIds"] == [due_id]
    set_today(monkeypatch, day + timedelta(days=1))
    tomorrow = spaced_get(client)
    assert tomorrow["dueIds"] == [due_id, q1]
    assert {i["id"]: i for i in tomorrow["items"]}[q2]["due"] is False
    set_today(monkeypatch, day + timedelta(days=30))
    later = spaced_get(client)
    assert later["dueIds"] == [due_id] + [qid for qid, _, _ in plan]
    set_today(monkeypatch, day)
    wrong(client, q2, "reset-bad")
    reset = {i["id"]: i for i in spaced_get(client)["items"]}[q2]
    assert reset["wrongCount"] == 2 and reset["streak"] == 0
    assert reset["intervalDays"] == 0 and reset["dueDate"] == day.isoformat()
    assert reset["due"] is True and set(spaced_get(client)["dueIds"]) == {due_id, q2}

def test_spaced_mixed_modes(client):
    valid_ids = set(qids(client))
    wrong(client, qids(client)[0], "practice-bad")
    for mode, bad in (("exam", "exam-bad"), ("custom", "custom-bad")):
        started = client.post(P0 + "/sessions", json={
            "mode": mode, "count": 1, "minutes": 10,
        })
        assert started.status_code == 200, started.text
        session = started.json()["session"]
        key = session["questions"][0]["id"]
        reply = client.post(f"{P0}/sessions/{session['id']}/submit",
                            json={"answers": {key: bad}})
        assert reply.status_code == 200 and reply.json()["correct"] == 0
    data = spaced_get(client)
    errors = data["errors"]
    assert data["totalErrors"] == 3
    assert [e["submitted"] for e in errors] == ["custom-bad", "exam-bad", "practice-bad"]
    assert {e["mode"] for e in errors} == {"practice", "exam", "custom"}
    for error in errors:
        assert error["questionId"] in valid_ids and error["version"] == 1
        assert isinstance(error["title"], str) and error["title"]
        assert error["seconds"] >= 0 and bj_day(error["at"])
        assert isinstance(error["id"], str) and error["id"]
    assert len({e["id"] for e in errors}) == 3
    assert set(data["dueIds"]) <= {i["id"] for i in data["items"]}

def test_spaced_old_version_history_is_not_practiceable(client, engine):
    qid = qids(client)[0]
    wrong(client, qid, "old-version-bad")
    stable = PROJECTS["p0"]["questions"][qid]["stableId"]
    with engine.begin() as conn:
        updated = conn.execute(text(
            "UPDATE attempts SET version = version + 1 WHERE pid='p0' AND qid=:stable"
        ), {"stable": stable})
        assert updated.rowcount == 1
    data = spaced_get(client)
    assert data["totalErrors"] == 1
    assert data["items"] == [] and data["dueIds"] == []
    error = data["errors"][0]
    assert error["questionId"] is None and error["version"] == 2
    assert error["submitted"] == "old-version-bad"

def test_spaced_suspended_and_deleted_history(client):
    root = "/api/workspace/projects"
    pid = client.post(root, json={"title": "暂停删除测试"}).json()["id"]
    path = root + "/" + pid

    def create(content):
        sid = client.post(path + "/passages", json={
            "chapterTitle": "合成章", "location": "第1页", "content": content,
        }).json()["id"]
        qid = client.post(path + f"/passages/{sid}/extract").json()["created"][0]["id"]
        assert client.post(path + f"/questions/{qid}/transition", json={"action": "approve"}).is_success
        return qid

    suspended = create("第一份合成申请须在7日内完成。")
    deleted = create("第二份合成申请须在8日内完成。")
    wrong(client, suspended, "停用错误", pid)
    wrong(client, deleted, "删除错误", pid)
    before = spaced_get(client, pid)
    assert set(before["dueIds"]) == {suspended, deleted}
    transition = client.post(path + f"/questions/{suspended}/transition",
                             json={"action": "suspend"})
    assert transition.status_code == 200, transition.text
    removal = client.post(path + "/bank", json={"action": "delete", "ids": [deleted]})
    assert removal.status_code == 200, removal.text
    after = spaced_get(client, pid)
    assert after["totalErrors"] == 2
    assert after["items"] == [] and after["dueIds"] == []
    assert [e["questionId"] for e in after["errors"]] == [None, None]
    assert [e["submitted"] for e in after["errors"]] == ["删除错误", "停用错误"]
