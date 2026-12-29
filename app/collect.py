import argparse
import json
import sys
from dataclasses import asdict

from app.comexstat import CollectionQuery, ComexstatClient, ComexstatError, parse_period
from app.domain import DomainError, NcmCode, TradeFlow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.collect",
        description="Collect trade rows from the Comexstat API. Dry-run only for now: "
        "rows are fetched, parsed and summarized, nothing is written to the database.",
    )
    parser.add_argument("--flow", choices=[flow.value for flow in TradeFlow], required=True)
    parser.add_argument("--from", dest="start", required=True, metavar="YYYY-MM")
    parser.add_argument("--to", dest="end", required=True, metavar="YYYY-MM")
    parser.add_argument("--ncm", action="append", default=[], metavar="CODE")
    parser.add_argument("--sample", type=int, default=3)
    return parser


def main(arguments: list[str]) -> int:
    options = build_parser().parse_args(arguments)
    try:
        query = CollectionQuery(
            flow=TradeFlow(options.flow),
            start=parse_period(options.start),
            end=parse_period(options.end),
            ncm_codes=tuple(NcmCode(code) for code in options.ncm),
        )
        rows = ComexstatClient().collect(query)
    except (DomainError, ComexstatError) as error:
        print(f"collection failed: {error}", file=sys.stderr)
        return 1
    summary = {
        "dry_run": True,
        "flow": query.flow.value,
        "rows": len(rows),
        "sample": [serializable(row) for row in rows[: max(options.sample, 0)]],
    }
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
