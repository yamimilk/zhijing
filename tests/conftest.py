import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.schema import CreateSchema, DropSchema

from apps.api.database import engine_for, upgrade
from apps.api.main import create_app


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("ZHIJING_UPLOAD_DIR", str(tmp_path / "uploads"))
    import base64
    import secrets
    monkeypatch.setenv("ZHIJING_VAULT_KEY", base64.b64encode(secrets.token_bytes(32)).decode())
    name = "test_" + uuid.uuid4().hex
    admin = engine_for()
    with admin.begin() as conn:
        conn.execute(CreateSchema(name))
    db = engine_for(name)
    try:
        upgrade(db)
        yield db
    finally:
        db.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(name, cascade=True))
        admin.dispose()


@pytest.fixture
def anon_client(engine):
    with TestClient(create_app(engine)) as session:
        yield session


@pytest.fixture
def make_client(engine):
    app = create_app(engine)
    created = []

    def _factory(username=None, password="password123", display_name=None):
        session = TestClient(app)
        session.__enter__()
        created.append(session)
        if username is not None:
            payload = {"username": username, "password": password}
            if display_name is not None:
                payload["displayName"] = display_name
            resp = session.post("/api/auth/register", json=payload)
            assert resp.status_code == 201, resp.text
        return session

    try:
        yield _factory
    finally:
        for session in created:
            session.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client("tester_a", "password123", "测试甲")
