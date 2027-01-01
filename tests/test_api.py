from app.database import Database

TRADE_RECORD = {
    "flow": "export",
    "year": 2026,
    "month": 11,
    "ncm_code": "09012100",
    "country_code": "USA",
    "state_code": "MG",
    "fob_value_usd_cents": 12500000,
    "net_weight_kg": 30000,
}


def test_health_reports_database_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert response.headers["x-request-id"]


def test_health_probe_result_is_cached_briefly(monkeypatch):
    now = [1_000.0]
    probes = []

    def probe(self):
        probes.append(now[0])
        return len(probes) > 1

    monkeypatch.setattr(Database, "_probe_database", probe)
    database = Database(
        "sqlite://", health_cache_seconds=5, clock=lambda: now[0]
    )
    assert database.is_reachable() is False
    now[0] += 4
    assert database.is_reachable() is False
    assert len(probes) == 1
    now[0] += 1
    assert database.is_reachable() is True
    assert len(probes) == 2
    database.dispose()


def test_health_endpoint_does_not_query_the_database_on_every_hit(client, monkeypatch):
    probes = []

    def probe(self):
        probes.append(1)
        return True

    monkeypatch.setattr(Database, "_probe_database", probe)
    for _ in range(5):
        assert client.get("/health").status_code == 200
    assert len(probes) == 1


def test_register_login_and_me(client):
    register = client.post(
        "/auth/register",
        json={"email": "Adrian@Example.com", "password": "correct horse battery"},
    )
    assert register.status_code == 201
    assert register.json()["email"] == "adrian@example.com"

    duplicate = client.post(
        "/auth/register",
        json={"email": "adrian@example.com", "password": "correct horse battery"},
    )
    assert duplicate.status_code == 409

    wrong = client.post(
        "/auth/login",
        json={"email": "adrian@example.com", "password": "wrong password"},
    )
    assert wrong.status_code == 401

    login = client.post(
        "/auth/login",
        json={"email": "adrian@example.com", "password": "correct horse battery"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "adrian@example.com"


def test_me_requires_authentication(client):
    assert client.get("/auth/me").status_code == 401
    headers = {"Authorization": "Bearer not-a-token"}
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_list_trade_records_and_no_manual_write_endpoint(client, seed_records):
    headers = seed_records([TRADE_RECORD])
    listed = client.get("/trade-records", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["ncm_code"] == "09012100"
    refused = client.post("/trade-records", json=TRADE_RECORD, headers=headers)
    assert refused.status_code == 405
