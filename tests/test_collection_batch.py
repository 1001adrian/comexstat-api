import pytest
from sqlalchemy.exc import IntegrityError

from app.collection_batch import (
    MAXIMUM_SLICES_PER_RUN,
    CollectionBatch,
    months_between,
    run_batch,
)
from app.collection_storage import StorageResult
from app.comexstat import CollectedRow, ComexstatError, period_label
from app.domain import CountryCode, DomainError, NcmCode, TradeFlow, YearMonth

HONEY = NcmCode("04090000")
COFFEE = NcmCode("09011110")


NOVEMBER = YearMonth(2026, 11)
FEBRUARY = YearMonth(2027, 2)


def batch(start=NOVEMBER, end=FEBRUARY, codes=(HONEY, COFFEE)):
    return CollectionBatch(flow=TradeFlow.EXPORT, start=start, end=end, ncm_codes=codes)


def row_for(query):
    return CollectedRow(
        flow=query.flow,
        period=query.start,
        ncm_code=query.ncm_codes[0],
        country_label="Estados Unidos",
        country_code=CountryCode("USA"),
        state_label="Ceará",
        fob_value_usd_cents=100_00,
        net_weight_kg=10,
    )


def test_months_between_crosses_the_year_boundary():
    months = months_between(YearMonth(2026, 11), YearMonth(2027, 2))
    assert [period_label(month) for month in months] == [
        "2026-11",
        "2026-12",
        "2027-01",
        "2027-02",
    ]


def test_slices_expand_month_by_month_then_ncm():
    slices = batch().slices()
    assert [(period_label(query.start), str(query.ncm_codes[0])) for query in slices] == [
        ("2026-11", "04090000"),
        ("2026-11", "09011110"),
        ("2026-12", "04090000"),
        ("2026-12", "09011110"),
        ("2027-01", "04090000"),
        ("2027-01", "09011110"),
        ("2027-02", "04090000"),
        ("2027-02", "09011110"),
    ]
    assert all(query.start == query.end and len(query.ncm_codes) == 1 for query in slices)


def test_batch_rejects_reversed_period_empty_and_duplicate_ncm_codes():
    with pytest.raises(DomainError, match="must not be after"):
        batch(start=YearMonth(2027, 2), end=YearMonth(2026, 11))
    with pytest.raises(DomainError, match="at least one NCM"):
        batch(codes=())
    with pytest.raises(DomainError, match="repeats an NCM"):
        batch(codes=(HONEY, HONEY))


def test_batch_caps_slices_per_run():
    codes = tuple(NcmCode(f"{index:08d}") for index in range(10))
    at_cap = batch(start=YearMonth(2026, 1), end=YearMonth(2026, 12), codes=codes)
    assert at_cap.slice_count() == MAXIMUM_SLICES_PER_RUN
    with pytest.raises(DomainError, match="capped at 120"):
        batch(start=YearMonth(2026, 1), end=YearMonth(2027, 1), codes=codes)


def test_run_batch_stores_each_slice_and_pauses_between_slices():
    stored = []
    pauses = []

    def store(query, rows):
        stored.append((period_label(query.start), str(query.ncm_codes[0]), len(rows)))
        return StorageResult(deleted=0, inserted=len(rows), skipped_empty_response=False)

    outcomes = run_batch(
        batch(end=YearMonth(2026, 12)),
        lambda query: [row_for(query)],
        store,
        pause_seconds=0.5,
        sleeper=pauses.append,
    )
    assert [outcome.succeeded for outcome in outcomes] == [True, True, True, True]
    assert stored == [
        ("2026-11", "04090000", 1),
        ("2026-11", "09011110", 1),
        ("2026-12", "04090000", 1),
        ("2026-12", "09011110", 1),
    ]
    assert pauses == [0.5, 0.5, 0.5]


def test_failed_slice_does_not_stop_the_others():
    def collect(query):
        if query.ncm_codes[0] == COFFEE and query.start == YearMonth(2026, 11):
            raise ComexstatError("unknown Comexstat country label: 'A Designar'")
        return [row_for(query)]

    stored = []
    outcomes = run_batch(
        batch(end=YearMonth(2026, 12)),
        collect,
        lambda query, rows: stored.append(str(query.ncm_codes[0]))
        or StorageResult(0, len(rows), False),
        pause_seconds=0,
    )
    assert [outcome.succeeded for outcome in outcomes] == [True, False, True, True]
    assert "A Designar" in outcomes[1].error
    assert stored == ["04090000", "04090000", "09011110"]


def test_store_conflict_is_isolated_to_its_slice_and_keeps_the_row_count():
    def store(query, rows):
        if query.start == YearMonth(2026, 11):
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return StorageResult(0, len(rows), False)

    outcomes = run_batch(
        batch(end=YearMonth(2026, 12), codes=(HONEY,)),
        lambda query: [row_for(query)],
        store,
        pause_seconds=0,
    )
    assert [outcome.succeeded for outcome in outcomes] == [False, True]
    assert len(outcomes[0].rows) == 1
    assert "nothing was written" in outcomes[0].error


def test_run_batch_without_store_is_a_dry_run():
    outcomes = run_batch(
        batch(end=YearMonth(2026, 11), codes=(HONEY,)),
        lambda query: [row_for(query)],
        pause_seconds=0,
    )
    assert outcomes[0].succeeded
    assert outcomes[0].storage is None
    assert len(outcomes[0].rows) == 1


def test_run_batch_rejects_a_negative_pause_before_collecting():
    collected = []
    with pytest.raises(DomainError, match="pause_seconds"):
        run_batch(
            batch(),
            lambda query: collected.append(query) or [],
            pause_seconds=-1,
        )
    assert collected == []


def test_infrastructure_failure_aborts_the_batch_keeping_partial_outcomes():
    from sqlalchemy.exc import OperationalError

    from app.collection_batch import BatchAborted

    collected = []

    def collect(query):
        collected.append(period_label(query.start))
        return [row_for(query)]

    def store(query, rows):
        if query.start == YearMonth(2026, 12):
            raise OperationalError("insert", {}, Exception("database is down"))
        return StorageResult(0, len(rows), False)

    with pytest.raises(BatchAborted) as raised:
        run_batch(
            batch(end=YearMonth(2027, 1), codes=(HONEY,)),
            collect,
            store,
            pause_seconds=0,
        )
    outcomes = raised.value.outcomes
    assert [outcome.succeeded for outcome in outcomes] == [True, False]
    assert "database is down" in raised.value.error
    assert "database is down" in outcomes[1].error
    assert collected == ["2026-11", "2026-12"]


def test_revoked_writer_permission_aborts_the_batch():
    from app.collection_batch import BatchAborted
    from app.collection_storage import InfrastructureError

    def store(query, rows):
        raise InfrastructureError("collection writer permission was revoked")

    with pytest.raises(BatchAborted) as raised:
        run_batch(
            batch(end=YearMonth(2026, 12), codes=(HONEY,)),
            lambda query: [row_for(query)],
            store,
            pause_seconds=0,
        )
    assert len(raised.value.outcomes) == 1
    assert "revoked" in raised.value.error
