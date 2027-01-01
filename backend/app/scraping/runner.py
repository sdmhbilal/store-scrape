"""Runs a crawl. All progress is in Postgres, so any run can be resumed."""

import math
import random
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from app.models import CrawlQueueItem, Source, SourceProductRecord, SyncRun
from app.scraping import queue
from app.scraping.coverage import CoverageReport, build_report, collected
from app.scraping.errors import (
    CrawlHalted,
    RequestFailed,
    RetryableError,
    ScrapingError,
    SiteUnavailable,
)
from app.scraping.scope import Scope, Slice
from app.scraping.search import CatalogSearch, Filter, can_quote
from app.scraping.store import store_page

log = structlog.get_logger()
LOCK_ID = 7_301_001  # Any fixed number. It allows one TopDawg crawl at a time.
SPLIT_FIELDS = ["section", "category", "brand"]
RECHECK_BATCH = 50  # Product groups asked for in one request.


@dataclass(frozen=True)
class Policy:
    max_attempts: int = 5
    lease_seconds: float = 180
    backoff_base: float = 5
    backoff_cap: float = 300
    max_consecutive_failures: int = 5
    max_retry_after: float = 900
    # A larger slice is divided until each part is at most this size.
    max_partition: int = 5_000
    per_page: int = 250
    groups_per_page: int = 50

    def backoff(self, attempt: int) -> float:
        ceiling = min(self.backoff_cap, self.backoff_base * 2 ** (attempt - 1))
        return random.uniform(ceiling / 2, ceiling)


def create_run(session: Session, scope: Scope) -> SyncRun:
    source = session.scalar(select(Source).where(Source.code == "topdawg"))
    if source is None:
        source = Source(
            code="topdawg", name="TopDawg", kind="website", permission_status="reported"
        )
        session.add(source)
        session.flush()
    run = SyncRun(source_id=source.id, kind="listing_crawl", scope=scope.model_dump())
    session.add(run)
    session.flush()
    for item in scope.slices:
        if not item.partial:
            _enqueue_slice(session, run.id, item)
    return run


def _enqueue_slice(session: Session, run_id: int, item: Slice) -> int:
    filters: list[Filter] = [{"field": item.field, "op": "in", "values": [item.value]}]
    split = [field for field in SPLIT_FIELDS if field != item.field]
    return queue.enqueue(session, run_id, item.name, "plan", [{"filters": filters, "split": split}])


class Runner:
    def __init__(
        self,
        engine: Engine,
        connect: Callable[[], CatalogSearch],
        policy: Policy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._engine = engine
        self._connect = connect
        self._policy = policy or Policy()
        self._sleep = sleep
        self._failures = 0

    def execute(self, run_id: int) -> CoverageReport:
        """Work through a run until it finishes or must halt."""
        with self._only_one_crawl():
            scope = self._open(run_id)
            try:
                search = self._connect()
                while self._step(run_id, scope, search):
                    pass
            except ScrapingError as error:
                self._halt(run_id, error)
                raise
            return self._close(run_id)

    @contextmanager
    def _only_one_crawl(self) -> Iterator[None]:
        with self._engine.connect() as connection:
            if not connection.scalar(select(func.pg_try_advisory_lock(LOCK_ID))):
                raise ScrapingError("Another crawl is already running")
            try:
                yield
            finally:
                connection.scalar(select(func.pg_advisory_unlock(LOCK_ID)))

    def _open(self, run_id: int) -> Scope:
        with Session(self._engine) as session, session.begin():
            run = session.get(SyncRun, run_id)
            if run is None:
                raise ScrapingError(f"Run {run_id} does not exist")
            if run.status == "succeeded":
                raise ScrapingError(f"Run {run_id} has already finished")
            # We hold the crawl lock, so any remaining lease belongs to a dead process.
            session.execute(
                update(CrawlQueueItem)
                .where(CrawlQueueItem.run_id == run_id, CrawlQueueItem.status == "leased")
                .values(leased_until=func.now() - queue.seconds(1))
            )
            if run.status == "failed":
                session.execute(
                    update(CrawlQueueItem)
                    .where(CrawlQueueItem.run_id == run_id, CrawlQueueItem.status == "failed")
                    .values(status="queued", attempts=0, next_attempt_at=func.now())
                )
            run.status, run.finished_at = "running", None
            run.counters = {k: v for k, v in run.counters.items() if k != "collected"}
            return Scope.model_validate(run.scope)

    def _step(self, run_id: int, scope: Scope, search: CatalogSearch) -> bool:
        """Handle one request. Returns False when nothing is left to do."""
        with Session(self._engine, expire_on_commit=False) as session, session.begin():
            item = queue.claim(
                session, run_id, self._policy.lease_seconds, self._policy.max_attempts
            )
            if item is None:
                wait = queue.seconds_until_next(session, run_id)
                if wait is None:
                    # Partial slices top up the total, so they start after the full ones.
                    partial = [s for s in scope.slices if s.partial]
                    if any([_enqueue_slice(session, run_id, s) for s in partial]):
                        return True
                    return bool(partial) and self._recheck(session, run_id, partial)
        if item is None:
            self._sleep(min(max(wait, 0.1), 60))
            return True
        try:
            self._process(run_id, item, scope, search)
            self._failures = 0
        except RetryableError as error:
            self._retry(run_id, item, error)
        except RequestFailed as error:
            log.warning("request_failed", run_id=run_id, item_id=item.id, error=str(error))
            with Session(self._engine) as session, session.begin():
                queue.record_error(session, run_id, item.id, error, error.http_status)
                queue.fail(session, item.id)
        except CrawlHalted:
            with Session(self._engine) as session, session.begin():
                queue.release(session, item.id)
            raise
        return True

    @staticmethod
    def _recheck(session: Session, run_id: int, partial: list[Slice]) -> bool:
        """Ask for known groups that the partial slices did not reach this time.

        Without this, records collected by an earlier crawl would silently go out of date.
        """
        run = session.get_one(SyncRun, run_id)
        if "rechecked_groups" in run.counters:
            return False
        record, total = SourceProductRecord, 0
        for item in partial:
            groups = session.scalars(
                select(record.source_group_id)
                .where(
                    record.source_id == run.source_id,
                    record.last_run_id != run_id,
                    record.raw[item.field].astext == item.value,
                )
                .distinct()
                .order_by(record.source_group_id)
            ).all()
            batches = [
                list(groups[start : start + RECHECK_BATCH])
                for start in range(0, len(groups), RECHECK_BATCH)
            ]
            requests = [
                {"filters": [{"field": "group_id", "op": "in", "values": batch}]}
                for batch in batches
            ]
            queue.enqueue(session, run_id, item.name, "plan_group", requests)
            total += len(groups)
        run.counters = run.counters | {"rechecked_groups": total}
        return total > 0

    def _process(
        self, run_id: int, item: CrawlQueueItem, scope: Scope, search: CatalogSearch
    ) -> None:
        policy, request = self._policy, item.request
        filters: list[Filter] = request["filters"]
        partial = next(s.partial for s in scope.slices if s.name == item.slice)
        follow_up: list[tuple[str, list[dict[str, Any]]]] = []
        page = None
        changes: dict[str, int] = {}

        if item.kind == "plan":
            split = request["split"]
            plan = search.count(filters, facet=split[0] if split else None)
            if plan.found > policy.max_partition and split:
                follow_up.append(("plan", self._divide(filters, split, plan.facets, plan.found)))
            else:
                size = policy.groups_per_page if partial else policy.per_page
                pages = math.ceil(plan.found / size)
                kind = "group_page" if partial else "page"
                numbered = [{"filters": filters, "page": n} for n in range(1, pages + 1)]
                follow_up.append((kind, numbered))
        elif item.kind == "group_page":
            with Session(self._engine) as session:
                enough = collected(session, run_id) >= scope.target_records
            if enough:
                changes["skipped_requests"] = 1
            else:
                page = search.group_page(filters, request["page"], policy.groups_per_page)
                groups: list[list[Filter]] = [
                    [{"field": "group_id", "op": "in", "values": [group]}]
                    for group in page.truncated_groups
                ]
                follow_up.append(("plan_group", [{"filters": f} for f in groups]))
        elif item.kind == "plan_group":
            # Fetched even after the target is met, so that no group is left split.
            pages = math.ceil(search.count(filters).found / policy.per_page)
            follow_up.append(
                ("page", [{"filters": filters, "page": n} for n in range(1, pages + 1)])
            )
        else:
            page = search.page(filters, request["page"], policy.per_page)

        # The results, the new requests and the queue status are saved together.
        with Session(self._engine) as session, session.begin():
            run = session.get_one(SyncRun, run_id, with_for_update=True)
            if page is not None:
                changes |= store_page(session, run.source_id, run_id, page)
            for kind, requests in follow_up:
                queue.enqueue(session, run_id, item.slice, kind, requests)
            queue.finish(session, item.id)
            counters = dict(run.counters)
            for name, amount in changes.items():
                counters[name] = counters.get(name, 0) + amount
            if item.kind == "plan" and len(filters) == 1:
                counters["reported"] = counters.get("reported", {}) | {item.slice: plan.found}
            run.counters = counters

    @staticmethod
    def _divide(
        filters: list[Filter], split: list[str], facets: dict[str, dict[str, int]], found: int
    ) -> list[dict[str, Any]]:
        """One request per facet value, plus one for records no listed value covers."""
        field, rest = split[0], split[1:]
        values = {v: n for v, n in facets.get(field, {}).items() if can_quote(v)}
        parts: list[Filter] = [{"field": field, "op": "in", "values": [v]} for v in values]
        if sum(values.values()) < found and values:
            parts.append({"field": field, "op": "not_in", "values": sorted(values)})
        if not parts:
            return [{"filters": filters, "split": rest}]
        return [{"filters": [*filters, part], "split": rest} for part in parts]

    def _retry(self, run_id: int, item: CrawlQueueItem, error: RetryableError) -> None:
        self._failures += 1
        delay = max(self._policy.backoff(item.attempts), error.retry_after or 0)
        too_many = self._failures >= self._policy.max_consecutive_failures
        too_long = (error.retry_after or 0) > self._policy.max_retry_after
        log.warning("request_retry", run_id=run_id, item_id=item.id, error=str(error), delay=delay)
        with Session(self._engine) as session, session.begin():
            queue.record_error(session, run_id, item.id, error, error.http_status)
            if too_many or too_long:
                queue.release(session, item.id)
            elif item.attempts >= self._policy.max_attempts:
                queue.fail(session, item.id)
            else:
                queue.retry_later(session, item.id, delay)
        if too_long:
            raise SiteUnavailable(f"The site asked for a {error.retry_after:.0f}s wait")
        if too_many:
            raise SiteUnavailable(f"{self._failures} failures in a row; last: {error}")
        if error.http_status == 429 or error.retry_after:
            self._sleep(delay)  # Slow down everything, not only this request.

    def _halt(self, run_id: int, error: ScrapingError) -> None:
        log.error("crawl_halted", run_id=run_id, error=str(error))
        with Session(self._engine) as session, session.begin():
            queue.record_error(session, run_id, None, error, getattr(error, "http_status", None))
            session.execute(
                update(SyncRun)
                .where(SyncRun.id == run_id)
                .values(status="halted", finished_at=func.now())
            )

    def _close(self, run_id: int) -> CoverageReport:
        with Session(self._engine) as session, session.begin():
            run = session.get_one(SyncRun, run_id)
            failed = queue.counts(session, run_id)["failed"]
            run.status = "failed" if failed else "succeeded"
            run.finished_at = func.now()
            report = build_report(session, run)
            run.is_complete = report.complete
            run.counters = run.counters | {
                "collected": {
                    "total": report.collected,
                    "slices": {s.name: s.collected for s in report.slices},
                }
            }
        log.info("crawl_finished", run_id=run_id, status=report.status, complete=report.complete)
        return report
