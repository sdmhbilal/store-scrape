"""Usage: python -m app.scraping.cli {run,resume,status}"""

import argparse
import sys

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.models import SyncRun
from app.scraping.coverage import build_report
from app.scraping.errors import ScrapingError
from app.scraping.guard import ensure_live_scraping_allowed
from app.scraping.http import PoliteClient, RateLimiter, build_http_client
from app.scraping.runner import Runner, create_run
from app.scraping.scope import load_scope
from app.scraping.search import CatalogSearch


def crawl(run_id: int | None, slices: list[str]) -> None:
    settings = get_settings()
    ensure_live_scraping_allowed(settings)
    if run_id is None:
        scope = load_scope()
        with Session(get_engine()) as session, session.begin():
            run_id = create_run(session, scope.select(slices) if slices else scope).id
        print(f"Started run {run_id}", file=sys.stderr)
    with build_http_client() as http:
        limiter = RateLimiter(1 / settings.topdawg_requests_per_second)
        client = PoliteClient(http, limiter, {"topdawg.com"})
        report = Runner(get_engine(), lambda: CatalogSearch.connect(client)).execute(run_id)
    print(report.model_dump_json(indent=2))


def show_status(run_id: int) -> None:
    with Session(get_engine()) as session:
        run = session.get(SyncRun, run_id)
        if run is None:
            raise ScrapingError(f"Run {run_id} does not exist")
        print(build_report(session, run).model_dump_json(indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scraping.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="start a new crawl")
    run.add_argument("--slice", action="append", default=[], help="limit to a slice; repeatable")
    for name, text in (("resume", "continue a run"), ("status", "show a coverage report")):
        commands.add_parser(name, help=text).add_argument("run_id", type=int)
    args = parser.parse_args(argv)
    configure_logging(get_settings().log_level)
    try:
        if args.command == "status":
            show_status(args.run_id)
        else:
            crawl(getattr(args, "run_id", None), getattr(args, "slice", []))
    except (ScrapingError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
