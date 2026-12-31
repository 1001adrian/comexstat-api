import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.collection_storage import InfrastructureError, StorageResult
from app.comexstat import CollectedRow, CollectionQuery, ComexstatError
from app.domain import DomainError, NcmCode, TradeFlow, YearMonth

MAXIMUM_SLICES_PER_RUN = 120
CollectSlice = Callable[[CollectionQuery], list[CollectedRow]]
StoreSlice = Callable[[CollectionQuery, list[CollectedRow]], StorageResult]
Sleeper = Callable[[float], None]


@dataclass(frozen=True)
class CollectionBatch:
    flow: TradeFlow
    start: YearMonth
    end: YearMonth
    ncm_codes: tuple[NcmCode, ...]

    def __post_init__(self) -> None:
        if (self.start.year, self.start.month) > (self.end.year, self.end.month):
            raise DomainError("collection period start must not be after its end")
        if not self.ncm_codes:
            raise DomainError("collection batch needs at least one NCM code")
        if len(set(self.ncm_codes)) != len(self.ncm_codes):
            raise DomainError("collection batch repeats an NCM code")
        if self.slice_count() > MAXIMUM_SLICES_PER_RUN:
            raise DomainError(
                f"collection batch covers {self.slice_count()} slices; "
                f"one run is capped at {MAXIMUM_SLICES_PER_RUN}, split it into "
                "smaller runs"
            )

    def slice_count(self) -> int:
        return len(months_between(self.start, self.end)) * len(self.ncm_codes)

    def slices(self) -> list[CollectionQuery]:
        return [
            CollectionQuery(flow=self.flow, start=month, end=month, ncm_codes=(code,))
            for month in months_between(self.start, self.end)
            for code in self.ncm_codes
        ]


def months_between(start: YearMonth, end: YearMonth) -> list[YearMonth]:
    first = start.year * 12 + start.month - 1
    last = end.year * 12 + end.month - 1
    return [YearMonth(index // 12, index % 12 + 1) for index in range(first, last + 1)]


@dataclass(frozen=True)
class SliceOutcome:
    query: CollectionQuery
    rows: tuple[CollectedRow, ...] = ()
    storage: StorageResult | None = None
    error: str | None = None
    infrastructure_error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None


class BatchAborted(RuntimeError):
    def __init__(self, outcomes: tuple[SliceOutcome, ...], error: str) -> None:
        super().__init__(error)
        self.outcomes = outcomes
        self.error = error


def run_batch(
    batch: CollectionBatch,
    collect_slice: CollectSlice,
    store_slice: StoreSlice | None = None,
    pause_seconds: float = 1.0,
    sleeper: Sleeper | None = None,
) -> list[SliceOutcome]:
    if pause_seconds < 0:
        raise DomainError("pause_seconds must not be negative")
    pause = sleeper or time.sleep
    outcomes = []
    for position, query in enumerate(batch.slices()):
        if position and pause_seconds:
            pause(pause_seconds)
        outcome = run_slice(query, collect_slice, store_slice)
        outcomes.append(outcome)
        if outcome.infrastructure_error is not None:
            raise BatchAborted(tuple(outcomes), outcome.infrastructure_error)
    return outcomes


def run_slice(
    query: CollectionQuery,
    collect_slice: CollectSlice,
    store_slice: StoreSlice | None,
) -> SliceOutcome:
    rows: tuple[CollectedRow, ...] = ()
    try:
        rows = tuple(collect_slice(query))
        storage = store_slice(query, list(rows)) if store_slice is not None else None
    except (DomainError, ComexstatError) as error:
        return SliceOutcome(query=query, rows=rows, error=str(error))
    except IntegrityError:
        return SliceOutcome(
            query=query,
            rows=rows,
            error="stored data conflicts with the collected slice; nothing was written",
        )
    except (InfrastructureError, SQLAlchemyError) as error:
        message = f"infrastructure failure, batch aborted: {error}"
        return SliceOutcome(
            query=query, rows=rows, error=message, infrastructure_error=message
        )
    return SliceOutcome(query=query, rows=rows, storage=storage)
