from dataclasses import dataclass

from sqlalchemy import delete, select

from app.comexstat import CollectedRow, CollectionQuery
from app.database import Database
from app.domain import DomainError, EmailAddress, NonNegativeAmount
from app.models import TradeRecordRow, UserRecord


@dataclass(frozen=True)
class StorageResult:
    deleted: int
    inserted: int
    aggregated_duplicates: int
    skipped_empty_response: bool


def require_writer(database: Database, email: EmailAddress) -> int:
    with database.session() as session:
        return writer_id(session, email)


def writer_id(session, email: EmailAddress) -> int:
    user = session.scalar(select(UserRecord).where(UserRecord.email == str(email)))
    if user is None or not user.can_write:
        raise DomainError("collection writer must be an existing user with write permission")
    return user.id


def store_collection(
    database: Database,
    query: CollectionQuery,
    rows: list[CollectedRow],
    writer_email: EmailAddress,
) -> StorageResult:
    aggregated = aggregate_rows(query, rows)
    with database.session() as session:
        author_id = writer_id(session, writer_email)
        if not aggregated:
            return StorageResult(0, 0, 0, skipped_empty_response=True)
        deleted = session.execute(delete(TradeRecordRow).where(*slice_conditions(query)))
        session.add_all(
            record_row(query, dimensions, amounts, author_id)
            for dimensions, amounts in aggregated.items()
        )
        session.commit()
    return StorageResult(
        deleted=deleted.rowcount,
        inserted=len(aggregated),
        aggregated_duplicates=len(rows) - len(aggregated),
        skipped_empty_response=False,
    )


def aggregate_rows(
    query: CollectionQuery, rows: list[CollectedRow]
) -> dict[tuple, tuple[int, int]]:
    aggregated: dict[tuple, tuple[int, int]] = {}
    for row in rows:
        dimensions = dimensions_of(query, row)
        fob_cents, weight_kg = aggregated.get(dimensions, (0, 0))
        totals = (fob_cents + row.fob_value_usd_cents, weight_kg + row.net_weight_kg)
        NonNegativeAmount(totals[0], "fob_value_usd_cents")
        NonNegativeAmount(totals[1], "net_weight_kg")
        aggregated[dimensions] = totals
    return aggregated


def dimensions_of(query: CollectionQuery, row: CollectedRow) -> tuple:
    if row.flow != query.flow or not within(query, row):
        raise DomainError("collected row falls outside the requested collection slice")
    if query.ncm_codes and row.ncm_code not in query.ncm_codes:
        raise DomainError("collected row falls outside the requested collection slice")
    NonNegativeAmount(row.fob_value_usd_cents, "fob_value_usd_cents")
    NonNegativeAmount(row.net_weight_kg, "net_weight_kg")
    return (
        row.period.year,
        row.period.month,
        str(row.ncm_code),
        str(row.country_code),
        str(row.state_code()),
    )


def within(query: CollectionQuery, row: CollectedRow) -> bool:
    return period_index(query.start) <= period_index(row.period) <= period_index(query.end)


def period_index(period) -> int:
    return period.year * 12 + period.month


def slice_conditions(query: CollectionQuery) -> list:
    month_index = TradeRecordRow.year * 12 + TradeRecordRow.month
    conditions = [
        TradeRecordRow.flow == query.flow.value,
        month_index >= period_index(query.start),
        month_index <= period_index(query.end),
    ]
    if query.ncm_codes:
        conditions.append(
            TradeRecordRow.ncm_code.in_([str(code) for code in query.ncm_codes])
        )
    return conditions


def record_row(query, dimensions, amounts, author_id: int) -> TradeRecordRow:
    year, month, ncm_code, country_code, state_code = dimensions
    return TradeRecordRow(
        flow=query.flow.value,
        year=year,
        month=month,
        ncm_code=ncm_code,
        country_code=country_code,
        state_code=state_code,
        fob_value_usd_cents=amounts[0],
        net_weight_kg=amounts[1],
        created_by_id=author_id,
    )
