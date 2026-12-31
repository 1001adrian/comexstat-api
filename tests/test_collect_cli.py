import json

from app import collect
from app.collection_batch import BatchAborted, SliceOutcome
from app.comexstat import CollectionQuery
from app.domain import NcmCode, TradeFlow, YearMonth


def test_cli_prints_partial_summary_when_the_batch_aborts(monkeypatch, capsys):
    query = CollectionQuery(
        TradeFlow.EXPORT, YearMonth(2026, 11), YearMonth(2026, 11), (NcmCode("04090000"),)
    )
    outcome = SliceOutcome(query=query, error="database is down")

    class FakeDatabase:
        def __init__(self, url):
            pass

        def dispose(self):
            pass

    monkeypatch.setattr(collect, "Database", FakeDatabase)
    monkeypatch.setattr(collect, "database_url_from_environment", lambda: "unused")
    monkeypatch.setattr(collect, "require_writer", lambda database, email: 1)
    monkeypatch.setattr(
        collect,
        "run_batch",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            BatchAborted((outcome,), "database is down")
        ),
    )
    code = collect.main(
        [
            "--flow", "export",
            "--from", "2026-11",
            "--to", "2026-12",
            "--ncm", "04090000",
            "--write",
            "--writer-email", "writer@example.com",
            "--pause-seconds", "0",
        ]
    )
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert code == 1
    assert summary["aborted"] is True
    assert summary["planned_slices"] == 2
    assert summary["totals"]["slices"] == 1
    assert summary["slices"][0]["error"] == "database is down"
    assert "database is down" in captured.err
