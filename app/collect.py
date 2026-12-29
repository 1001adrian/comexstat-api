import argparse
import json
import sys
from dataclasses import asdict

from sqlalchemy.exc import IntegrityError

from app.collection_storage import require_writer, store_collection
from app.comexstat import CollectionQuery, ComexstatClient, ComexstatError, parse_period
from app.config import database_url_from_environment
from app.database import Database
from app.domain import DomainError, EmailAddress, NcmCode, TradeFlow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.collect",
        description="Collect trade rows from the Comexstat API for exactly one month "
        "and one NCM code per execution; loop in the scheduler for more. Dry-run by "
        "default: rows are fetched, parsed and summarized, nothing is written. With "
        "--write, the collected slice replaces the stored one in a single "
        "transaction; an empty response never deletes stored rows.",
    )
    parser.add_argument("--flow", choices=[flow.value for flow in TradeFlow], required=True)
    parser.add_argument("--from", dest="start", required=True, metavar="YYYY-MM")
    parser.add_argument("--to", dest="end", required=True, metavar="YYYY-MM")
    parser.add_argument("--ncm", action="append", required=True, metavar="CODE")
    parser.add_argument("--sample", type=int, default=3)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--writer-email", metavar="EMAIL")
    return parser


def main(arguments: list[str]) -> int:
    parser = build_parser()
    options = parser.parse_args(arguments)
    if options.write and not options.writer_email:
        parser.error("--write requires --writer-email")
    if len(options.ncm) != 1:
        parser.error("exactly one --ncm is required; run one NCM per execution")
    database = None
    try:
        start = parse_period(options.start)
        end = parse_period(options.end)
        if start != end:
            parser.error("--from must equal --to; run one month per execution")
        query = CollectionQuery(
            flow=TradeFlow(options.flow),
            start=start,
            end=end,
            ncm_codes=tuple(NcmCode(code) for code in options.ncm),
        )
        database = Database(database_url_from_environment()) if options.write else None
        writer_email = EmailAddress(options.writer_email) if options.write else None
        if database is not None:
            require_writer(database, writer_email)
        rows = ComexstatClient().collect(query)
        summary = {
            "dry_run": not options.write,
            "flow": query.flow.value,
            "rows": len(rows),
            "sample": [serializable(row) for row in rows[: max(options.sample, 0)]],
        }
        if database is not None:
            result = store_collection(database, query, rows, writer_email)
            summary["deleted"] = result.deleted
            summary["inserted"] = result.inserted
            summary["skipped_empty_response"] = result.skipped_empty_response
    except (DomainError, ComexstatError) as error:
        print(f"collection failed: {error}", file=sys.stderr)
        return 1
    except IntegrityError:
        print(
            "collection failed: stored data conflicts with the collected slice; "
            "nothing was written",
            file=sys.stderr,
        )
        return 1
    finally:
        if database is not None:
            database.dispose()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def serializable(row) -> dict:
    values = asdict(row)
    values["flow"] = row.flow.value
    values["period"] = f"{row.period.year:04d}-{row.period.month:02d}"
    values["ncm_code"] = str(row.ncm_code)
    values["country_code"] = str(row.country_code)
    values["state_code"] = str(row.state_code())
    return values


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
