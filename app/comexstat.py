import json
import urllib.error
import urllib.request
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
Transport = Callable[[str, dict], dict]
GetTransport = Callable[[str], dict]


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
                "collection must cover exactly one month; run one month per execution"
            )
        if len(self.ncm_codes) != 1:
            raise DomainError(
                "collection must cover exactly one NCM code; run one NCM per execution"
            )

    def payload(self) -> dict:
        filters = [{"filter": "ncm", "values": [str(code) for code in self.ncm_codes]}]
        return {
            "flow": self.flow.value,
            "monthDetail": True,
            "period": {"from": period_label(self.start), "to": period_label(self.end)},
            "filters": filters,
            "details": ["ncm", "country", "state"],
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
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._transport = transport or self._post_json
        self._get_transport = get_transport or self._get_json
        self._country_ids: dict[str, str] | None = None
        self._country_codes: dict[str, CountryCode] = {}

    def collect(self, query: CollectionQuery) -> list[CollectedRow]:
        response = self._transport(f"{self._base_url}/general?language=pt", query.payload())
        raw_rows = extract_rows(response)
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
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        return self._send(request)

    def _get_json(self, url: str) -> dict:
        request = urllib.request.Request(
            url, headers={"Accept": "application/json"}, method="GET"
        )
        return self._send(request)

    def _send(self, request: urllib.request.Request) -> dict:
        try:
            with urllib.request.urlopen(request, timeout=self._timeout_seconds) as response:
                return json.loads(response.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise ComexstatError(f"Comexstat request failed: {error}") from error


def extract_rows(response: dict) -> list[dict]:
    if not isinstance(response, dict) or response.get("success") is not True:
        raise ComexstatError("Comexstat response did not report success")
    data = response.get("data")
    rows = data.get("list") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ComexstatError("Comexstat response has no data list")
    return rows
