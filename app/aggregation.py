from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain import BrazilianState, CountryCode, DomainError, NcmCode, TradeFlow, YearMonth
from app.models import TradeRecordRow


class AggregationDimension(StrEnum):
    NCM = "ncm"
    COUNTRY = "country"
    STATE = "state"
    PERIOD = "period"


@dataclass(frozen=True)
class TradeAggregate:
    record_count: int
    fob_value_usd_cents: int
    net_weight_kg: int
    ncm_code: str | None = None
    country_code: str | None = None
    state_code: str | None = None
    year: int | None = None
    month: int | None = None


@dataclass(frozen=True)
class TradeAggregation:
    dimension: AggregationDimension
    flow: TradeFlow | None = None
    year: int | None = None
    month: int | None = None
    ncm_code: NcmCode | None = None
    country_code: CountryCode | None = None
    state_code: BrazilianState | None = None
    limit: int = 50
    offset: int = 0

    def __post_init__(self) -> None:
        if self.year is not None and not YearMonth.FIRST_YEAR <= self.year <= YearMonth.LAST_YEAR:
            raise DomainError("year must be between 1997 and 2100")
        if self.month is not None and not 1 <= self.month <= 12:
            raise DomainError("month must be between 1 and 12")

    def run(self, session: Session) -> list[TradeAggregate]:
        columns = self.dimension_columns()
        fob_total = func.sum(TradeRecordRow.fob_value_usd_cents)
        statement = (
            select(
                *columns,
                func.count(),
                fob_total,
                func.sum(TradeRecordRow.net_weight_kg),
            )
            .where(*self.conditions())
            .group_by(*columns)
            .order_by(fob_total.desc(), *columns)
            .limit(self.limit)
            .offset(self.offset)
        )
        return [self.to_aggregate(row, len(columns)) for row in session.execute(statement)]

    def dimension_columns(self) -> tuple:
        return {
            AggregationDimension.NCM: (TradeRecordRow.ncm_code,),
            AggregationDimension.COUNTRY: (TradeRecordRow.country_code,),
            AggregationDimension.STATE: (TradeRecordRow.state_code,),
            AggregationDimension.PERIOD: (TradeRecordRow.year, TradeRecordRow.month),
        }[self.dimension]

    def conditions(self) -> list:
        conditions = []
        if self.flow is not None:
            conditions.append(TradeRecordRow.flow == self.flow.value)
        if self.year is not None:
            conditions.append(TradeRecordRow.year == self.year)
        if self.month is not None:
            conditions.append(TradeRecordRow.month == self.month)
        if self.ncm_code is not None:
            conditions.append(TradeRecordRow.ncm_code == str(self.ncm_code))
        if self.country_code is not None:
            conditions.append(TradeRecordRow.country_code == str(self.country_code))
        if self.state_code is not None:
            conditions.append(TradeRecordRow.state_code == str(self.state_code))
        return conditions

    def to_aggregate(self, row, dimension_size: int) -> TradeAggregate:
        values = row[:dimension_size]
        record_count, fob_total, net_weight_total = row[dimension_size:]
        return TradeAggregate(
            record_count=record_count,
            fob_value_usd_cents=int(fob_total),
            net_weight_kg=int(net_weight_total),
            **self.dimension_fields(values),
        )

    def dimension_fields(self, values) -> dict:
        if self.dimension is AggregationDimension.PERIOD:
            year, month = values
            return {"year": year, "month": month}
        field_name = {
            AggregationDimension.NCM: "ncm_code",
            AggregationDimension.COUNTRY: "country_code",
            AggregationDimension.STATE: "state_code",
        }[self.dimension]
        return {field_name: values[0]}
