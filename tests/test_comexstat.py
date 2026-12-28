import pytest

from app.comexstat import (
    CollectedRow,
    CollectionQuery,
    ComexstatClient,
    ComexstatError,
    parse_period,
    parse_row,
)
from app.domain import DomainError, NcmCode, TradeFlow, YearMonth

RAW_ROW = {
    "year": "2026",
    "monthNumber": "09",
    "coNcm": "04090000",
    "ncm": "Mel natural",
    "country": "Estados Unidos",
    "state": "Ceará",
    "metricFOB": "958483",
    "metricKG": "271793",
}


def test_query_payload_requests_monthly_ncm_country_state_rows():
    query = CollectionQuery(
        flow=TradeFlow.EXPORT,
        start=YearMonth(2026, 9),
        end=YearMonth(2026, 10),
        ncm_codes=(NcmCode("04090000"),),
    )
    assert query.payload() == {
        "flow": "export",
        "monthDetail": True,
        "period": {"from": "2026-09", "to": "2026-10"},
        "filters": [{"filter": "ncm", "values": ["04090000"]}],
        "details": ["ncm", "country", "state"],
        "metrics": ["metricFOB", "metricKG"],
    }


def test_query_rejects_reversed_period():
    with pytest.raises(DomainError):
        CollectionQuery(TradeFlow.IMPORT, YearMonth(2026, 10), YearMonth(2026, 9))


def test_parse_period_requires_year_month_format():
    assert parse_period("2026-09") == YearMonth(2026, 9)
    with pytest.raises(DomainError):
        parse_period("09/2026")


def test_parse_row_converts_fob_dollars_to_cents_and_keeps_labels():
    row = parse_row(TradeFlow.EXPORT, RAW_ROW)
    assert row == CollectedRow(
        flow=TradeFlow.EXPORT,
        period=YearMonth(2026, 9),
        ncm_code=NcmCode("04090000"),
        country_label="Estados Unidos",
        state_label="Ceará",
        fob_value_usd_cents=95_848_300,
        net_weight_kg=271_793,
    )


def test_parse_row_rejects_unexpected_shape():
    with pytest.raises(ComexstatError):
        parse_row(TradeFlow.EXPORT, {"year": "2026"})


def test_collect_posts_query_and_parses_rows_through_injected_transport():
    calls = []

    def transport(url, payload):
        calls.append((url, payload))
        return {"success": True, "data": {"list": [RAW_ROW]}}

    client = ComexstatClient(base_url="https://example.test/", transport=transport)
    query = CollectionQuery(TradeFlow.EXPORT, YearMonth(2026, 9), YearMonth(2026, 9))
    rows = client.collect(query)
    assert calls == [("https://example.test/general?language=pt", query.payload())]
    assert len(rows) == 1
    assert rows[0].country_label == "Estados Unidos"


@pytest.mark.parametrize(
    "response",
    [
        {"success": False, "data": {"list": []}},
        {"success": True, "data": {}},
        {"success": True, "data": {"list": ["not-a-row"]}},
    ],
)
def test_collect_rejects_malformed_responses(response):
    client = ComexstatClient(transport=lambda url, payload: response)
    query = CollectionQuery(TradeFlow.IMPORT, YearMonth(2026, 9), YearMonth(2026, 9))
    with pytest.raises(ComexstatError):
        client.collect(query)
