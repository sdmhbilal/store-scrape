"""The daily update. Steps are stand-ins, so nothing outside the test database is contacted."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import CrawlError, Source, SyncRun
from app.scraping.errors import CrawlHalted, LiveScrapingDisabled, SiteUnavailable
from app.tasks import daily
from tests.test_bigcommerce import set_prices
from tests.test_import import crawl, item

KARACHI = ZoneInfo("Asia/Karachi")


@pytest.fixture
def source(db: Engine) -> Engine:
    with Session(db) as session, session.begin():
        session.add(Source(code="topdawg", name="T", kind="test"))
    return db


@pytest.fixture
def settings(tmp_path):
    permission = tmp_path / "permission.txt"
    permission.write_text("yes")
    return get_settings().model_copy(
        update={
            "daily_update_timezone": KARACHI,
            "topdawg_live_scraping": True,
            "topdawg_permission_file": permission,
        }
    )


def newest(db: Engine) -> SyncRun:
    with Session(db, expire_on_commit=False) as session:
        return session.scalar(
            select(SyncRun).where(SyncRun.kind == daily.KIND).order_by(SyncRun.id.desc()).limit(1)
        )


def test_steps_run_in_order_and_are_recorded(source: Engine) -> None:
    done: list[str] = []
    work = [(n, lambda n=n: done.append(n) or {n: 1}) for n in ("crawl", "store")]
    assert daily.run_update(source, work)["store"] == 1
    assert done == ["crawl", "store"]
    run = newest(source)
    assert (run.status, run.is_complete, run.counters) == (
        "succeeded",
        True,
        {"crawl": 1, "store": 1},
    )


def test_a_failed_step_stops_the_rest(source: Engine) -> None:
    def fail() -> dict[str, int]:
        raise CrawlHalted("Access refused with HTTP 403", 403)

    def never() -> dict[str, int]:
        raise AssertionError("must not run")

    with pytest.raises(daily.DailyUpdateFailed, match="403"):
        daily.run_update(source, [("crawl", fail), ("store", never)])
    assert newest(source).status == "failed"
    with Session(source) as session:
        assert "crawl: Access refused" in session.scalar(select(CrawlError.message))


def test_due_once_a_day_and_catches_up(source: Engine, settings) -> None:
    due = datetime(2027, 1, 5, 3, 0, tzinfo=KARACHI)

    def record(started: datetime, status: str, **scope: object) -> None:
        with Session(source) as session, session.begin():
            session.add(
                SyncRun(
                    source_id=1, kind=daily.KIND, status=status, started_at=started, scope=scope
                )
            )

    record(due - timedelta(days=1), "succeeded")
    assert not daily.is_due(source, settings, due - timedelta(minutes=1))
    assert daily.is_due(source, settings, due)
    assert daily.is_due(source, settings, due + timedelta(hours=6))  # The computer was asleep.
    record(due, "failed", interrupted=True)
    assert daily.is_due(source, settings, due + timedelta(hours=1))
    record(due + timedelta(hours=1), "failed")
    assert not daily.is_due(source, settings, due + timedelta(hours=2))
    assert daily.is_due(source, settings, due + timedelta(days=1))


def test_only_one_update_at_a_time(source: Engine) -> None:
    with source.connect() as connection:
        connection.scalar(select(func.pg_advisory_lock(daily.LOCK_ID)))
        try:
            with pytest.raises(daily.DailyUpdateFailed, match="already running"):
                daily.run_update(source, [])
        finally:
            connection.scalar(select(func.pg_advisory_unlock(daily.LOCK_ID)))


@pytest.mark.parametrize(
    ("error", "tries"), [(SiteUnavailable("down"), 3), (CrawlHalted("refused", 403), 1)]
)
def test_crawl_is_retried_only_when_the_site_is_down(
    source: Engine, settings, monkeypatch: pytest.MonkeyPatch, error: Exception, tries: int
) -> None:
    runs: list[int] = []

    def execute(self: object, run_id: int) -> None:
        runs.append(run_id)
        raise error

    monkeypatch.setattr(daily.Runner, "execute", execute)
    with pytest.raises(Exception, match="down|refused"):
        daily.crawl(source, settings, sleep=lambda _: None)
    assert len(runs) == tries and len(set(runs)) == 1
    # Started again within hours, it continues the same crawl.
    with pytest.raises(Exception, match="down|refused"):
        daily.crawl(source, settings, sleep=lambda _: None)
    assert len(set(runs)) == 1


def test_crawl_needs_the_live_switch(source: Engine, settings) -> None:
    off = settings.model_copy(update={"topdawg_live_scraping": False})
    with pytest.raises(LiveScrapingDisabled):
        daily.crawl(source, off)


def test_a_sudden_loss_of_stock_stops_the_update(db: Engine) -> None:
    daily.import_crawl(db, crawl(db, *[item(n) for n in range(1, 11)]))
    set_prices(db)
    daily._check_stock(db, before=1.0)
    with db.begin() as connection:
        connection.execute(text("UPDATE product_variants SET is_available = (id > 3)"))
    with pytest.raises(daily.DailyUpdateFailed, match="70%"):
        daily._check_stock(db, before=1.0)
