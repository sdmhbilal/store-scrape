"""Usage: python -m app.pipeline.cli {import,duplicates,review,price}"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.pipeline.duplicates import find_candidates, review
from app.pipeline.importer import ImportFailed, import_crawl
from app.pipeline.pricing import MULTIPLIER_FILE, PricingError, read_multipliers, replace_rules


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "import":
        return import_crawl(get_engine(), args.crawl_run_id)
    with Session(get_engine()) as session, session.begin():
        if args.command == "duplicates":
            return {"pending": find_candidates(session)}
        if args.command == "review":
            review(session, args.candidate_id, args.decision, args.reviewer, args.note)
            return {"candidate": args.candidate_id, "decision": args.decision}
        rules = read_multipliers(args.file)
        return {"rules": len(rules), "variants_repriced": replace_rules(session, rules)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.pipeline.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("import", help="update the catalog from a finished crawl")
    command.add_argument("crawl_run_id", type=int)
    commands.add_parser("duplicates", help="refresh the duplicate review list")
    command = commands.add_parser("review", help="record a decision on a possible duplicate")
    command.add_argument("candidate_id", type=int)
    command.add_argument("decision", choices=["confirmed", "rejected"])
    command.add_argument("--reviewer", required=True)
    command.add_argument("--note")
    command = commands.add_parser("price", help="load multipliers and recalculate prices")
    command.add_argument("--file", type=Path, default=MULTIPLIER_FILE)
    args = parser.parse_args(argv)
    configure_logging(get_settings().log_level)
    try:
        print(json.dumps(run(args), indent=2))
    except (ImportFailed, PricingError, ValueError, OSError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
