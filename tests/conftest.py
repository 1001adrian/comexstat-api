import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    settings = Settings(database_url="sqlite://", jwt_secret="test-secret-with-at-least-32-bytes")
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def auth_headers(client):
    client.post(
        "/auth/register",
        json={"email": "adrian@example.com", "password": "correct horse battery"},
    )
    response = client.post(
        "/auth/login",
        json={"email": "adrian@example.com", "password": "correct horse battery"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
