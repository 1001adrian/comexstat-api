from dataclasses import dataclass

from sqlalchemy import delete, select

from app.comexstat import CollectedRow, CollectionQuery
from app.database import Database
from app.domain import DomainError, EmailAddress, NonNegativeAmount
from app.models import TradeRecordRow, UserRecord


class InfrastructureError(RuntimeError):
    pass


@dataclass(frozen=True)
class StorageResult:
    deleted: int
    inserted: int
    skipped_empty_response: bool


def require_writer(database: Database, email: EmailAddress) -> int:
    with database.session() as session:
        return writer_id(session, email)


def writer_id(session, email: EmailAddress) -> int:
    user = session.scalar(select(UserRecord).where(UserRecord.email == str(email)))
    if user is None or not user.can_write:
        raise InfrastructureError(
            "collection writer must be an existing user with write permission"
        )
    return user.id


def store_collection(
    database: Database,
    query: CollectionQuery,
    rows: list[CollectedRow],
    writer_email: EmailAddress,
) -> StorageResult:
    validated = validated_rows(query, rows)
    with database.session() as session:
        author_id = writer_id(session, writer_email)
        if not validated:
            return StorageResult(0, 0, skipped_empty_response=True)
        deleted = session.execute(delete(TradeRecordRow).where(*slice_conditions(query)))
        session.add_all(
            record_row(query, dimensions, amounts, author_id)
            for dimensions, amounts in validated.items()
        )
        session.commit()
    return StorageResult(
        deleted=deleted.rowcount,
        inserted=len(validated),
        skipped_empty_response=False,
    )


def validated_rows(
    query: CollectionQuery, rows: list[CollectedRow]
) -> dict[tuple, tuple[int, int]]:
    validated: dict[tuple, tuple[int, int]] = {}
    for row in rows:
        dimensions = dimensions_of(query, row)
        if dimensions in validated:
            raise DomainError(
                "duplicate collected row key in one response; aborting instead of summing"
            )
        validated[dimensions] = (row.fob_value_usd_cents, row.net_weight_kg)
    return validated


def dimensions_of(query: CollectionQuery, row: CollectedRow) -> tuple:
    if row.flow != query.flow or row.period != query.start:
        raise DomainError("collected row falls outside the requested collection slice")
    if row.ncm_code not in query.ncm_codes:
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


def slice_conditions(query: CollectionQuery) -> list:
    return [
        TradeRecordRow.flow == query.flow.value,
        TradeRecordRow.year == query.start.year,
        TradeRecordRow.month == query.start.month,
        TradeRecordRow.ncm_code == str(query.ncm_codes[0]),
    ]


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
