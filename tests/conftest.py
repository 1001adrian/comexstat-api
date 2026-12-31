import os

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url, text

from app.config import Settings
from app.database import Database
from app.domain import EmailAddress
from app.grant_writer import grant_writer
from app.main import create_app
from app.migrations import alembic_config
from sqlalchemy import select

from app.models import Base, TradeRecordRow, UserRecord

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://comexstat:comexstat@localhost:5432/comexstat_test",
)
TEST_SECRET = "test-secret-with-at-least-32-bytes"


@pytest.fixture
def database_url():
    if not make_url(TEST_DATABASE_URL).database.endswith("_test"):
        pytest.exit("TEST_DATABASE_URL must point to a database ending in _test")
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
    engine.dispose()
    command.upgrade(alembic_config(TEST_DATABASE_URL), "head")
    return TEST_DATABASE_URL


@pytest.fixture
def client(database_url):
    settings = Settings(database_url=database_url, jwt_secret=TEST_SECRET)
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def auth_headers(client):
    credentials = {"email": "adrian@example.com", "password": "correct horse battery"}
    client.post("/auth/register", json=credentials)
    response = client.post("/auth/login", json=credentials)
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def writer_headers(auth_headers, database_url):
    database = Database(database_url)
    grant_writer(database, EmailAddress("adrian@example.com"))
    database.dispose()
    return auth_headers


@pytest.fixture
def seed_records(writer_headers, database_url):
    def seed(records):
        database = Database(database_url)
        with database.session() as session:
            author = session.scalar(
                select(UserRecord).where(UserRecord.email == "adrian@example.com")
            )
            session.add_all(
                TradeRecordRow(created_by_id=author.id, **record) for record in records
            )
            session.commit()
        database.dispose()
        return writer_headers

    return seed
