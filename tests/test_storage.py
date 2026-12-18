import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from apps.api.__main__ import import_records
from apps.api.database import upgrade
from apps.api.main import create_app


def test_restart_and_import(engine, tmp_path):
    path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE progress(project,question,correct,star)")
        db.executemany("INSERT INTO progress VALUES (?,?,?,?)", [
            ("p0", "p0c0q0", 0, 1), ("p0", "p0c0q1", None, 1)])
        db.commit()
    assert import_records(engine, path) == 2
    with TestClient(create_app(engine)) as client:
        state = client.get("/api/projects").json()[0]
        assert (state["wrong"], state["done"], state["star"]) == (1, 1, 2)
        url = "/api/projects/p0/questions/p0c0q0/answer"
        actual = client.post(url, json={"answer": ""}).json()["answer"]
        assert client.post(url, json={"answer": actual}).json()["correct"]
    engine.dispose()
    upgrade(engine)
    assert import_records(engine, path) == 0
    with TestClient(create_app(engine)) as client:
        state = client.get("/api/projects").json()[0]
        assert (state["wrong"], state["done"], state["star"]) == (0, 1, 2)


def test_invalid_import_rolls_back(engine, tmp_path, client):
    path = tmp_path / "bad.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE progress(project,question,correct,star)")
        db.executemany("INSERT INTO progress VALUES (?,?,?,?)", [
            ("p0", "p0c0q0", 0, 1), ("p1", "p0c0q0", 1, 1)])
        db.commit()
    with pytest.raises(ValueError):
        import_records(engine, path)
    assert client.get("/api/projects").json()[0]["done"] == 0
