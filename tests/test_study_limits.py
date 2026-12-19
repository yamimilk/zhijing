"""Server clock, model routing, and project-bound import checks on synthetic data."""
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor

from apps.api import study, llm
from apps.api.catalog import PROJECTS


def test_server_deadline_uses_saved_answers_once(client, monkeypatch):
    path = "/api/projects/p0/sessions"
    row = client.post(path, json={"mode": "exam", "count": 1, "minutes": 1}).json()["session"]
    key = row["questions"][0]["id"]
    answer = PROJECTS["p0"]["questions"][key]["answer"]
    draft = path + "/" + row["id"]
    assert client.put(draft, json={"answers": {key: answer}}).status_code == 200
    later = study.now_utc() + timedelta(minutes=3)
    monkeypatch.setattr(study, "now_utc", lambda: later)
    assert client.put(draft, json={"answers": {}}).status_code == 409

    def submit(_):
        return client.post(draft + "/submit", json={"answers": {key: "late"}})

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(submit, range(2)))
    assert sorted(x.status_code for x in replies) == [200, 404]
    result = next(x.json() for x in replies if x.status_code == 200)
    assert result["expired"] and result["correct"] == 1
    records = client.get("/api/projects/p0/history").json()["attempts"]
    assert len(records) == 1 and records[0]["seconds"] == 60


def test_profiles_isolated_and_probe_has_no_material(make_client, monkeypatch):
    alice, bob = make_client("profile_aa"), make_client("profile_bb")
    for i in (1, 2):
        prefix = f"ZHIJING_PROVIDER_{i}_"
        monkeypatch.setenv(prefix + "BASE_URL", f"http://localhost:1780{i}")
        monkeypatch.setenv(prefix + "MODEL", f"synthetic-{i}")
        monkeypatch.setenv(prefix + "API_KEY", "synthetic-secret")
    path = "/api/workspace/models"
    result = alice.put(path, json={"generate": "1", "review": "2"})
    assert result.status_code == 200 and "synthetic-secret" not in result.text
    assert bob.get(path).json()["generate"] == "generate"
    assert alice.get("/api/workspace/llm/status").json()["model"] == "synthetic-1"
    pid = alice.post("/api/workspace/projects", json={"title": "合成配置测试"}).json()["id"]
    panel = alice.get(f"/api/workspace/projects/{pid}/learning").json()
    assert panel["modelHost"] == "localhost:17801" and panel["reviewHost"] == "localhost:17802"
    sent = []
    monkeypatch.setattr(llm, "suggest", lambda cfg, text: sent.append((cfg.model, text)))
    assert alice.post(path + "/probe", json={"id": "1", "url": "custom"}).status_code == 400
    assert alice.post(path + "/probe", json={"id": "2", "confirmedHost": "localhost:17802"}).json() == {"ok": True}
    assert len(sent) == 1 and sent[0][0] == "synthetic-2" and "合成" in sent[0][1]
    monkeypatch.delenv("ZHIJING_PROVIDER_1_MODEL")
    assert not alice.get("/api/workspace/llm/status").json()["configured"]
    assert alice.get(f"/api/workspace/projects/{pid}/learning").json()["modelHost"] == ""


def test_archive_and_import_roundtrip(client):
    root = "/api/workspace/projects"
    pid = client.post(root, json={"title": "合成导入"}).json()["id"]
    path = root + "/" + pid
    source = dict(chapterTitle="原章", location="第1页", content="合成申请须在7日内完成。")
    sid = client.post(path + "/passages", json=source).json()["id"]
    q = client.post(path + f"/passages/{sid}/extract").json()["created"][0]
    def bank(action, **payload):
        return client.post(path + "/bank", json=dict(action=action, **payload))
    ids = [q["id"]]
    exported = bank("export", ids=ids).json()["items"][0]
    assert bank("delete", ids=ids).status_code == 200
    reply = bank("import", items=[dict(exported, quote="8日"), exported, exported]).json()
    assert reply["count"] == 1 and [r["row"] for r in reply["errors"]] == [1, 3]
    imported = client.get(path).json()["questions"][0]
    assert imported["answer"] == "7日" and not imported["publishable"]
    question = path + "/questions/" + imported["id"]
    assert client.post(question + "/transition", json={"action": "suspend"}).status_code == 200
    assert bank("move", ids=[imported["id"]], chapterTitle="不得复活").status_code == 400
    assert client.patch(path, json={"archived": True}).status_code == 200
    assert client.patch(question, json={"keypointTitle": "不得修改"}).status_code == 404
    assert client.get(path).status_code == 404
    assert client.get("/api/projects/" + pid).status_code == 404
    assert client.patch(path, json={"archived": False}).status_code == 200
    assert client.patch(path, json={"archived": True}).status_code == 200
    assert client.request("DELETE", path, json={"confirmTitle": "合成导入"}).status_code == 200
