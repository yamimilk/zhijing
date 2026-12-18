import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.schema import CreateSchema, DropSchema

from apps.api.database import engine_for, upgrade
from apps.api.main import create_app


@pytest.fixture
def engine():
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
def client(engine):
    with TestClient(create_app(engine)) as session:
        yield session
