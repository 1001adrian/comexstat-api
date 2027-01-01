import argparse
import json
import sys
from dataclasses import asdict
from functools import partial

from app.collection_batch import BatchAborted, CollectionBatch, SliceOutcome, run_batch
from sqlalchemy.exc import SQLAlchemyError

from app.collection_storage import InfrastructureError, require_writer, store_collection
from app.comexstat import ComexstatClient, ComexstatError, parse_period, period_label
from app.config import database_url_from_environment
from app.database import Database
from app.domain import DomainError, EmailAddress, NcmCode, TradeFlow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.collect",
        description="Collect trade rows from the Comexstat API over a month range "
        "and one or more NCM codes. The run loops slice by slice, exactly one "
        "month and one NCM code per slice, so a partial response can never "
        "delete another slice. Dry-run by default: rows are fetched, parsed "
        "and summarized, nothing is written. With --write, each collected "
        "slice replaces the stored one in its own transaction; an empty "
        "response never deletes stored rows. A failed slice does not stop "
        "the others, but the run exits non-zero and reports every failure.",
    )
    parser.add_argument("--flow", choices=[flow.value for flow in TradeFlow], required=True)
    parser.add_argument("--from", dest="start", required=True, metavar="YYYY-MM")
    parser.add_argument("--to", dest="end", required=True, metavar="YYYY-MM")
    parser.add_argument("--ncm", action="append", required=True, metavar="CODE")
    parser.add_argument("--sample", type=int, default=0)
    parser.add_argument("--pause-seconds", type=float, default=1.0)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--writer-email", metavar="EMAIL")
    return parser


def main(arguments: list[str]) -> int:
    parser = build_parser()
    options = parser.parse_args(arguments)
    if options.write and not options.writer_email:
        parser.error("--write requires --writer-email")
    database = None
    try:
        batch = CollectionBatch(
            flow=TradeFlow(options.flow),
            start=parse_period(options.start),
            end=parse_period(options.end),
            ncm_codes=tuple(NcmCode(code) for code in options.ncm),
        )
        database = Database(database_url_from_environment()) if options.write else None
        writer_email = EmailAddress(options.writer_email) if options.write else None
        if database is not None:
            require_writer(database, writer_email)
        store_slice = None
        if database is not None:
            store_slice = partial(store_collection, database, writer_email=writer_email)
        try:
            outcomes = run_batch(
                batch,
                ComexstatClient().collect,
                store_slice,
                pause_seconds=options.pause_seconds,
            )
        except BatchAborted as aborted:
            print(
                json.dumps(
                    summary_of(
                        batch,
                        list(aborted.outcomes),
                        options.write,
                        options.sample,
                        aborted.error,
                    ),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            print(f"collection aborted: {aborted.error}", file=sys.stderr)
            return 1
    except (DomainError, ComexstatError, InfrastructureError, SQLAlchemyError) as error:
        print(f"collection failed: {error}", file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.dispose()
    summary = summary_of(batch, outcomes, options.write, options.sample)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all(outcome.succeeded for outcome in outcomes) else 1


def summary_of(
    batch: CollectionBatch,
    outcomes: list[SliceOutcome],
    write: bool,
    sample: int = 0,
    aborted_error: str | None = None,
) -> dict:
    return {
        "dry_run": not write,
        "planned_slices": batch.slice_count(),
        "aborted": aborted_error is not None,
        "flow": batch.flow.value,
        "slices": [slice_summary(outcome, sample) for outcome in outcomes],
        "totals": {
            "slices": len(outcomes),
            "succeeded": sum(outcome.succeeded for outcome in outcomes),
            "failed": sum(not outcome.succeeded for outcome in outcomes),
            "rows": sum(len(outcome.rows) for outcome in outcomes),
            "deleted": sum(
                outcome.storage.deleted for outcome in outcomes if outcome.storage
            ),
            "inserted": sum(
                outcome.storage.inserted for outcome in outcomes if outcome.storage
            ),
        },
    }


def slice_summary(outcome: SliceOutcome, sample: int = 0) -> dict:
    summary = {
        "period": period_label(outcome.query.start),
        "ncm_code": str(outcome.query.ncm_codes[0]),
        "rows": len(outcome.rows),
    }
    if outcome.storage is not None:
        summary["deleted"] = outcome.storage.deleted
        summary["inserted"] = outcome.storage.inserted
        summary["skipped_empty_response"] = outcome.storage.skipped_empty_response
    if outcome.error is not None:
        summary["error"] = outcome.error
    if sample > 0:
        summary["sample"] = [serializable(row) for row in outcome.rows[:sample]]
    return summary


def serializable(row) -> dict:
    values = asdict(row)
    values["flow"] = row.flow.value
    values["period"] = period_label(row.period)
    values["ncm_code"] = str(row.ncm_code)
    values["country_code"] = str(row.country_code)
    values["state_code"] = str(row.state_code())
    return values


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
