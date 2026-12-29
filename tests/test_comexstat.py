import pytest

from app.comexstat import (
    STATE_LABELS,
    CollectedRow,
    CollectionQuery,
    ComexstatClient,
    ComexstatError,
    parse_period,
    parse_row,
    state_code_for_label,
)
from app.domain import BrazilianState, DomainError, NcmCode, TradeFlow, YearMonth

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


def test_state_labels_cover_every_federative_unit_and_special_code():
    codes = {str(state_code_for_label(label)) for label in STATE_LABELS}
    assert codes == BrazilianState.FEDERATIVE_UNITS | BrazilianState.COMEXSTAT_SPECIAL_CODES


@pytest.mark.parametrize(
    ("label", "code"),
    [
        ("Ceará", "CE"),
        ("  são   paulo ", "SP"),
        ("Estados Diversos - Café", "ED"),
        ("Não Declarada", "ND"),
    ],
)
def test_state_code_for_label_resolves_official_labels(label, code):
    assert state_code_for_label(label) == BrazilianState(code)


def test_state_code_for_label_rejects_unknown_label():
    with pytest.raises(ComexstatError, match="unknown Comexstat state label"):
        state_code_for_label("Nárnia")


def test_parse_row_rejects_unknown_state_label_instead_of_guessing():
    with pytest.raises(ComexstatError, match="unknown Comexstat state label"):
        parse_row(TradeFlow.EXPORT, {**RAW_ROW, "state": "Nárnia"})


def test_collected_row_exposes_resolved_state_code():
    assert parse_row(TradeFlow.EXPORT, RAW_ROW).state_code() == BrazilianState("CE")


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
