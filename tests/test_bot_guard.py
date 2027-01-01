from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TEST_SECRET = "bot-guard-test-secret-with-32-plus-bytes"


@contextmanager
def guarded_client(database_url, **overrides):
    settings = Settings(database_url=database_url, jwt_secret=TEST_SECRET, **overrides)
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_robots_txt_disallows_all_crawlers(client):
    response = client.get("/robots.txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "User-agent: *\nDisallow: /\n"
