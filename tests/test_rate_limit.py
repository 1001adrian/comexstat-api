from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from app.config import ConfigurationError, Settings, positive_int_from_environment
from app.main import create_app
from app.rate_limit import RateLimit, SlidingWindowRateLimiter

TEST_SECRET = "rate-limit-test-secret-with-32-plus-bytes"
CREDENTIALS = {"email": "adrian@example.com", "password": "correct horse battery"}
WRONG = {"email": "adrian@example.com", "password": "wrong password"}


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def limit(key="account", max_events=3, window_seconds=60):
    return RateLimit(key=key, max_events=max_events, window_seconds=window_seconds)


def test_limiter_blocks_after_max_events_and_recovers_as_window_slides():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(clock=clock)
    assert limiter.try_acquire([limit()]) is None
    clock.advance(10)
    assert limiter.try_acquire([limit()]) is None
    clock.advance(10)
    assert limiter.try_acquire([limit()]) is None
    assert limiter.try_acquire([limit()]) == 40
    clock.advance(39)
    assert limiter.try_acquire([limit()]) == 1
    clock.advance(1)
    assert limiter.try_acquire([limit()]) is None


def test_limiter_acquires_all_keys_or_none():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(clock=clock)
    assert limiter.try_acquire([limit("ip", max_events=1)]) is None
    assert limiter.try_acquire([limit("account"), limit("ip", max_events=1)]) is not None
    for _ in range(3):
        assert limiter.try_acquire([limit("account")]) is None
    assert limiter.try_acquire([limit("account")]) is not None


def test_limiter_clear_resets_a_key():
    limiter = SlidingWindowRateLimiter(clock=FakeClock())
    for _ in range(3):
        assert limiter.try_acquire([limit()]) is None
    assert limiter.try_acquire([limit()]) is not None
    limiter.clear("account")
    assert limiter.try_acquire([limit()]) is None


def test_limiter_bounds_tracked_keys_by_evicting_the_oldest():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(clock=clock, max_keys=2)
    assert limiter.try_acquire([limit("first", max_events=1)]) is None
    clock.advance(1)
    assert limiter.try_acquire([limit("second", max_events=1)]) is None
    clock.advance(1)
    assert limiter.try_acquire([limit("third", max_events=1)]) is None
    assert limiter.try_acquire([limit("first", max_events=1)]) is None
    assert limiter.try_acquire([limit("third", max_events=1)]) is not None


def test_limiter_discards_expired_keys_without_capacity_pressure():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(clock=clock)
    assert limiter.try_acquire([limit("old-ip", max_events=1)]) is None
    assert limiter.try_acquire([limit("long-window", max_events=1, window_seconds=3600)]) is None
    clock.advance(61)
    assert limiter.try_acquire([limit("new-ip", max_events=1)]) is None
    assert set(limiter._buckets) == {"long-window", "new-ip"}


def test_limiter_sweep_is_amortized_not_per_request():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(clock=clock, sweep_interval_seconds=60)
    assert limiter.try_acquire([limit("old-ip", max_events=1)]) is None
    clock.advance(61)
    assert limiter.try_acquire([limit("new-ip", max_events=1)]) is None
    assert "old-ip" not in limiter._buckets
    assert limiter.try_acquire(
        [limit("short-window", max_events=1, window_seconds=10)]
    ) is None
    clock.advance(11)
    assert limiter.try_acquire([limit("third-ip", max_events=1)]) is None
    assert "short-window" in limiter._buckets
    clock.advance(49)
    assert limiter.try_acquire([limit("fourth-ip", max_events=1)]) is None
    assert "short-window" not in limiter._buckets


def test_limiter_rejects_invalid_limits():
    with pytest.raises(ValueError):
        limit(max_events=0)
    with pytest.raises(ValueError):
        limit(window_seconds=0)
    with pytest.raises(ValueError):
        SlidingWindowRateLimiter(max_keys=0)
    with pytest.raises(ValueError):
        SlidingWindowRateLimiter(sweep_interval_seconds=0)


def test_rate_limit_settings_must_be_positive(database_url, monkeypatch):
    with pytest.raises(ConfigurationError):
        Settings(
            database_url=database_url,
            jwt_secret=TEST_SECRET,
            login_account_max_attempts=0,
        )
    monkeypatch.setenv("LOGIN_ACCOUNT_MAX_ATTEMPTS", "not-a-number")
    with pytest.raises(ConfigurationError):
        positive_int_from_environment("LOGIN_ACCOUNT_MAX_ATTEMPTS", 5)
    monkeypatch.setenv("LOGIN_ACCOUNT_MAX_ATTEMPTS", "0")
    with pytest.raises(ConfigurationError):
        positive_int_from_environment("LOGIN_ACCOUNT_MAX_ATTEMPTS", 5)
    monkeypatch.delenv("LOGIN_ACCOUNT_MAX_ATTEMPTS")
    assert positive_int_from_environment("LOGIN_ACCOUNT_MAX_ATTEMPTS", 5) == 5


@contextmanager
def rate_limited_client(database_url, **overrides):
    settings = Settings(database_url=database_url, jwt_secret=TEST_SECRET, **overrides)
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_register_is_rate_limited_per_ip(database_url):
    with rate_limited_client(database_url, register_ip_max_attempts=2) as client:
        first = client.post("/auth/register", json=CREDENTIALS)
        second = client.post(
            "/auth/register",
            json={"email": "other@example.com", "password": "correct horse battery"},
        )
        blocked = client.post(
            "/auth/register",
            json={"email": "third@example.com", "password": "correct horse battery"},
        )
    assert first.status_code == 201
    assert second.status_code == 201
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


def test_login_blocks_after_repeated_failures_for_that_account(database_url):
    with rate_limited_client(database_url, login_account_max_attempts=3) as client:
        assert client.post("/auth/register", json=CREDENTIALS).status_code == 201
        for _ in range(3):
            assert client.post("/auth/login", json=WRONG).status_code == 401
        blocked = client.post("/auth/login", json=CREDENTIALS)
        other_account = client.post(
            "/auth/login",
            json={"email": "other@example.com", "password": "wrong password"},
        )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert other_account.status_code == 401


def test_successful_login_clears_the_account_failures(database_url):
    with rate_limited_client(database_url, login_account_max_attempts=3) as client:
        assert client.post("/auth/register", json=CREDENTIALS).status_code == 201
        for _ in range(2):
            assert client.post("/auth/login", json=WRONG).status_code == 401
            assert client.post("/auth/login", json=WRONG).status_code == 401
            assert client.post("/auth/login", json=CREDENTIALS).status_code == 200


def test_login_is_also_rate_limited_per_ip_across_accounts(database_url):
    with rate_limited_client(
        database_url,
        login_account_max_attempts=100,
        login_ip_max_attempts=3,
    ) as client:
        for index in range(3):
            response = client.post(
                "/auth/login",
                json={"email": f"user{index}@example.com", "password": "wrong password"},
            )
            assert response.status_code == 401
        blocked = client.post(
            "/auth/login",
            json={"email": "another@example.com", "password": "wrong password"},
        )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


def test_authenticated_requests_are_rate_limited_per_user(database_url):
    with rate_limited_client(
        database_url,
        authenticated_user_max_requests=2,
        global_ip_max_requests=1000,
    ) as client:
        assert client.post("/auth/register", json=CREDENTIALS).status_code == 201
        token = client.post("/auth/login", json=CREDENTIALS).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/auth/me", headers=headers).status_code == 200
        assert client.get("/trade-records", headers=headers).status_code == 200
        blocked = client.get("/auth/me", headers=headers)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        other = {"email": "other@example.com", "password": "correct horse battery"}
        assert client.post("/auth/register", json=other).status_code == 201
        other_token = client.post("/auth/login", json=other).json()["access_token"]
        other_headers = {"Authorization": f"Bearer {other_token}"}
        assert client.get("/auth/me", headers=other_headers).status_code == 200
