import argparse
import json
import os
import sys
from datetime import date
from functools import partial

from sqlalchemy.exc import SQLAlchemyError

from app.collect import summary_of
from app.collection_batch import BatchAborted, run_batch
from app.collection_storage import InfrastructureError, require_writer, store_collection
from app.comexstat import ComexstatClient, ComexstatError, period_label
from app.config import ConfigurationError, database_url_from_environment
from app.database import Database
from app.domain import DomainError, EmailAddress
from app.scheduled_collection import ScheduledCollection


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.collect_scheduled",
        description="Collect the scheduled Comexstat window: the last "
        "COLLECT_MONTHS closed months (ending COLLECT_LAG_MONTHS before the "
        "current month, so an unfinished month is never collected) for the "
        "NCM codes in COLLECT_NCM_CODES and the flows in COLLECT_FLOWS "
        "(export and import by default). Recollecting the whole window on "
        "every run is deliberate: each slice replaces the stored one, so "
        "MDIC revisions of recent months are picked up without keeping "
        "state. Dry-run by default; with --write every slice is stored as "
        "the writer named by --writer-email or COLLECT_WRITER_EMAIL. A "
        "failed slice does not stop the other flow, but the run exits "
        "non-zero so the scheduler surfaces it.",
    )
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--writer-email", metavar="EMAIL")
    parser.add_argument("--pause-seconds", type=float, default=1.0)
    return parser


def main(arguments: list[str], today: date | None = None) -> int:
    parser = build_parser()
    options = parser.parse_args(arguments)
    writer_value = options.writer_email or os.environ.get("COLLECT_WRITER_EMAIL")
    if options.write and not writer_value:
        parser.error("--write requires --writer-email or COLLECT_WRITER_EMAIL")
    run_date = today or date.today()
    database = None
    summaries = []
    failed = False
    try:
        plan = ScheduledCollection.from_environment()
        batches = plan.batches(run_date)
        database = Database(database_url_from_environment()) if options.write else None
        writer_email = EmailAddress(writer_value) if options.write else None
        if database is not None:
            require_writer(database, writer_email)
        store_slice = None
        if database is not None:
            store_slice = partial(store_collection, database, writer_email=writer_email)
        client = ComexstatClient()
        for batch in batches:
            try:
                outcomes = run_batch(
                    batch,
                    client.collect,
                    store_slice,
                    pause_seconds=options.pause_seconds,
                )
            except BatchAborted as aborted:
                summaries.append(
                    summary_of(
                        batch, list(aborted.outcomes), options.write, 0, aborted.error
                    )
                )
                print(f"scheduled collection aborted: {aborted.error}", file=sys.stderr)
                failed = True
                break
            summaries.append(summary_of(batch, outcomes, options.write))
            failed = failed or not all(outcome.succeeded for outcome in outcomes)
    except (
        ConfigurationError,
        DomainError,
        ComexstatError,
        InfrastructureError,
        SQLAlchemyError,
    ) as error:
        print(f"scheduled collection failed: {error}", file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.dispose()
    start, end = plan.window(run_date)
    print(
        json.dumps(
            {
                "dry_run": not options.write,
                "window": {"from": period_label(start), "to": period_label(end)},
                "batches": summaries,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
