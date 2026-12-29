import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.config import ConfigurationError, Settings
from app.database import Database
from app.domain import EmailAddress
from app.grant_writer import grant_writer
from app.logging_config import JsonFormatter
from app.main import create_app
from tests.test_api import TRADE_RECORD


def test_large_amounts_are_stored(client, writer_headers):
    record = {
        **TRADE_RECORD,
        "fob_value_usd_cents": 60_000_000_000,
        "net_weight_kg": 10_000_000_000,
    }
    response = client.post("/trade-records", json=record, headers=writer_headers)
    assert response.status_code == 201
    assert response.json()["fob_value_usd_cents"] == 60_000_000_000
    assert response.json()["net_weight_kg"] == 10_000_000_000


def test_amount_beyond_bigint_is_a_validation_error(client, writer_headers):
    record = {**TRADE_RECORD, "net_weight_kg": 2**63}
    response = client.post("/trade-records", json=record, headers=writer_headers)
    assert response.status_code == 422


@pytest.mark.parametrize(
    "secret",
    [None, "", "short", "development-only-secret-change-me",
     "development-only-secret-change-me-32chars", "change-me-to-a-long-random-secret"],
)
def test_application_refuses_to_start_without_a_private_secret(monkeypatch, secret):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    if secret is not None:
        monkeypatch.setenv("JWT_SECRET", secret)
    with pytest.raises(ConfigurationError):
        create_app()


def test_secret_is_not_exposed_by_repr():
    settings = Settings(database_url="unused", jwt_secret="x" * 32)
    assert "x" * 32 not in repr(settings)


def test_token_forged_with_the_old_default_secret_is_rejected(client, auth_headers):
    forged = jwt.encode(
        {"sub": "1", "exp": datetime.now(UTC) + timedelta(hours=1)},
        "development-only-secret-change-me",
        algorithm="HS256",
    )
    response = client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_simultaneous_registrations_never_fail_with_500(client):
    credentials = {"email": "race@example.com", "password": "correct horse battery"}
    with ThreadPoolExecutor(8) as pool:
        responses = list(
            pool.map(lambda _: client.post("/auth/register", json=credentials), range(8))
        )
    assert sorted(response.status_code for response in responses) == [201] + [409] * 7


class CapturedLines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.lines = []

    def emit(self, record):
        self.lines.append(json.loads(self.format(record)))


def test_unhandled_error_is_logged_with_request_id_and_exception(client, monkeypatch):
    def explode(_database):
        raise RuntimeError("forced failure")

    monkeypatch.setattr(Database, "is_reachable", explode)
    captured = CapturedLines()
    logger = logging.getLogger("comexstat_api")
    logger.addHandler(captured)
    response = client.get("/health", headers={"x-request-id": "abc-123"})
    logger.removeHandler(captured)
    assert response.status_code == 500
    assert response.headers["x-request-id"] == "abc-123"
    assert captured.lines[-1]["status_code"] == 500
    assert captured.lines[-1]["request_id"] == "abc-123"
    assert "forced failure" in captured.lines[-1]["exception"]


@pytest.mark.parametrize("code", ["ND", "EX", "ZN"])
def test_special_state_codes_are_accepted_by_the_api(client, writer_headers, code):
    record = {**TRADE_RECORD, "state_code": code}
    response = client.post("/trade-records", json=record, headers=writer_headers)
    assert response.status_code == 201


def months_listed(client, headers, query):
    response = client.get(f"/trade-records{query}", headers=headers)
    return [record["month"] for record in response.json()]


def test_trade_records_are_paginated_in_a_stable_order(client, writer_headers):
    for month in (3, 1, 2):
        record = {**TRADE_RECORD, "month": month}
        client.post("/trade-records", json=record, headers=writer_headers)
    assert months_listed(client, writer_headers, "?limit=2") == [1, 2]
    assert months_listed(client, writer_headers, "?limit=2&offset=2") == [3]
    assert months_listed(client, writer_headers, "") == [1, 2, 3]


@pytest.mark.parametrize("query", ["?limit=201", "?limit=0", "?offset=-1"])
def test_page_outside_the_bounds_is_rejected(client, auth_headers, query):
    response = client.get(f"/trade-records{query}", headers=auth_headers)
    assert response.status_code == 422


def test_regular_user_can_read_but_not_write(client, auth_headers):
    refused = client.post("/trade-records", json=TRADE_RECORD, headers=auth_headers)
    assert refused.status_code == 403
    assert client.get("/trade-records", headers=auth_headers).status_code == 200


def test_granting_an_unknown_user_reports_failure(client, database_url):
    database = Database(database_url)
    assert grant_writer(database, EmailAddress("nobody@example.com")) is False
    database.dispose()


def test_security_headers_and_request_id_allowlist(client):
    response = client.get("/health", headers={"x-request-id": "bad id with spaces!"})
    assert response.headers["x-request-id"] != "bad id with spaces!"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
def test_api_docs_pages_are_not_blocked_by_the_csp(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


def test_auth_responses_are_not_stored_by_caches(client):
    response = client.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "whatever-pass"}
    )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
