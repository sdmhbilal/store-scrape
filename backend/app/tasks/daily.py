"""The daily update: crawl TopDawg, import, refresh search, then update the store.

Usage: python -m app.tasks.daily {run,schedule}

Each step starts only if the one before it succeeded. The store step updates products that are
already there. It adds none, and never changes whether a product is visible.
"""

import argparse
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.integrations.bigcommerce.client import StoreWriter
from app.integrations.bigcommerce.sync import sync
from app.models import Source, SyncRun
from app.pipeline.importer import import_crawl
from app.scraping import queue
from app.scraping.errors import RetryableError, ScrapingError, SiteUnavailable
from app.scraping.guard import ensure_live_scraping_allowed
from app.scraping.http import PoliteClient, RateLimiter, build_http_client
from app.scraping.runner import Runner, create_run
from app.scraping.scope import load_scope
from app.scraping.search import CatalogSearch
from app.search.client import TypesenseClient
from app.search.index import CatalogIndex

log = structlog.get_logger()
LOCK_ID = 7_301_002
KIND = "daily_update"
CRAWL_TRIES = 3
WAIT_BETWEEN_TRIES = 15 * 60
# An unfinished crawl younger than this is continued instead of starting again.
RESUME_WITHIN = timedelta(hours=12)
STARTS_PER_DAY = 3  # Counts restarts after an interruption, such as the computer shutting down.
# A larger fall in the share of products in stock is more likely a fault than real sales.
MAX_STOCK_FALL = 0.20


class DailyUpdateFailed(Exception):
    pass


def crawl(engine: Engine, settings: Settings, sleep: Callable[[float], None] = time.sleep) -> int:
    """Crawl the whole scope. Continues if the site or connection fails, never if refused."""
    ensure_live_scraping_allowed(settings)
    scope = load_scope()
    with Session(engine) as session, session.begin():
        newest = session.scalar(
            select(SyncRun)
            .where(SyncRun.kind == "listing_crawl")
            .order_by(SyncRun.id.desc())
            .limit(1)
        )
        unfinished = (
            newest is not None
            and newest.status in ("running", "halted")
            and newest.scope == scope.model_dump()
            and newest.started_at > datetime.now(UTC) - RESUME_WITHIN
        )
        run_id = newest.id if unfinished else create_run(session, scope).id
    for attempt in range(1, CRAWL_TRIES + 1):
        problem = "some requests failed"
        try:
            with build_http_client() as http:
                limiter = RateLimiter(1 / settings.topdawg_requests_per_second)
                client = PoliteClient(http, limiter, {"topdawg.com"})
                runner = Runner(engine, lambda client=client: CatalogSearch.connect(client))
                if runner.execute(run_id).status == "succeeded":
                    return run_id
        except (SiteUnavailable, RetryableError) as error:
            problem = str(error)
        log.warning("crawl_attempt_failed", run_id=run_id, attempt=attempt, problem=problem)
        if attempt < CRAWL_TRIES:
            sleep(WAIT_BETWEEN_TRIES)
    raise ScrapingError(f"Crawl {run_id} did not finish: {problem}")


def _in_stock_share(engine: Engine) -> float:
    query = """SELECT coalesce(avg((is_available IS TRUE)::int), 0)
               FROM product_variants WHERE status = 'active'"""
    with engine.connect() as connection:
        return float(connection.scalar(text(query)))


def _check_stock(engine: Engine, before: float) -> None:
    """Compare with the last update that reached the store, so that a bad day cannot pass later."""
    with Session(engine) as session:
        last = session.scalar(
            select(SyncRun)
            .where(SyncRun.kind == KIND, SyncRun.status == "succeeded")
            .order_by(SyncRun.id.desc())
            .limit(1)
        )
        expected = last.scope.get("in_stock_share", before) if last else before
    now = _in_stock_share(engine)
    if now < expected - MAX_STOCK_FALL:
        raise DailyUpdateFailed(
            f"Products in stock fell from {expected:.0%} to {now:.0%}. "
            "The store was not changed. Check the crawl first"
        )


Step = tuple[str, Callable[[], dict[str, int]]]


def steps(engine: Engine, settings: Settings) -> list[Step]:
    """The work in order. Each step returns the counts to show on the dashboard."""
    state: dict[str, Any] = {}

    def crawl_step() -> dict[str, int]:
        state["crawl"] = crawl(engine, settings)
        return {"crawl_run": state["crawl"]}

    def import_step() -> dict[str, int]:
        before = _in_stock_share(engine)
        result = import_crawl(engine, state["crawl"])
        _check_stock(engine, before)
        names = ("changes_recorded", "products_created", "variants_discontinued", "rejected")
        return {"import_run": result["run_id"]} | {name: result[name] for name in names}

    def search_step() -> dict[str, int]:
        result = CatalogIndex(engine, TypesenseClient()).update()
        return {"search_indexed": result["indexed"], "search_removed": result["removed"]}

    def store_step() -> dict[str, int]:
        result = sync(engine, StoreWriter.from_settings(), set())
        names = ("updated", "unchanged", "held", "failed")
        return {"store_run": result["run_id"]} | {f"store_{name}": result[name] for name in names}

    return [
        ("crawl", crawl_step),
        ("import", import_step),
        ("search", search_step),
        ("store", store_step),
    ]


@contextmanager
def _only_one(engine: Engine) -> Iterator[None]:
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        if not connection.scalar(select(func.pg_try_advisory_lock(LOCK_ID))):
            raise DailyUpdateFailed("A daily update is already running")
        try:
            yield
        finally:
            connection.scalar(select(func.pg_advisory_unlock(LOCK_ID)))


def _start(engine: Engine) -> int:
    with Session(engine) as session, session.begin():
        # We hold the lock, so nothing is working on these any more.
        for old in session.scalars(
            select(SyncRun).where(SyncRun.kind == KIND, SyncRun.status == "running")
        ):
            old.status, old.finished_at = "failed", func.now()
            old.scope = old.scope | {"interrupted": True}
        source_id = session.scalar(select(func.min(Source.id)))
        if source_id is None:
            raise DailyUpdateFailed("The catalog is empty. Run the first crawl by hand")
        run = SyncRun(source_id=source_id, kind=KIND)
        session.add(run)
        session.flush()
        return run.id


def run_update(engine: Engine, work: list[Step]) -> dict[str, int]:
    """Do every step in order and record the result. Raises if a step fails."""
    with _only_one(engine):
        run_id = _start(engine)
        counters: dict[str, int] = {}
        for name, step in work:
            with Session(engine) as session, session.begin():
                session.get_one(SyncRun, run_id).scope = {"step": name}
            log.info("daily_step_started", run_id=run_id, step=name)
            try:
                counters |= step()
            except Exception as error:
                with Session(engine) as session, session.begin():
                    run = session.get_one(SyncRun, run_id)
                    run.status, run.counters = "failed", counters
                    run.finished_at = datetime.now(UTC)
                    message = DailyUpdateFailed(f"{name}: {error}")
                    queue.record_error(session, run_id, None, message, None)
                log.error("daily_update_failed", run_id=run_id, step=name, error=str(error))
                raise DailyUpdateFailed(f"The {name} step failed: {error}") from error
            with Session(engine) as session, session.begin():
                session.get_one(SyncRun, run_id).counters = counters
        with Session(engine) as session, session.begin():
            run = session.get_one(SyncRun, run_id)
            run.status = "succeeded"
            run.is_complete = not counters.get("store_failed") and not counters.get("store_held")
            run.scope = {"step": "finished", "in_stock_share": _in_stock_share(engine)}
            run.finished_at = datetime.now(UTC)
        log.info("daily_update_finished", run_id=run_id, **counters)
        return {"run_id": run_id} | counters


def is_due(engine: Engine, settings: Settings, now: datetime) -> bool:
    """True once a day from the set time on, so a computer that was asleep catches up."""
    local = now.astimezone(settings.daily_update_timezone)
    due = datetime.combine(local.date(), settings.daily_update_time, settings.daily_update_timezone)
    if local < due:
        due -= timedelta(days=1)
    with Session(engine) as session:
        runs = session.scalars(
            select(SyncRun).where(SyncRun.kind == KIND, SyncRun.started_at >= due)
        ).all()
    interrupted = all(r.status == "running" or r.scope.get("interrupted") for r in runs)
    return interrupted and len(runs) < STARTS_PER_DAY


def schedule(engine: Engine, settings: Settings) -> None:
    log.info(
        "daily_schedule_started",
        time=str(settings.daily_update_time),
        timezone=str(settings.daily_update_timezone),
    )
    while True:
        try:
            if is_due(engine, settings, datetime.now(UTC)):
                run_update(engine, steps(engine, settings))
        except Exception as error:  # The schedule must survive a bad day.
            log.error("daily_schedule_problem", error=str(error))
        time.sleep(60)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tasks.daily")
    parser.add_argument("command", choices=["run", "schedule"])
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    if args.command == "schedule":
        schedule(get_engine(), settings)
    try:
        print(run_update(get_engine(), steps(get_engine(), settings)))
    except DailyUpdateFailed as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
