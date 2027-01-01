from pathlib import Path

import pytest

from app.config import Settings, database_url_from_environment, normalized_database_url
from app.migrations import alembic_config

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_SECRET = "s" * 40


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (
            "postgres://user:pass@db.example.com:5432/comexstat",
            "postgresql+psycopg://user:pass@db.example.com:5432/comexstat",
        ),
        (
            "postgresql://user:pass@db.example.com:5432/comexstat",
            "postgresql+psycopg://user:pass@db.example.com:5432/comexstat",
        ),
        (
            "postgresql+psycopg://user:pass@db.example.com:5432/comexstat",
            "postgresql+psycopg://user:pass@db.example.com:5432/comexstat",
        ),
        ("sqlite://", "sqlite://"),
    ],
)
def test_database_url_is_normalized_to_the_installed_driver(given, expected):
    assert normalized_database_url(given) == expected


def test_provider_style_database_url_is_normalized_everywhere_it_is_read(monkeypatch):
    provider_url = "postgres://user:pass@db.example.com:5432/comexstat"
    expected = "postgresql+psycopg://user:pass@db.example.com:5432/comexstat"
    monkeypatch.setenv("DATABASE_URL", provider_url)
    assert database_url_from_environment() == expected
    assert Settings(database_url=provider_url, jwt_secret=TEST_SECRET).database_url == expected
    assert alembic_config(provider_url).attributes["database_url"] == expected


def test_container_listens_on_the_port_the_platform_injects():
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text()
    assert "--port ${PORT:-8000}" in dockerfile


def test_container_trusts_forwarded_headers_only_from_configured_proxies():
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text()
    assert "--proxy-headers" in dockerfile
    assert '--forwarded-allow-ips \\"${FORWARDED_ALLOW_IPS:-127.0.0.1,::1}\\"' in dockerfile
