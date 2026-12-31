import json

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import app.collect as collect_cli
from app.collection_storage import InfrastructureError, store_collection
from app.comexstat import CollectedRow, CollectionQuery
from app.database import Database
from app.domain import CountryCode, DomainError, EmailAddress, NcmCode, TradeFlow, YearMonth
from app.models import TradeRecordRow, UserRecord

WRITER = EmailAddress("writer@example.com")
QUERY = CollectionQuery(
    flow=TradeFlow.EXPORT,
    start=YearMonth(2026, 9),
    end=YearMonth(2026, 9),
    ncm_codes=(NcmCode("04090000"),),
)


def collected(country="USA", state="Ceará", fob=100_00, kg=10, **overrides):
    values = {
        "flow": TradeFlow.EXPORT,
        "period": YearMonth(2026, 9),
        "ncm_code": NcmCode("04090000"),
        "country_label": country,
        "country_code": CountryCode(country),
        "state_label": state,
        "fob_value_usd_cents": fob,
        "net_weight_kg": kg,
    }
    values.update(overrides)
    return CollectedRow(**values)


def seed(database_url, can_write=True):
    database = Database(database_url)
    with database.session() as session:
        user = UserRecord(
            email=str(WRITER), password_hash="unused", can_write=can_write
        )
        session.add(user)
        session.flush()
        author_id = user.id
        session.add_all(
            [
                stored(author_id, state="CE", fob=1),
                stored(author_id, country="DEU", state="SP", fob=2),
                stored(author_id, month=8, fob=3),
                stored(author_id, flow="import", fob=4),
                stored(author_id, ncm="09011110", fob=5),
            ]
        )
        session.commit()
    return database


def stored(author_id, flow="export", month=9, ncm="04090000", country="USA",
           state="CE", fob=0, kg=1):
    return TradeRecordRow(
        flow=flow,
        year=2026,
        month=month,
        ncm_code=ncm,
        country_code=country,
        state_code=state,
        fob_value_usd_cents=fob,
        net_weight_kg=kg,
        created_by_id=author_id,
    )


def snapshot(database):
    with database.session() as session:
        rows = session.scalars(select(TradeRecordRow)).all()
        return sorted(
            (row.flow, row.month, row.ncm_code, row.country_code, row.state_code,
             row.fob_value_usd_cents)
            for row in rows
        )


def test_storing_replaces_the_whole_slice_and_keeps_everything_outside_it(database_url):
    database = seed(database_url)
    result = store_collection(
        database, QUERY, [collected(fob=500_00)], WRITER
    )
    assert (result.deleted, result.inserted, result.skipped_empty_response) == (2, 1, False)
    assert snapshot(database) == [
        ("export", 8, "04090000", "USA", "CE", 3),
        ("export", 9, "04090000", "USA", "CE", 500_00),
        ("export", 9, "09011110", "USA", "CE", 5),
        ("import", 9, "04090000", "USA", "CE", 4),
    ]
    database.dispose()


def test_empty_response_never_deletes_stored_rows(database_url):
    database = seed(database_url)
    before = snapshot(database)
    result = store_collection(database, QUERY, [], WRITER)
    assert result.skipped_empty_response is True
    assert (result.deleted, result.inserted) == (0, 0)
    assert snapshot(database) == before
    database.dispose()


def test_partial_month_response_cannot_delete_the_other_month(database_url):
    database = seed(database_url)
    before = snapshot(database)
    with pytest.raises(DomainError):
        query = CollectionQuery(
            flow=TradeFlow.EXPORT,
            start=YearMonth(2026, 8),
            end=YearMonth(2026, 9),
            ncm_codes=(NcmCode("04090000"),),
        )
        store_collection(database, query, [collected(fob=500_00)], WRITER)
    assert snapshot(database) == before
    database.dispose()


def test_partial_ncm_response_cannot_delete_the_other_ncm(database_url):
    database = seed(database_url)
    before = snapshot(database)
    with pytest.raises(DomainError):
        query = CollectionQuery(
            flow=TradeFlow.EXPORT,
            start=YearMonth(2026, 9),
            end=YearMonth(2026, 9),
            ncm_codes=(NcmCode("04090000"), NcmCode("09011110")),
        )
        store_collection(database, query, [collected(fob=500_00)], WRITER)
    assert snapshot(database) == before
    database.dispose()


def test_duplicate_dimension_keys_abort_instead_of_summing(database_url):
    database = seed(database_url)
    before = snapshot(database)
    rows = [collected(fob=100_00, kg=10), collected(fob=250_00, kg=25)]
    with pytest.raises(DomainError, match="duplicate collected row key"):
        store_collection(database, QUERY, rows, WRITER)
    assert snapshot(database) == before
    database.dispose()


def test_alpha3_collision_aborts_instead_of_summing(database_url):
    database = seed(database_url)
    before = snapshot(database)
    rows = [
        collected(country_label="Estados Unidos"),
        collected(country_label="Porto Rico"),
    ]
    with pytest.raises(DomainError, match="duplicate collected row key"):
        store_collection(database, QUERY, rows, WRITER)
    assert snapshot(database) == before
    database.dispose()


def test_row_outside_the_slice_aborts_before_any_delete(database_url):
    database = seed(database_url)
    before = snapshot(database)
    rows = [collected(), collected(period=YearMonth(2026, 10))]
    with pytest.raises(DomainError):
        store_collection(database, QUERY, rows, WRITER)
    assert snapshot(database) == before
    database.dispose()


def test_negative_amount_aborts_before_any_delete(database_url):
    database = seed(database_url)
    before = snapshot(database)
    with pytest.raises(DomainError):
        store_collection(database, QUERY, [collected(fob=-1)], WRITER)
    assert snapshot(database) == before
    database.dispose()


def test_writer_must_exist_and_have_write_permission(database_url):
    database = seed(database_url, can_write=False)
    before = snapshot(database)
    with pytest.raises(InfrastructureError):
        store_collection(database, QUERY, [collected()], WRITER)
    with pytest.raises(InfrastructureError):
        store_collection(database, QUERY, [collected()], EmailAddress("ghost@example.com"))
    assert snapshot(database) == before
    database.dispose()


class FakeClient:
    def collect(self, query):
        return [collected(fob=900_00)]


def test_cli_dry_run_writes_nothing_and_write_replaces_the_slice(
    database_url, monkeypatch, capsys
):
    database = seed(database_url)
    before = snapshot(database)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(collect_cli, "ComexstatClient", FakeClient)
    arguments = ["--flow", "export", "--from", "2026-09", "--to", "2026-09",
                 "--ncm", "04090000"]
    assert collect_cli.main(arguments) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert snapshot(database) == before
    write_arguments = arguments + ["--write", "--writer-email", str(WRITER)]
    assert collect_cli.main(write_arguments) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["dry_run"] is False
    assert summary["slices"] == [
        {
            "period": "2026-09",
            "ncm_code": "04090000",
            "rows": 1,
            "deleted": 2,
            "inserted": 1,
            "skipped_empty_response": False,
        }
    ]
    assert summary["totals"] == {
        "slices": 1,
        "succeeded": 1,
        "failed": 0,
        "rows": 1,
        "deleted": 2,
        "inserted": 1,
    }
    assert ("export", 9, "04090000", "USA", "CE", 900_00) in snapshot(database)
    database.dispose()


class SliceClient:
    def collect(self, query):
        return [
            collected(
                period=query.start,
                ncm_code=query.ncm_codes[0],
                fob=700_00,
            )
        ]


def test_cli_loops_over_months_and_ncm_codes_slice_by_slice(
    database_url, monkeypatch, capsys
):
    database = seed(database_url)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(collect_cli, "ComexstatClient", SliceClient)
    arguments = [
        "--flow", "export", "--from", "2026-08", "--to", "2026-09",
        "--ncm", "04090000", "--ncm", "09011110",
        "--pause-seconds", "0",
        "--write", "--writer-email", str(WRITER),
    ]
    assert collect_cli.main(arguments) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["totals"]["slices"] == 4
    assert summary["totals"]["failed"] == 0
    assert summary["totals"]["inserted"] == 4
    stored = snapshot(database)
    for month in (8, 9):
        for ncm in ("04090000", "09011110"):
            assert ("export", month, ncm, "USA", "CE", 700_00) in stored
    assert ("import", 9, "04090000", "USA", "CE", 4) in stored
    database.dispose()


def test_cli_failed_slice_exits_nonzero_and_keeps_the_other_slices(
    database_url, monkeypatch, capsys
):
    database = seed(database_url)
    monkeypatch.setenv("DATABASE_URL", database_url)

    class FlakyClient:
        def collect(self, query):
            if str(query.ncm_codes[0]) == "09011110":
                raise collect_cli.ComexstatError("Comexstat request failed: HTTP 503")
            return SliceClient().collect(query)

    monkeypatch.setattr(collect_cli, "ComexstatClient", FlakyClient)
    arguments = [
        "--flow", "export", "--from", "2026-09", "--to", "2026-09",
        "--ncm", "04090000", "--ncm", "09011110",
        "--pause-seconds", "0",
        "--write", "--writer-email", str(WRITER),
    ]
    assert collect_cli.main(arguments) == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["totals"]["succeeded"] == 1
    assert summary["totals"]["failed"] == 1
    assert "HTTP 503" in summary["slices"][1]["error"]
    stored = snapshot(database)
    assert ("export", 9, "04090000", "USA", "CE", 700_00) in stored
    assert ("export", 9, "09011110", "USA", "CE", 5) in stored
    database.dispose()


def test_cli_requires_at_least_one_ncm():
    with pytest.raises(SystemExit):
        collect_cli.main(
            ["--flow", "export", "--from", "2026-09", "--to", "2026-09"]
        )


def test_cli_rejects_duplicate_ncm_before_collecting(monkeypatch, capsys):
    def forbidden_client():
        raise AssertionError("client must not be created for an invalid batch")

    monkeypatch.setattr(collect_cli, "ComexstatClient", forbidden_client)
    arguments = [
        "--flow", "export", "--from", "2026-09", "--to", "2026-09",
        "--ncm", "04090000", "--ncm", "04090000",
    ]
    assert collect_cli.main(arguments) == 1
    assert "repeats an NCM" in capsys.readouterr().err


def test_cli_reports_integrity_error_without_traceback(database_url, monkeypatch, capsys):
    database = seed(database_url)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(collect_cli, "ComexstatClient", FakeClient)

    def conflicting_store(*args, **kwargs):
        raise IntegrityError("insert", {}, Exception("duplicate key"))

    monkeypatch.setattr(collect_cli, "store_collection", conflicting_store)
    arguments = ["--flow", "export", "--from", "2026-09", "--to", "2026-09",
                 "--ncm", "04090000", "--write", "--writer-email", str(WRITER)]
    assert collect_cli.main(arguments) == 1
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert "nothing was written" in summary["slices"][0]["error"]
    assert "Traceback" not in captured.err
    database.dispose()
