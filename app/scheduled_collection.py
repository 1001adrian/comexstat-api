import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from app.collection_batch import CollectionBatch
from app.config import ConfigurationError
from app.domain import DomainError, NcmCode, TradeFlow, YearMonth

DEFAULT_MONTHS = 3
DEFAULT_LAG_MONTHS = 1


@dataclass(frozen=True)
class ScheduledCollection:
    flows: tuple[TradeFlow, ...]
    ncm_codes: tuple[NcmCode, ...]
    months: int = DEFAULT_MONTHS
    lag_months: int = DEFAULT_LAG_MONTHS

    def __post_init__(self) -> None:
        if not self.flows:
            raise DomainError("scheduled collection needs at least one flow")
        if len(set(self.flows)) != len(self.flows):
            raise DomainError("scheduled collection repeats a flow")
        if not self.ncm_codes:
            raise DomainError("scheduled collection needs at least one NCM code")
        if self.months < 1:
            raise DomainError("scheduled collection months must be at least 1")
        if self.lag_months < 0:
            raise DomainError("scheduled collection lag_months must not be negative")

    @classmethod
    def from_environment(
        cls, environ: Mapping[str, str] | None = None
    ) -> "ScheduledCollection":
        values = os.environ if environ is None else environ
        return cls(
            flows=flows_from(values.get("COLLECT_FLOWS")),
            ncm_codes=ncm_codes_from(values.get("COLLECT_NCM_CODES")),
            months=integer_from(values, "COLLECT_MONTHS", DEFAULT_MONTHS, minimum=1),
            lag_months=integer_from(
                values, "COLLECT_LAG_MONTHS", DEFAULT_LAG_MONTHS, minimum=0
            ),
        )

    def window(self, today: date) -> tuple[YearMonth, YearMonth]:
        last = today.year * 12 + today.month - 1 - self.lag_months
        first = last - self.months + 1
        return month_at(first), month_at(last)

    def batches(self, today: date) -> list[CollectionBatch]:
        start, end = self.window(today)
        return [
            CollectionBatch(flow=flow, start=start, end=end, ncm_codes=self.ncm_codes)
            for flow in self.flows
        ]


def month_at(index: int) -> YearMonth:
    return YearMonth(index // 12, index % 12 + 1)


def flows_from(raw: str | None) -> tuple[TradeFlow, ...]:
    if raw is None or not raw.strip():
        return (TradeFlow.EXPORT, TradeFlow.IMPORT)
    flows = []
    for part in raw.split(","):
        name = part.strip().lower()
        if not name:
            continue
        try:
            flows.append(TradeFlow(name))
        except ValueError as error:
            raise ConfigurationError(
                "COLLECT_FLOWS must list export and/or import, comma-separated"
            ) from error
    if not flows:
        raise ConfigurationError(
            "COLLECT_FLOWS must list export and/or import, comma-separated"
        )
    return tuple(flows)


def ncm_codes_from(raw: str | None) -> tuple[NcmCode, ...]:
    if raw is None or not raw.strip():
        raise ConfigurationError(
            "COLLECT_NCM_CODES is required: comma-separated 8-digit NCM codes"
        )
    return tuple(NcmCode(part) for part in raw.split(",") if part.strip())


def integer_from(
    environ: Mapping[str, str], name: str, default: int, minimum: int
) -> int:
    raw = environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigurationError(f"{name} must be an integer") from error
    if value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    return value
