import json
from datetime import date

import pytest

from app import collect_scheduled
from app.collection_batch import BatchAborted, SliceOutcome
from app.config import ConfigurationError
from app.domain import DomainError, NcmCode, TradeFlow, YearMonth
from app.scheduled_collection import ScheduledCollection

HONEY = NcmCode("04090000")


def plan(**overrides):
    values = {"flows": (TradeFlow.EXPORT,), "ncm_codes": (HONEY,)}
    values.update(overrides)
    return ScheduledCollection(**values)


def test_window_covers_the_last_closed_months_across_the_year_boundary():
    scheduled = plan(months=3, lag_months=1)
    assert scheduled.window(date(2027, 1, 15)) == (YearMonth(2026, 10), YearMonth(2026, 12))


def test_window_with_zero_lag_ends_in_the_current_month():
    scheduled = plan(months=1, lag_months=0)
    assert scheduled.window(date(2027, 1, 1)) == (YearMonth(2027, 1), YearMonth(2027, 1))


def test_batches_expand_one_per_flow_over_the_same_window():
    scheduled = plan(flows=(TradeFlow.EXPORT, TradeFlow.IMPORT), months=2)
    batches = scheduled.batches(date(2027, 3, 10))
    assert [batch.flow for batch in batches] == [TradeFlow.EXPORT, TradeFlow.IMPORT]
    assert all(batch.start == YearMonth(2027, 1) for batch in batches)
    assert all(batch.end == YearMonth(2027, 2) for batch in batches)


@pytest.mark.parametrize(
    "overrides",
    [
        {"flows": ()},
        {"flows": (TradeFlow.EXPORT, TradeFlow.EXPORT)},
        {"ncm_codes": ()},
        {"months": 0},
        {"lag_months": -1},
    ],
)
def test_plan_rejects_invalid_shapes(overrides):
    with pytest.raises(DomainError):
        plan(**overrides)


def test_environment_defaults_collect_both_flows_for_three_closed_months():
    scheduled = ScheduledCollection.from_environment(
        {"COLLECT_NCM_CODES": "04090000"}
    )
    assert scheduled.flows == (TradeFlow.EXPORT, TradeFlow.IMPORT)
    assert scheduled.months == 3
    assert scheduled.lag_months == 1


def test_environment_reads_every_setting():
    scheduled = ScheduledCollection.from_environment(
        {
            "COLLECT_NCM_CODES": "04090000, 12345678",
            "COLLECT_FLOWS": "import",
            "COLLECT_MONTHS": "6",
            "COLLECT_LAG_MONTHS": "2",
        }
    )
    assert scheduled.flows == (TradeFlow.IMPORT,)
    assert scheduled.ncm_codes == (HONEY, NcmCode("12345678"))
    assert scheduled.months == 6
    assert scheduled.lag_months == 2


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"COLLECT_NCM_CODES": "  "},
        {"COLLECT_NCM_CODES": "04090000", "COLLECT_FLOWS": "exports"},
        {"COLLECT_NCM_CODES": "04090000", "COLLECT_MONTHS": "0"},
        {"COLLECT_NCM_CODES": "04090000", "COLLECT_MONTHS": "three"},
        {"COLLECT_NCM_CODES": "04090000", "COLLECT_LAG_MONTHS": "-1"},
    ],
)
def test_environment_rejects_missing_or_invalid_settings(environ):
    with pytest.raises((ConfigurationError, DomainError)):
        ScheduledCollection.from_environment(environ)


def successful_outcomes(batch, collect_slice, store_slice, pause_seconds):
    return [SliceOutcome(query=query) for query in batch.slices()]


def test_cli_dry_run_reports_the_window_and_every_flow(monkeypatch, capsys):
    monkeypatch.setenv("COLLECT_NCM_CODES", "04090000")
    monkeypatch.setattr(collect_scheduled, "run_batch", successful_outcomes)
    code = collect_scheduled.main(["--pause-seconds", "0"], today=date(2027, 1, 15))
    summary = json.loads(capsys.readouterr().out)
    assert code == 0
    assert summary["dry_run"] is True
    assert summary["window"] == {"from": "2026-10", "to": "2026-12"}
    assert [batch["flow"] for batch in summary["batches"]] == ["export", "import"]
    assert all(batch["planned_slices"] == 3 for batch in summary["batches"])


def test_cli_failed_slice_still_runs_the_other_flow_and_exits_nonzero(
    monkeypatch, capsys
):
    monkeypatch.setenv("COLLECT_NCM_CODES", "04090000")
    attempted = []

    def failing_export(batch, collect_slice, store_slice, pause_seconds):
        attempted.append(batch.flow)
        if batch.flow is TradeFlow.EXPORT:
            return [SliceOutcome(query=batch.slices()[0], error="api is down")]
        return successful_outcomes(batch, collect_slice, store_slice, pause_seconds)

    monkeypatch.setattr(collect_scheduled, "run_batch", failing_export)
    code = collect_scheduled.main(["--pause-seconds", "0"], today=date(2027, 1, 15))
    summary = json.loads(capsys.readouterr().out)
    assert code == 1
    assert attempted == [TradeFlow.EXPORT, TradeFlow.IMPORT]
    assert summary["batches"][0]["totals"]["failed"] == 1
    assert summary["batches"][1]["totals"]["failed"] == 0


def test_cli_aborted_batch_reports_the_partial_summary(monkeypatch, capsys):
    monkeypatch.setenv("COLLECT_NCM_CODES", "04090000")

    def aborting(batch, collect_slice, store_slice, pause_seconds):
        outcome = SliceOutcome(query=batch.slices()[0], error="database is down")
        raise BatchAborted((outcome,), "database is down")

    monkeypatch.setattr(collect_scheduled, "run_batch", aborting)
    code = collect_scheduled.main(["--pause-seconds", "0"], today=date(2027, 1, 15))
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert code == 1
    assert len(summary["batches"]) == 1
    assert summary["batches"][0]["aborted"] is True
    assert "database is down" in captured.err


def test_cli_write_without_a_writer_is_refused(monkeypatch):
    monkeypatch.setenv("COLLECT_NCM_CODES", "04090000")
    monkeypatch.delenv("COLLECT_WRITER_EMAIL", raising=False)
    with pytest.raises(SystemExit):
        collect_scheduled.main(["--write"], today=date(2027, 1, 15))


def test_cli_missing_ncm_configuration_fails_loudly(monkeypatch, capsys):
    monkeypatch.delenv("COLLECT_NCM_CODES", raising=False)
    code = collect_scheduled.main([], today=date(2027, 1, 15))
    assert code == 1
    assert "COLLECT_NCM_CODES" in capsys.readouterr().err
