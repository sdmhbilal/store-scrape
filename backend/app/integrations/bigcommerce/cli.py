"""Usage: python -m app.integrations.bigcommerce.cli {dry-run,sync}"""

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.integrations.bigcommerce.client import StoreError, StoreReader, StoreWriter
from app.integrations.bigcommerce.planner import Plan, make_plan
from app.integrations.bigcommerce.sync import sync
from app.models import Source, SyncRun

REPORT = Path(__file__).parents[4] / "data" / "bigcommerce" / "dry-run.json"


def record(session: Session, plan: Plan) -> int | None:
    """Keep the totals in the run history, so that they appear on the dashboard."""
    source_id = session.scalar(select(func.min(Source.id)))
    if source_id is None:
        return None
    run = SyncRun(
        source_id=source_id,
        kind="bigcommerce_dry_run",
        scope={"category": plan.category},
        status="succeeded",
        is_complete=True,
        counters={"checked": plan.products_checked, "ready_except_price": plan.ready_except_price}
        | {f"would_{action}": plan.actions.get(action, 0) for action in ("create", "update")}
        | {f"held_{reason}": count for reason, count in plan.held_because.items()},
        finished_at=func.clock_timestamp(),
    )
    session.add(run)
    session.flush()
    return run.id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.integrations.bigcommerce.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("dry-run", help="show what a sync would do; sends nothing")
    command.add_argument("--category", help='for example "Pets" or "Pets > Dogs"')
    command.add_argument("--examples", type=int, default=20, help="products to show in full")
    command = commands.add_parser(
        "sync", help="update products already in the store, and add the ones you name"
    )
    command.add_argument(
        "--products", type=int, nargs="+", default=[], metavar="ID", help="catalog IDs to add"
    )
    command.add_argument(
        "--add", type=int, default=0, metavar="N", help="choose and add N more new products"
    )
    command.add_argument("--category", help="choose them only from this category")
    args = parser.parse_args(argv)
    if args.command == "sync" and (args.add < 0 or (args.category and not args.add)):
        parser.error("--add must be positive, and --category needs --add")
    configure_logging(get_settings().log_level)
    try:
        if args.command == "sync":
            result = sync(
                get_engine(),
                StoreWriter.from_settings(),
                set(args.products),
                args.add,
                args.category,
            )
            print(json.dumps(result, indent=2))
            return 1 if result["failed"] else 0
        with Session(get_engine()) as session, session.begin():
            plan = make_plan(
                session, StoreReader.from_settings(), args.category, max(0, args.examples)
            )
            if not plan.products_checked:
                raise StoreError("No active products match this category")
            run_id = record(session, plan)
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    except StoreError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"run_id": run_id} | plan.model_dump(exclude={"examples"}), indent=2))
    print(f"Nothing was sent. Full examples: {REPORT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
