from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from app.bot_guard import is_scanner_user_agent
from app.config import ConfigurationError, Settings, bool_from_environment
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


def test_scanner_block_can_be_disabled_for_an_authorized_scan(database_url):
    with guarded_client(database_url, block_scanner_user_agents=False) as client:
        response = client.get("/trade-records", headers={"user-agent": "sqlmap/1.8.2"})
        assert response.status_code == 401


def test_scanner_block_switch_is_parsed_from_the_environment(monkeypatch):
    monkeypatch.delenv("BLOCK_SCANNER_USER_AGENTS", raising=False)
    assert bool_from_environment("BLOCK_SCANNER_USER_AGENTS", True) is True
    for raw in ("false", "0", "no", "off", "FALSE"):
        monkeypatch.setenv("BLOCK_SCANNER_USER_AGENTS", raw)
        assert bool_from_environment("BLOCK_SCANNER_USER_AGENTS", True) is False
    for raw in ("true", "1", "yes", "on"):
        monkeypatch.setenv("BLOCK_SCANNER_USER_AGENTS", raw)
        assert bool_from_environment("BLOCK_SCANNER_USER_AGENTS", False) is True
    monkeypatch.setenv("BLOCK_SCANNER_USER_AGENTS", "sometimes")
    with pytest.raises(ConfigurationError):
        bool_from_environment("BLOCK_SCANNER_USER_AGENTS", True)


def test_scanner_user_agent_can_still_read_robots_txt(client):
    response = client.get("/robots.txt", headers={"user-agent": "sqlmap/1.8.2"})
    assert response.status_code == 200
    assert "Disallow: /" in response.text


def test_global_rate_limit_caps_requests_per_ip_on_every_route(database_url):
    with guarded_client(database_url, global_ip_max_requests=3) as client:
        for _ in range(3):
            assert client.get("/trade-records").status_code == 401
        blocked = client.get("/trade-records")
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        assert client.post("/auth/login", json={}).status_code == 429


def test_health_and_robots_are_exempt_from_the_global_rate_limit(database_url):
    with guarded_client(database_url, global_ip_max_requests=2) as client:
        for _ in range(5):
            assert client.get("/health").status_code == 200
            assert client.get("/robots.txt").status_code == 200
        assert client.get("/trade-records").status_code == 401
        assert client.get("/trade-records").status_code == 401
        assert client.get("/trade-records").status_code == 429
        assert client.get("/health").status_code == 200


def test_scanner_blocks_do_not_spend_the_global_budget(database_url):
    with guarded_client(database_url, global_ip_max_requests=2) as client:
        for _ in range(5):
            blocked = client.get(
                "/trade-records", headers={"user-agent": "sqlmap/1.8.2"}
            )
            assert blocked.status_code == 403
        assert client.get("/trade-records").status_code == 401
        assert client.get("/trade-records").status_code == 401
        assert client.get("/trade-records").status_code == 429
