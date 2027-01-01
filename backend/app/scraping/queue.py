"""The crawl queue. Postgres holds all state, so a crash loses no work."""

from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import CrawlError, CrawlQueueItem
from app.scraping.records import stable_hash

Item = CrawlQueueItem


def seconds(value: float) -> Any:
    return func.make_interval(0, 0, 0, 0, 0, 0, value)


def enqueue(session: Session, run_id: int, slice_name: str, kind: str, requests: list[dict]) -> int:
    """Add requests, ignoring any already queued in this run. Returns the number added."""
    if not requests:
        return 0
    rows = [
        {
            "run_id": run_id,
            "slice": slice_name,
            "kind": kind,
            "request": request,
            "request_hash": stable_hash([slice_name, kind, request]),
        }
        for request in requests
    ]
    statement = insert(Item).on_conflict_do_nothing().returning(Item.id)
    return len(session.scalars(statement, rows).all())


def claim(session: Session, run_id: int, lease_seconds: float, max_attempts: int) -> Item | None:
    """Lease the oldest request that is due, including any whose lease ran out."""
    now = func.now()
    abandoned = (Item.status == "leased") & (Item.leased_until < now)
    session.execute(
        update(Item)
        .where(Item.run_id == run_id, abandoned, Item.attempts >= max_attempts)
        .values(status="failed", leased_until=None)
    )
    due = (Item.status == "queued") & (Item.next_attempt_at <= now)
    candidate = (
        select(Item.id)
        .where(Item.run_id == run_id, or_(due, abandoned))
        .order_by(Item.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    return session.scalars(
        update(Item)
        .where(Item.id == candidate)
        .values(
            status="leased", attempts=Item.attempts + 1, leased_until=now + seconds(lease_seconds)
        )
        .returning(Item)
        .execution_options(populate_existing=True)
    ).one_or_none()


def finish(session: Session, item_id: int) -> None:
    session.execute(update(Item).where(Item.id == item_id).values(status="done", leased_until=None))


def fail(session: Session, item_id: int) -> None:
    session.execute(
        update(Item).where(Item.id == item_id).values(status="failed", leased_until=None)
    )


def retry_later(session: Session, item_id: int, delay: float) -> None:
    session.execute(
        update(Item)
        .where(Item.id == item_id)
        .values(status="queued", leased_until=None, next_attempt_at=func.now() + seconds(delay))
    )


def release(session: Session, item_id: int) -> None:
    """Give a request back without counting the attempt."""
    session.execute(
        update(Item)
        .where(Item.id == item_id)
        .values(status="queued", leased_until=None, attempts=Item.attempts - 1)
    )


def record_error(
    session: Session, run_id: int, item_id: int | None, error: Exception, http_status: int | None
) -> None:
    session.add(
        CrawlError(
            run_id=run_id,
            queue_id=item_id,
            http_status=http_status,
            error_type=type(error).__name__,
            message=str(error)[:1000],
        )
    )


def counts(session: Session, run_id: int) -> dict[str, int]:
    rows = session.execute(
        select(Item.status, func.count()).where(Item.run_id == run_id).group_by(Item.status)
    )
    return {"queued": 0, "leased": 0, "done": 0, "failed": 0} | {s: n for s, n in rows}


def seconds_until_next(session: Session, run_id: int) -> float | None:
    """How long until a waiting request is due, or None when nothing is waiting."""
    due_at = func.coalesce(Item.leased_until, Item.next_attempt_at)
    wait = session.scalar(
        select(func.extract("epoch", func.min(due_at) - func.now())).where(
            Item.run_id == run_id, Item.status.in_(["queued", "leased"])
        )
    )
    return None if wait is None else max(0.0, float(wait))
