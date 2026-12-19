from datetime import datetime, timezone
import sqlalchemy as sa

from apps.api import spaced
from apps.api.catalog import PROJECTS


def test_beijing_midnight_and_more_than_200_attempts(engine, client, monkeypatch):
    question = next(iter(PROJECTS["p0"]["questions"].values()))
    with engine.connect() as c:
        user = c.scalar(sa.text("SELECT id FROM users WHERE username='tester_a'"))
    # P1 records may predate this feature. Never use the history page's 200-row cap.
    with engine.begin() as c:
        c.execute(sa.text("""INSERT INTO attempts(uid,pid,qid,version,title,submitted,correct,seconds,mode,at)
            SELECT :u,'p0',:q,:v,'演示题','',n=205,1,'practice','2026-12-31 16:01:00+00'
            FROM generate_series(1,205) n ORDER BY n"""),
            dict(u=user, q=question["stableId"], v=question["version"]))
    path = "/api/projects/p0/spaced"
    monkeypatch.setattr(spaced, "now_utc", lambda: datetime(2027, 1, 1, 15, 59, tzinfo=timezone.utc))
    data = client.get(path + "?offset=200").json()
    assert data["totalErrors"] == 204 and len(data["errors"]) == 4
    assert not data["dueIds"] and data["items"][0]["dueDate"] == "2027-01-02"
    assert data["items"][0]["streak"] == 1
    monkeypatch.setattr(spaced, "now_utc", lambda: datetime(2027, 1, 1, 16, tzinfo=timezone.utc))
    assert client.get(path).json()["dueIds"] == [question["id"]]


def test_old_card_mistakes_are_history_only(client):
    root = "/api/workspace/projects"
    pid = client.post(root, json={"title": "合成卡片"}).json()["id"]
    path = root + "/" + pid
    sid = client.post(path + "/passages", json={"chapterTitle": "一", "content": "申请应当在7日内提交。"}).json()["id"]
    qid = client.post(path + f"/passages/{sid}/extract").json()["created"][0]["id"]
    q = path + "/questions/" + qid
    assert client.post(path + "/learning/format", json=dict(id=qid, kind="card")).is_success
    assert client.post(q + "/transition", json=dict(action="approve")).is_success
    base = "/api/projects/" + pid
    answer = base + f"/questions/{qid}/answer"
    def review():
        return client.get(base + "/spaced").json()
    assert client.post(answer, json=dict(answer="__flip__")).is_success
    assert review()["totalErrors"] == 0
    assert client.post(answer, json=dict(answer="__again__")).is_success
    assert review()["dueIds"] == [qid]
    assert client.post(answer, json=dict(answer="__known__")).is_success
    assert not review()["dueIds"] and review()["items"][0]["streak"] == 1
    assert client.patch(q, json=dict(keypointTitle="新版")).is_success
    assert client.post(q + "/transition", json=dict(action="approve")).is_success
    assert review()["items"] == [] and review()["errors"][0]["questionId"] is None
    assert client.post(answer, json=dict(answer="__again__")).is_success
    assert review()["items"][0]["wrongCount"] == 1 and review()["totalErrors"] == 2
    assert client.post(q + "/transition", json=dict(action="suspend")).is_success
    assert not review()["items"] and all(e["questionId"] is None for e in review()["errors"])
    assert client.post(path + "/bank", json=dict(action="delete", ids=[qid])).is_success
    assert review()["totalErrors"] == 2 and not review()["dueIds"]
