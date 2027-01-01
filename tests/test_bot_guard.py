from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.bot_guard import is_scanner_user_agent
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


def test_scanner_user_agents_are_recognized_case_insensitively():
    assert is_scanner_user_agent("sqlmap/1.8.2#stable (https://sqlmap.org)")
    assert is_scanner_user_agent("Mozilla/5.0 (compatible; Nmap Scripting Engine)")
    assert is_scanner_user_agent("Nikto/2.5.0")
    assert not is_scanner_user_agent(
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
    )
    assert not is_scanner_user_agent("curl/8.5.0")
    assert not is_scanner_user_agent("python-httpx/0.27.0")
    assert not is_scanner_user_agent("")


def test_scanner_user_agent_is_forbidden_before_authentication(client):
    blocked = client.get("/trade-records", headers={"user-agent": "sqlmap/1.8.2"})
    assert blocked.status_code == 403
    assert blocked.headers["x-content-type-options"] == "nosniff"
    allowed = client.get("/trade-records", headers={"user-agent": "curl/8.5.0"})
    assert allowed.status_code == 401


def test_scanner_user_agent_can_still_read_robots_txt(client):
    response = client.get("/robots.txt", headers={"user-agent": "sqlmap/1.8.2"})
    assert response.status_code == 200
    assert "Disallow: /" in response.text
