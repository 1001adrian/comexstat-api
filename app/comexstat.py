import gzip
import http.client
import json
import ssl
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.domain import (
    BrazilianState,
    CountryCode,
    DomainError,
    NcmCode,
    TradeFlow,
    YearMonth,
)

DEFAULT_BASE_URL = "https://api-comexstat.mdic.gov.br"
MAXIMUM_RETRY_DELAY_SECONDS = 60.0
Transport = Callable[[str, dict], dict]
GetTransport = Callable[[str], dict]
Opener = Callable[..., object]
Sleeper = Callable[[float], None]


class ComexstatError(RuntimeError):
    pass


@dataclass(frozen=True)
class CollectionQuery:
    flow: TradeFlow
    start: YearMonth
    end: YearMonth
    ncm_codes: tuple[NcmCode, ...] = ()

    def __post_init__(self) -> None:
        if (self.start.year, self.start.month) > (self.end.year, self.end.month):
            raise DomainError("collection period start must not be after its end")
        if self.start != self.end:
            raise DomainError(
                "collection slice must cover exactly one month; the batch loops over months"
            )
        if len(self.ncm_codes) != 1:
            raise DomainError(
                "collection slice must cover exactly one NCM code; the batch loops over NCM codes"
            )

    def payload(self) -> dict:
        return self._payload(["ncm", "country", "state"])

    def totals_payload(self) -> dict:
        return self._payload([])

    def _payload(self, details: list[str]) -> dict:
        filters = [{"filter": "ncm", "values": [str(code) for code in self.ncm_codes]}]
        return {
            "flow": self.flow.value,
            "monthDetail": True,
            "period": {"from": period_label(self.start), "to": period_label(self.end)},
            "filters": filters,
            "details": details,
            "metrics": ["metricFOB", "metricKG"],
        }


def period_label(period: YearMonth) -> str:
    return f"{period.year:04d}-{period.month:02d}"


def parse_period(label: str) -> YearMonth:
    parts = label.split("-")
    if len(parts) != 2:
        raise DomainError("period must use YYYY-MM format")
    try:
        return YearMonth(int(parts[0]), int(parts[1]))
    except ValueError as error:
        raise DomainError("period must use YYYY-MM format") from error


def normalized_label(label: str) -> str:
    return " ".join(label.casefold().split())


STATE_LABELS = {
    "Acre": "AC",
    "Alagoas": "AL",
    "Amapá": "AP",
    "Amazonas": "AM",
    "Bahia": "BA",
    "Ceará": "CE",
    "Consumo de Bordo": "CB",
    "Distrito Federal": "DF",
    "Espírito Santo": "ES",
    "Estados Diversos - Café": "ED",
    "Exterior": "EX",
    "Goiás": "GO",
    "Maranhão": "MA",
    "Mato Grosso": "MT",
    "Mato Grosso do Sul": "MS",
    "Mercadoria Nacionalizada": "MN",
    "Minas Gerais": "MG",
    "Não Declarada": "ND",
    "Paraná": "PR",
    "Paraíba": "PB",
    "Pará": "PA",
    "Pernambuco": "PE",
    "Piauí": "PI",
    "Reexportação": "RE",
    "Rio Grande do Norte": "RN",
    "Rio Grande do Sul": "RS",
    "Rio de Janeiro": "RJ",
    "Rondônia": "RO",
    "Roraima": "RR",
    "Santa Catarina": "SC",
    "Sergipe": "SE",
    "São Paulo": "SP",
    "Tocantins": "TO",
    "Zona Não Declarada": "ZN",
}
STATE_CODES_BY_LABEL = {
    normalized_label(label): code for label, code in STATE_LABELS.items()
}


def state_code_for_label(label: str) -> BrazilianState:
    code = STATE_CODES_BY_LABEL.get(normalized_label(label))
    if code is None:
        raise ComexstatError(f"unknown Comexstat state label: {label!r}")
    return BrazilianState(code)


def country_ids_by_label(response: dict) -> dict[str, str]:
    data = response.get("data") if isinstance(response, dict) else None
    entries = data.get("list") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ComexstatError("Comexstat country table has no data list")
    ids = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("id") or not entry.get("text"):
            raise ComexstatError("Comexstat country table has an unexpected entry shape")
        country_id = str(entry["id"])
        if not country_id.isascii() or not country_id.isdigit():
            raise ComexstatError(
                f"Comexstat country table has a non-numeric country id: {country_id!r}"
            )
        label = normalized_label(str(entry["text"]))
        if label in ids:
            raise ComexstatError(
                f"Comexstat country table repeats the country label: {entry['text']!r}"
            )
        ids[label] = country_id
    return ids


def country_code_from_detail(response: dict) -> CountryCode:
    data = response.get("data") if isinstance(response, dict) else None
    code = data.get("coPaisIsoa3") if isinstance(data, dict) else None
    if not isinstance(code, str) or not code.strip():
        raise ComexstatError("Comexstat country detail has no ISO alpha-3 code")
    try:
        return CountryCode(code)
    except DomainError as error:
        raise ComexstatError(
            f"Comexstat country detail has an invalid ISO alpha-3 code: {code!r}"
        ) from error


@dataclass(frozen=True)
class CollectedRow:
    flow: TradeFlow
    period: YearMonth
    ncm_code: NcmCode
    country_label: str
    country_code: CountryCode
    state_label: str
    fob_value_usd_cents: int
    net_weight_kg: int

    def state_code(self) -> BrazilianState:
        return state_code_for_label(self.state_label)


def country_label_of(raw: dict) -> str:
    label = raw.get("country") if isinstance(raw, dict) else None
    if not isinstance(label, str) or not label.strip():
        raise ComexstatError(f"unexpected Comexstat row shape: {sorted(raw)}")
    return label.strip()


def parse_row(flow: TradeFlow, raw: dict, country_code: CountryCode) -> CollectedRow:
    try:
        row = CollectedRow(
            flow=flow,
            period=YearMonth(int(raw["year"]), int(raw["monthNumber"])),
            ncm_code=NcmCode(str(raw["coNcm"])),
            country_label=country_label_of(raw),
            country_code=country_code,
            state_label=str(raw["state"]).strip(),
            fob_value_usd_cents=usd_cents(raw["metricFOB"]),
            net_weight_kg=int(Decimal(str(raw["metricKG"]))),
        )
    except (KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise ComexstatError(f"unexpected Comexstat row shape: {sorted(raw)}") from error
    row.state_code()
    return row


def usd_cents(value: object) -> int:
    cents = Decimal(str(value)) * 100
    if cents != cents.to_integral_value():
        raise ComexstatError("metricFOB must resolve to whole USD cents")
    return int(cents)


class ComexstatClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 180.0,
        transport: Transport | None = None,
        get_transport: GetTransport | None = None,
        max_attempts: int = 3,
        retry_base_delay_seconds: float = 1.0,
        opener: Opener | None = None,
        sleeper: Sleeper | None = None,
    ) -> None:
        if max_attempts < 1:
            raise DomainError("max_attempts must be at least 1")
        if retry_base_delay_seconds < 0:
            raise DomainError("retry_base_delay_seconds must not be negative")
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._transport = transport or self._post_json
        self._get_transport = get_transport or self._get_json
        self._max_attempts = max_attempts
        self._retry_base_delay_seconds = retry_base_delay_seconds
        self._opener = opener or urllib.request.urlopen
        self._sleeper = sleeper or time.sleep
        self._country_ids: dict[str, str] | None = None
        self._country_codes: dict[str, CountryCode] = {}

    def collect(self, query: CollectionQuery) -> list[CollectedRow]:
        url = f"{self._base_url}/general?language=pt"
        raw_rows = extract_rows(self._transport(url, query.payload()))
        totals_rows = extract_rows(self._transport(url, query.totals_payload()))
        verify_slice_total(query, raw_rows, totals_rows)
        codes = self._resolve_country_codes([country_label_of(row) for row in raw_rows])
        return [
            parse_row(query.flow, row, codes[normalized_label(country_label_of(row))])
            for row in raw_rows
        ]

    def _resolve_country_codes(self, labels: list[str]) -> dict[str, CountryCode]:
        for label in labels:
            key = normalized_label(label)
            if key not in self._country_codes:
                self._country_codes[key] = self._fetch_country_code(label, key)
        return self._country_codes

    def _fetch_country_code(self, label: str, key: str) -> CountryCode:
        if self._country_ids is None:
            response = self._get_transport(f"{self._base_url}/tables/countries?language=pt")
            self._country_ids = country_ids_by_label(response)
        country_id = self._country_ids.get(key)
        if country_id is None:
            raise ComexstatError(f"unknown Comexstat country label: {label!r}")
        detail = self._get_transport(
            f"{self._base_url}/tables/countries/{country_id}?language=pt"
        )
        return country_code_from_detail(detail)

    def _post_json(self, url: str, payload: dict) -> dict:
        def build_request() -> urllib.request.Request:
            return urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                },
                method="POST",
            )

        return self._send(build_request)

    def _get_json(self, url: str) -> dict:
        def build_request() -> urllib.request.Request:
            return urllib.request.Request(
                url,
                headers={"Accept": "application/json", "Accept-Encoding": "gzip"},
                method="GET",
            )

        return self._send(build_request)

    def _send(self, build_request: Callable[[], urllib.request.Request]) -> dict:
        for attempt in range(1, self._max_attempts + 1):
            try:
                with self._opener(
                    build_request(), timeout=self._timeout_seconds
                ) as response:
                    return json.loads(decoded_body(response).decode())
            except urllib.error.HTTPError as error:
                error.close()
                retry_after = retry_after_seconds(error.headers)
                if retry_after is not None and retry_after > MAXIMUM_RETRY_DELAY_SECONDS:
                    raise ComexstatError(
                        f"Comexstat request failed: {error}; Retry-After "
                        f"{retry_after:g}s exceeds the "
                        f"{MAXIMUM_RETRY_DELAY_SECONDS:g}s wait budget, giving up "
                        "instead of returning early"
                    ) from error
                if not self._is_retryable_status(error.code) or attempt == self._max_attempts:
                    raise ComexstatError(f"Comexstat request failed: {error}") from error
                self._sleeper(self._retry_delay(attempt, error.headers))
            except (
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
                http.client.IncompleteRead,
                ssl.SSLError,
                json.JSONDecodeError,
                UnicodeDecodeError,
                gzip.BadGzipFile,
                EOFError,
                zlib.error,
            ) as error:
                if attempt == self._max_attempts:
                    raise ComexstatError(f"Comexstat request failed: {error}") from error
                self._sleeper(self._retry_delay(attempt, None))
        raise ComexstatError("Comexstat request failed: no attempt was made")

    def _is_retryable_status(self, status_code: int) -> bool:
        return status_code == 429 or status_code >= 500

    def _retry_delay(self, attempt: int, headers: object) -> float:
        retry_after = retry_after_seconds(headers)
        delay = (
            retry_after
            if retry_after is not None
            else self._retry_base_delay_seconds * 2 ** (attempt - 1)
        )
        return min(delay, MAXIMUM_RETRY_DELAY_SECONDS)


def decoded_body(response: object) -> bytes:
    body = response.read()
    headers = getattr(response, "headers", None)
    encoding = headers.get("Content-Encoding", "") if headers is not None else ""
    if "gzip" in encoding.casefold():
        return gzip.decompress(body)
    return body


def retry_after_seconds(headers: object) -> float | None:
    value = headers.get("Retry-After") if headers is not None else None
    if value is None:
        return None
    try:
        seconds = float(str(value).strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def extract_rows(response: dict) -> list[dict]:
    if not isinstance(response, dict) or response.get("success") is not True:
        raise ComexstatError("Comexstat response did not report success")
    data = response.get("data")
    rows = data.get("list") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ComexstatError("Comexstat response has no data list")
    return rows


def metric_totals(raw: dict) -> tuple[int, int]:
    try:
        return usd_cents(raw["metricFOB"]), int(Decimal(str(raw["metricKG"])))
    except (KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise ComexstatError(f"unexpected Comexstat row shape: {sorted(raw)}") from error


def verify_slice_total(
    query: CollectionQuery, raw_rows: list[dict], totals_rows: list[dict]
) -> None:
    detail = (
        tuple(
            sum(values)
            for values in zip(
                *(metric_totals(row) for row in raw_rows), strict=True
            )
        )
        if raw_rows
        else (0, 0)
    )
    if not totals_rows:
        total = (0, 0)
    elif len(totals_rows) == 1:
        total = metric_totals(totals_rows[0])
        try:
            period = YearMonth(
                int(totals_rows[0]["year"]), int(totals_rows[0]["monthNumber"])
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ComexstatError(
                f"unexpected Comexstat row shape: {sorted(totals_rows[0])}"
            ) from error
        if period != query.start:
            raise ComexstatError(
                "Comexstat slice total does not add up: total is for "
                f"{period_label(period)}, slice is {period_label(query.start)}"
            )
    else:
        raise ComexstatError(
            "Comexstat slice total does not add up: expected one total row, "
            f"got {len(totals_rows)}"
        )
    if detail != total:
        raise ComexstatError(
            "Comexstat detail does not add up to the slice total: detail sums to "
            f"{detail[0]} FOB cents and {detail[1]} kg, total says "
            f"{total[0]} FOB cents and {total[1]} kg; aborting instead of "
            "storing a partial slice"
        )
