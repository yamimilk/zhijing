import sqlite3
from contextlib import closing

from alembic import command
from alembic.config import Config
import pytest
from fastapi.testclient import TestClient

from apps.api.__main__ import claim_legacy_demo, import_records
from apps.api.database import ROOT, upgrade
from apps.api.main import create_app


def _register_and_login(app, username="migrator", password="password123"):
    client = TestClient(app)
    client.__enter__()
    resp = client.post("/api/auth/register", json={"username": username, "password": password})
    assert resp.status_code == 201, resp.text
    return client, resp.json()["user"]["id"]


def test_restart_and_import_for_user(engine, tmp_path):
    path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE progress(project,question,correct,star)")
        db.executemany("INSERT INTO progress VALUES (?,?,?,?)", [
            ("p0", "p0c0q0", 0, 1), ("p0", "p0c0q1", None, 1)])
        db.commit()

    app = create_app(engine)
    client, uid = _register_and_login(app, "user_import")
    try:
        assert import_records(engine, path, user_id=uid) == 2
        state = client.get("/api/projects").json()[0]
        assert (state["wrong"], state["done"], state["star"]) == (1, 1, 2)
        url = "/api/projects/p0/questions/p0c0q0/answer"
        actual = client.post(url, json={"answer": ""}).json()["answer"]
        assert client.post(url, json={"answer": actual}).json()["correct"]
    finally:
        client.__exit__(None, None, None)

    engine.dispose()
    upgrade(engine)
    assert import_records(engine, path, user_id=uid) == 0
    with TestClient(create_app(engine)) as reopened:
        assert reopened.post(
            "/api/auth/login", json={"username": "user_import", "password": "password123"}
        ).status_code == 200
        state = reopened.get("/api/projects").json()[0]
        assert (state["wrong"], state["done"], state["star"]) == (0, 1, 2)


def test_claim_legacy_demo_exclusive_to_first_owner_and_no_http_endpoint(engine, tmp_path, make_client):
    path = tmp_path / "legacy_demo.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE progress(project,question,correct,star)")
        db.executemany("INSERT INTO progress VALUES (?,?,?,?)", [
            ("p0", "p0c0q0", 0, 1), ("p0", "p0c0q1", None, 1)])
        db.commit()

    assert import_records(engine, path) == 2
    alice = make_client("alice_claim", "password123")
    bob = make_client("bob_claim", "password123")
    alice_id = alice.get("/api/auth/me").json()["user"]["id"]
    bob_id = bob.get("/api/auth/me").json()["user"]["id"]

    # Arbitrary web users cannot claim legacy demo via HTTP
    assert alice.post("/api/auth/claim-demo").status_code == 404
    assert bob.post("/api/auth/claim-demo").status_code == 404

    # Local operator claims demo-v1 exclusively for Alice (idempotent for Alice)
    assert claim_legacy_demo(engine, alice_id) == 2
    assert claim_legacy_demo(engine, alice_id) == 0

    # A second user attempting to claim the same legacy progress is rejected
    with pytest.raises(ValueError):
        claim_legacy_demo(engine, bob_id)

    alice_p0 = alice.get("/api/projects").json()[0]
    bob_p0 = bob.get("/api/projects").json()[0]
    assert (alice_p0["wrong"], alice_p0["done"], alice_p0["star"]) == (1, 1, 2)
    assert (bob_p0["wrong"], bob_p0["done"], bob_p0["star"]) == (0, 0, 0)


def test_invalid_import_rolls_back(engine, tmp_path, client):
    uid = client.get("/api/auth/me").json()["user"]["id"]
    path = tmp_path / "bad.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE progress(project,question,correct,star)")
        db.executemany("INSERT INTO progress VALUES (?,?,?,?)", [
            ("p0", "p0c0q0", 0, 1), ("p1", "p0c0q0", 1, 1)])
        db.commit()
    with pytest.raises(ValueError):
        import_records(engine, path, user_id=uid)
    assert client.get("/api/projects").json()[0]["done"] == 0


def test_migration_downgrade_and_reupgrade(engine):
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "001")
    upgrade(engine)
    with TestClient(create_app(engine)) as client:
        resp = client.post("/api/auth/register", json={"username": "after_mig", "password": "password123"})
        assert resp.status_code == 201
        assert client.get("/api/projects").status_code == 200
