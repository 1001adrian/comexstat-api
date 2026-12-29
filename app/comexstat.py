import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.domain import BrazilianState, DomainError, NcmCode, TradeFlow, YearMonth

DEFAULT_BASE_URL = "https://api-comexstat.mdic.gov.br"
Transport = Callable[[str, dict], dict]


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

    def payload(self) -> dict:
        filters = []
        if self.ncm_codes:
            filters.append(
                {"filter": "ncm", "values": [str(code) for code in self.ncm_codes]}
            )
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
    " ".join(label.casefold().split()): code for label, code in STATE_LABELS.items()
}


def state_code_for_label(label: str) -> BrazilianState:
    code = STATE_CODES_BY_LABEL.get(" ".join(label.casefold().split()))
    if code is None:
        raise ComexstatError(f"unknown Comexstat state label: {label!r}")
    return BrazilianState(code)


@dataclass(frozen=True)
class CollectedRow:
    flow: TradeFlow
    period: YearMonth
    ncm_code: NcmCode
    country_label: str
    state_label: str
    fob_value_usd_cents: int
    net_weight_kg: int

    def state_code(self) -> BrazilianState:
        return state_code_for_label(self.state_label)


def parse_row(flow: TradeFlow, raw: dict) -> CollectedRow:
    try:
        row = CollectedRow(
            flow=flow,
            period=YearMonth(int(raw["year"]), int(raw["monthNumber"])),
            ncm_code=NcmCode(str(raw["coNcm"])),
            country_label=str(raw["country"]).strip(),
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
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._transport = transport or self._post_json

    def collect(self, query: CollectionQuery) -> list[CollectedRow]:
        response = self._transport(f"{self._base_url}/general?language=pt", query.payload())
        rows = extract_rows(response)
        return [parse_row(query.flow, row) for row in rows]

    def _post_json(self, url: str, payload: dict) -> dict:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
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
