import pytest

from app.domain import LARGEST_STORABLE_AMOUNT

RECORDS = [
    {
        "flow": "export",
        "year": 2026,
        "month": 11,
        "ncm_code": "09012100",
        "country_code": "USA",
        "state_code": "MG",
        "fob_value_usd_cents": 1000,
        "net_weight_kg": 10,
    },
    {
        "flow": "export",
        "year": 2026,
        "month": 11,
        "ncm_code": "09012100",
        "country_code": "USA",
        "state_code": "SP",
        "fob_value_usd_cents": 3000,
        "net_weight_kg": 30,
    },
    {
        "flow": "export",
        "year": 2026,
        "month": 11,
        "ncm_code": "04090000",
        "country_code": "USA",
        "state_code": "MG",
        "fob_value_usd_cents": 2000,
        "net_weight_kg": 20,
    },
    {
        "flow": "export",
        "year": 2026,
        "month": 10,
        "ncm_code": "09012100",
        "country_code": "CHN",
        "state_code": "MG",
        "fob_value_usd_cents": 5000,
        "net_weight_kg": 50,
    },
    {
        "flow": "import",
        "year": 2026,
        "month": 11,
        "ncm_code": "09012100",
        "country_code": "USA",
        "state_code": "MG",
        "fob_value_usd_cents": 7000,
        "net_weight_kg": 70,
    },
]


@pytest.fixture
def seeded(client, writer_headers):
    for record in RECORDS:
        response = client.post("/trade-records", json=record, headers=writer_headers)
        assert response.status_code == 201
    return writer_headers


def aggregates(client, headers, **params):
    response = client.get("/trade-records/aggregates", params=params, headers=headers)
    assert response.status_code == 200
    return response.json()


def test_aggregate_by_country_sums_and_orders_by_fob(client, seeded):
    rows = aggregates(client, seeded, group_by="country")
    assert rows == [
        {
            "ncm_code": None,
            "country_code": "USA",
            "state_code": None,
            "year": None,
            "month": None,
            "record_count": 4,
            "fob_value_usd_cents": 13000,
            "net_weight_kg": 130,
        },
        {
            "ncm_code": None,
            "country_code": "CHN",
            "state_code": None,
            "year": None,
            "month": None,
            "record_count": 1,
            "fob_value_usd_cents": 5000,
            "net_weight_kg": 50,
        },
    ]


def test_aggregate_by_period_fills_year_and_month(client, seeded):
    rows = aggregates(client, seeded, group_by="period", flow="export")
    assert [(row["year"], row["month"], row["fob_value_usd_cents"]) for row in rows] == [
        (2026, 11, 6000),
        (2026, 10, 5000),
    ]
    assert all(row["country_code"] is None for row in rows)


def test_aggregate_by_ncm_and_state(client, seeded):
    by_ncm = aggregates(client, seeded, group_by="ncm")
    by_ncm_rows = [(r["ncm_code"], r["record_count"], r["fob_value_usd_cents"]) for r in by_ncm]
    assert by_ncm_rows == [
        ("09012100", 4, 16000),
        ("04090000", 1, 2000),
    ]
    by_state = aggregates(client, seeded, group_by="state")
    assert [(row["state_code"], row["record_count"], row["net_weight_kg"]) for row in by_state] == [
        ("MG", 4, 150),
        ("SP", 1, 30),
    ]


def test_aggregate_filters_narrow_the_groups(client, seeded):
    rows = aggregates(
        client, seeded, group_by="country", flow="export", year=2026, month=11
    )
    country_rows = [(r["country_code"], r["record_count"], r["fob_value_usd_cents"]) for r in rows]
    assert country_rows == [
        ("USA", 3, 6000)
    ]
    rows = aggregates(client, seeded, group_by="country", ncm_code="04090000")
    assert [(row["country_code"], row["fob_value_usd_cents"]) for row in rows] == [("USA", 2000)]
    rows = aggregates(client, seeded, group_by="ncm", country_code="chn", state_code="mg")
    assert [(row["ncm_code"], row["fob_value_usd_cents"]) for row in rows] == [("09012100", 5000)]


def test_aggregate_pagination_and_empty_result(client, seeded):
    rows = aggregates(client, seeded, group_by="country", limit=1, offset=1)
    assert [row["country_code"] for row in rows] == ["CHN"]
    assert aggregates(client, seeded, group_by="country", year=2025) == []


def test_aggregate_ties_break_by_group_key(client, writer_headers):
    for country in ("USA", "ARG", "CHN"):
        record = {
            "flow": "export",
            "year": 2026,
            "month": 11,
            "ncm_code": "09012100",
            "country_code": country,
            "state_code": "MG",
            "fob_value_usd_cents": 1000,
            "net_weight_kg": 10,
        }
        assert client.post("/trade-records", json=record, headers=writer_headers).status_code == 201
    rows = aggregates(client, writer_headers, group_by="country")
    assert [row["country_code"] for row in rows] == ["ARG", "CHN", "USA"]


def test_aggregate_sum_stays_exact_beyond_int64(client, writer_headers):
    for state in ("MG", "SP"):
        record = {
            "flow": "export",
            "year": 2026,
            "month": 11,
            "ncm_code": "09012100",
            "country_code": "USA",
            "state_code": state,
            "fob_value_usd_cents": LARGEST_STORABLE_AMOUNT,
            "net_weight_kg": LARGEST_STORABLE_AMOUNT,
        }
        assert client.post("/trade-records", json=record, headers=writer_headers).status_code == 201
    rows = aggregates(client, writer_headers, group_by="country")
    assert rows[0]["fob_value_usd_cents"] == 2 * LARGEST_STORABLE_AMOUNT
    assert rows[0]["net_weight_kg"] == 2 * LARGEST_STORABLE_AMOUNT


def test_aggregate_requires_authentication_and_allows_readers(client, seeded):
    unauthenticated = client.get("/trade-records/aggregates", params={"group_by": "country"})
    assert unauthenticated.status_code == 401
    credentials = {"email": "reader@example.com", "password": "correct horse battery"}
    client.post("/auth/register", json=credentials)
    token = client.post("/auth/login", json=credentials).json()["access_token"]
    rows = aggregates(client, {"Authorization": f"Bearer {token}"}, group_by="country")
    assert len(rows) == 2


@pytest.mark.parametrize(
    "params",
    [
        {"group_by": "banana"},
        {"group_by": "country", "flow": "sideways"},
        {"group_by": "country", "country_code": "US"},
        {"group_by": "country", "ncm_code": "123"},
        {"group_by": "country", "ncm_code": ""},
        {"group_by": "country", "state_code": "XX"},
        {"group_by": "country", "month": 13},
        {"group_by": "country", "year": 1990},
        {"group_by": "country", "limit": 0},
        {"group_by": "country", "limit": 201},
        {},
    ],
)
def test_aggregate_rejects_invalid_parameters(client, seeded, params):
    response = client.get("/trade-records/aggregates", params=params, headers=seeded)
    assert response.status_code == 422
