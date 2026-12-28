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


def test_create_and_list_trade_records(client, writer_headers):
    created = client.post("/trade-records", json=TRADE_RECORD, headers=writer_headers)
    assert created.status_code == 201
    assert created.json()["ncm_code"] == "09012100"

    duplicate = client.post("/trade-records", json=TRADE_RECORD, headers=writer_headers)
    assert duplicate.status_code == 409

    listed = client.get("/trade-records", headers=writer_headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_trade_record_validation(client, writer_headers):
    invalid = {**TRADE_RECORD, "month": 13}
    response = client.post("/trade-records", json=invalid, headers=writer_headers)
    assert response.status_code == 422

    unauthenticated = client.post("/trade-records", json=TRADE_RECORD)
    assert unauthenticated.status_code == 401
