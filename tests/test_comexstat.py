import pytest

from app.comexstat import (
    STATE_LABELS,
    CollectedRow,
    CollectionQuery,
    ComexstatClient,
    ComexstatError,
    country_code_from_detail,
    country_ids_by_label,
    parse_period,
    parse_row,
    state_code_for_label,
)
from app.domain import (
    BrazilianState,
    CountryCode,
    DomainError,
    NcmCode,
    TradeFlow,
    YearMonth,
)

COUNTRY_TABLE = {
    "data": {
        "list": [
            {"id": "249", "text": "Estados Unidos"},
            {"id": "105", "text": "Brasil"},
        ]
    }
}
COUNTRY_DETAILS = {
    "249": {"data": {"id": "249", "country": "Estados Unidos", "coPaisIsoa3": "USA"}},
    "105": {"data": {"id": "105", "country": "Brasil", "coPaisIsoa3": "BRA"}},
}


def fake_get_transport(calls):
    def get(url):
        calls.append(url)
        if url.endswith("/tables/countries?language=pt"):
            return COUNTRY_TABLE
        country_id = url.rsplit("/", 1)[-1].split("?")[0]
        return COUNTRY_DETAILS[country_id]

    return get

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
        end=YearMonth(2026, 9),
        ncm_codes=(NcmCode("04090000"),),
    )
    assert query.payload() == {
        "flow": "export",
        "monthDetail": True,
        "period": {"from": "2026-09", "to": "2026-09"},
        "filters": [{"filter": "ncm", "values": ["04090000"]}],
        "details": ["ncm", "country", "state"],
        "metrics": ["metricFOB", "metricKG"],
    }


def test_query_rejects_reversed_period():
    with pytest.raises(DomainError):
        CollectionQuery(
            TradeFlow.IMPORT, YearMonth(2026, 10), YearMonth(2026, 9), (NcmCode("04090000"),)
        )


@pytest.mark.parametrize(
    ("start", "end", "ncm_codes"),
    [
        (YearMonth(2026, 8), YearMonth(2026, 9), (NcmCode("04090000"),)),
        (YearMonth(2026, 9), YearMonth(2026, 9), ()),
        (YearMonth(2026, 9), YearMonth(2026, 9), (NcmCode("04090000"), NcmCode("09011110"))),
    ],
)
def test_query_requires_exactly_one_month_and_one_ncm(start, end, ncm_codes):
    with pytest.raises(DomainError):
        CollectionQuery(TradeFlow.EXPORT, start, end, ncm_codes)


def test_parse_period_requires_year_month_format():
    assert parse_period("2026-09") == YearMonth(2026, 9)
    with pytest.raises(DomainError):
        parse_period("09/2026")


def test_parse_row_converts_fob_dollars_to_cents_and_keeps_labels():
    row = parse_row(TradeFlow.EXPORT, RAW_ROW, CountryCode("USA"))
    assert row == CollectedRow(
        flow=TradeFlow.EXPORT,
        period=YearMonth(2026, 9),
        ncm_code=NcmCode("04090000"),
        country_label="Estados Unidos",
        country_code=CountryCode("USA"),
        state_label="Ceará",
        fob_value_usd_cents=95_848_300,
        net_weight_kg=271_793,
    )


def test_parse_row_rejects_unexpected_shape():
    with pytest.raises(ComexstatError):
        parse_row(TradeFlow.EXPORT, {"year": "2026"}, CountryCode("USA"))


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
        parse_row(TradeFlow.EXPORT, {**RAW_ROW, "state": "Nárnia"}, CountryCode("USA"))


def test_collected_row_exposes_resolved_state_code():
    row = parse_row(TradeFlow.EXPORT, RAW_ROW, CountryCode("USA"))
    assert row.state_code() == BrazilianState("CE")
    assert row.country_code == CountryCode("USA")


def test_collect_posts_query_and_parses_rows_through_injected_transport():
    calls = []

    def transport(url, payload):
        calls.append((url, payload))
        return {"success": True, "data": {"list": [RAW_ROW]}}

    get_calls = []
    client = ComexstatClient(
        base_url="https://example.test/",
        transport=transport,
        get_transport=fake_get_transport(get_calls),
    )
    query = CollectionQuery(
        TradeFlow.EXPORT, YearMonth(2026, 9), YearMonth(2026, 9), (NcmCode("04090000"),)
    )
    rows = client.collect(query)
    assert calls == [
        ("https://example.test/general?language=pt", query.payload()),
        ("https://example.test/general?language=pt", query.totals_payload()),
    ]
    assert get_calls == [
        "https://example.test/tables/countries?language=pt",
        "https://example.test/tables/countries/249?language=pt",
    ]
    assert len(rows) == 1
    assert rows[0].country_label == "Estados Unidos"
    assert rows[0].country_code == CountryCode("USA")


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
    query = CollectionQuery(
        TradeFlow.IMPORT, YearMonth(2026, 9), YearMonth(2026, 9), (NcmCode("04090000"),)
    )
    with pytest.raises(ComexstatError):
        client.collect(query)


def test_country_ids_by_label_normalizes_labels():
    assert country_ids_by_label(COUNTRY_TABLE) == {
        "estados unidos": "249",
        "brasil": "105",
    }


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"data": {}},
        {"data": {"list": [{"id": "249"}]}},
        {"data": {"list": ["not-an-entry"]}},
        {"data": {"list": [{"id": "249/../105", "text": "Estados Unidos"}]}},
        {"data": {"list": [{"id": "249?language=en", "text": "Estados Unidos"}]}},
    ],
)
def test_country_ids_by_label_rejects_malformed_table(response):
    with pytest.raises(ComexstatError):
        country_ids_by_label(response)


def test_country_ids_by_label_aborts_on_duplicate_label():
    response = {
        "data": {
            "list": [
                {"id": "249", "text": "Estados Unidos"},
                {"id": "105", "text": "  estados   UNIDOS "},
            ]
        }
    }
    with pytest.raises(ComexstatError, match="repeats the country label"):
        country_ids_by_label(response)


def test_country_code_from_detail_reads_iso_alpha3():
    assert country_code_from_detail(COUNTRY_DETAILS["249"]) == CountryCode("USA")


@pytest.mark.parametrize(
    "response",
    [{}, {"data": {}}, {"data": {"coPaisIsoa3": ""}}, {"data": {"coPaisIsoa3": "US"}}],
)
def test_country_code_from_detail_rejects_missing_or_invalid_code(response):
    with pytest.raises(ComexstatError):
        country_code_from_detail(response)


def test_special_country_without_alpha3_aborts_instead_of_inventing_a_code():
    response = {"data": {"id": "994", "country": "A Designar", "coPaisIsoa3": None}}
    with pytest.raises(ComexstatError, match="no ISO alpha-3 code"):
        country_code_from_detail(response)


def test_collect_rejects_unknown_country_label_instead_of_guessing():
    def transport(url, payload):
        return {"success": True, "data": {"list": [{**RAW_ROW, "country": "Nárnia"}]}}

    client = ComexstatClient(
        transport=transport, get_transport=fake_get_transport([])
    )
    query = CollectionQuery(
        TradeFlow.EXPORT, YearMonth(2026, 9), YearMonth(2026, 9), (NcmCode("04090000"),)
    )
    with pytest.raises(ComexstatError, match="unknown Comexstat country label"):
        client.collect(query)


def test_collect_caches_country_table_and_codes_across_calls():
    get_calls = []

    def transport(url, payload):
        if not payload["details"]:
            total = {
                "year": "2026",
                "monthNumber": "09",
                "metricFOB": "1916966",
                "metricKG": "543586",
            }
            return {"success": True, "data": {"list": [total]}}
        return {"success": True, "data": {"list": [RAW_ROW, RAW_ROW]}}

    client = ComexstatClient(
        transport=transport, get_transport=fake_get_transport(get_calls)
    )
    query = CollectionQuery(
        TradeFlow.EXPORT, YearMonth(2026, 9), YearMonth(2026, 9), (NcmCode("04090000"),)
    )
    client.collect(query)
    client.collect(query)
    assert len(get_calls) == 2


class FakeResponse:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        return False

    def read(self):
        return self._body


def http_error(status_code, retry_after=None):
    import email.message
    import io
    import urllib.error

    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(
        "https://example.test/general", status_code, "error", headers, io.BytesIO(b"")
    )


def client_with_outcomes(outcomes, delays, **overrides):
    attempts = []

    def opener(request, timeout):
        attempts.append(request)
        outcome = outcomes[len(attempts) - 1] if len(attempts) <= len(outcomes) else SUCCESS_BODY
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)

    client = ComexstatClient(
        base_url="https://example.test",
        opener=opener,
        sleeper=delays.append,
        **overrides,
    )
    return client, attempts


def collect_one(client):
    query = CollectionQuery(
        TradeFlow.EXPORT, YearMonth(2026, 9), YearMonth(2026, 9), (NcmCode("04090000"),)
    )
    return client.collect(query)


SUCCESS_BODY = b'{"success": true, "data": {"list": []}}'


def test_collect_retries_rate_limit_honoring_retry_after():
    delays = []
    client, attempts = client_with_outcomes(
        [http_error(429, retry_after="7"), SUCCESS_BODY], delays
    )
    assert collect_one(client) == []
    assert len(attempts) == 3
    assert delays == [7.0]


def test_collect_retries_server_error_with_exponential_backoff():
    delays = []
    client, attempts = client_with_outcomes(
        [http_error(503), http_error(500), SUCCESS_BODY], delays
    )
    assert collect_one(client) == []
    assert len(attempts) == 4
    assert delays == [1.0, 2.0]


def test_collect_retries_transient_network_failure():
    import urllib.error

    delays = []
    client, attempts = client_with_outcomes(
        [urllib.error.URLError("connection reset"), SUCCESS_BODY], delays
    )
    assert collect_one(client) == []
    assert len(attempts) == 3
    assert delays == [1.0]


def test_collect_does_not_retry_client_error():
    delays = []
    client, attempts = client_with_outcomes([http_error(400), SUCCESS_BODY], delays)
    with pytest.raises(ComexstatError, match="HTTP Error 400"):
        collect_one(client)
    assert len(attempts) == 1
    assert delays == []


def test_collect_retries_truncated_json_body():
    delays = []
    client, attempts = client_with_outcomes([b'{"success":', SUCCESS_BODY], delays)
    assert collect_one(client) == []
    assert len(attempts) == 3
    assert delays == [1.0]


def test_collect_gives_up_after_max_attempts():
    delays = []
    client, attempts = client_with_outcomes(
        [http_error(503), http_error(503), http_error(503), SUCCESS_BODY], delays
    )
    with pytest.raises(ComexstatError, match="HTTP Error 503"):
        collect_one(client)
    assert len(attempts) == 3
    assert delays == [1.0, 2.0]


def test_collect_gives_up_when_retry_after_exceeds_the_wait_budget():
    delays = []
    client, attempts = client_with_outcomes(
        [http_error(429, retry_after="3600"), SUCCESS_BODY], delays
    )
    with pytest.raises(ComexstatError, match="Retry-After"):
        collect_one(client)
    assert len(attempts) == 1
    assert delays == []


def test_retry_after_http_date_falls_back_to_backoff():
    delays = []
    client, _attempts = client_with_outcomes(
        [http_error(429, retry_after="Wed, 30 Dec 2026 00:00:00 GMT"), SUCCESS_BODY],
        delays,
    )
    assert collect_one(client) == []
    assert delays == [1.0]


@pytest.mark.parametrize(
    "overrides",
    [{"max_attempts": 0}, {"retry_base_delay_seconds": -1.0}],
)
def test_client_rejects_invalid_retry_configuration(overrides):
    with pytest.raises(DomainError):
        ComexstatClient(**overrides)


def test_collect_retries_response_cut_mid_body():
    import http.client

    class CutResponse(FakeResponse):
        def read(self):
            raise http.client.IncompleteRead(b"partial")

    delays = []
    attempts = []

    def opener(request, timeout):
        attempts.append(request)
        if len(attempts) == 1:
            return CutResponse(b"")
        return FakeResponse(SUCCESS_BODY)

    client = ComexstatClient(
        base_url="https://example.test", opener=opener, sleeper=delays.append
    )
    assert collect_one(client) == []
    assert len(attempts) == 3
    assert delays == [1.0]


def test_collect_requests_and_decodes_gzip_body():
    import email.message
    import gzip

    class GzipResponse(FakeResponse):
        def __init__(self, body):
            super().__init__(body)
            self.headers = email.message.Message()
            self.headers["Content-Encoding"] = "gzip"

    delays = []
    attempts = []

    def opener(request, timeout):
        attempts.append(request)
        return GzipResponse(gzip.compress(SUCCESS_BODY))

    client = ComexstatClient(
        base_url="https://example.test", opener=opener, sleeper=delays.append
    )
    assert collect_one(client) == []
    assert attempts[0].get_header("Accept-encoding") == "gzip"
    assert delays == []


def test_collect_retries_truncated_gzip_body():
    import email.message

    class BrokenGzipResponse(FakeResponse):
        def __init__(self):
            import gzip

            super().__init__(gzip.compress(SUCCESS_BODY)[:12])
            self.headers = email.message.Message()
            self.headers["Content-Encoding"] = "gzip"

    delays = []
    attempts = []

    def opener(request, timeout):
        attempts.append(request)
        if len(attempts) == 1:
            return BrokenGzipResponse()
        return FakeResponse(SUCCESS_BODY)

    client = ComexstatClient(
        base_url="https://example.test", opener=opener, sleeper=delays.append
    )
    assert collect_one(client) == []
    assert len(attempts) == 3
    assert delays == [1.0]


def test_collect_retries_tls_failure():
    import ssl

    delays = []
    client, attempts = client_with_outcomes(
        [ssl.SSLError("record layer failure"), SUCCESS_BODY], delays
    )
    assert collect_one(client) == []
    assert len(attempts) == 3
    assert delays == [1.0]


def totals_transport(detailed_rows, totals_rows, calls=None):
    def transport(url, payload):
        if calls is not None:
            calls.append(payload["details"])
        rows = detailed_rows if payload["details"] else totals_rows
        return {"success": True, "data": {"list": rows}}

    return transport


def test_collect_cross_checks_detail_sums_against_the_slice_total():
    calls = []
    totals = [{"year": "2026", "monthNumber": "09", "metricFOB": "958483", "metricKG": "271793"}]
    client = ComexstatClient(
        transport=totals_transport([RAW_ROW], totals, calls),
        get_transport=fake_get_transport([]),
    )
    assert len(collect_one(client)) == 1
    assert calls == [["ncm", "country", "state"], []]


@pytest.mark.parametrize(
    "totals",
    [
        [{"year": "2026", "monthNumber": "09", "metricFOB": "958484", "metricKG": "271793"}],
        [{"year": "2026", "monthNumber": "09", "metricFOB": "958483", "metricKG": "271794"}],
        [],
        [
            {"year": "2026", "monthNumber": "09", "metricFOB": "958483", "metricKG": "271793"},
            {"year": "2026", "monthNumber": "09", "metricFOB": "0", "metricKG": "0"},
        ],
    ],
)
def test_collect_aborts_when_detail_does_not_add_up_to_the_slice_total(totals):
    client = ComexstatClient(
        transport=totals_transport([RAW_ROW], totals),
        get_transport=fake_get_transport([]),
    )
    with pytest.raises(ComexstatError, match="does not add up"):
        collect_one(client)


def test_collect_aborts_when_detail_is_empty_but_the_slice_total_is_not():
    totals = [{"year": "2026", "monthNumber": "09", "metricFOB": "1", "metricKG": "1"}]
    client = ComexstatClient(transport=totals_transport([], totals))
    with pytest.raises(ComexstatError, match="does not add up"):
        collect_one(client)


def test_collect_accepts_an_empty_slice_with_an_empty_total():
    client = ComexstatClient(transport=totals_transport([], []))
    assert collect_one(client) == []
