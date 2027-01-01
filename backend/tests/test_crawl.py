"""Whole crawls against the fake site, using the test database."""

from collections.abc import Callable

import httpx
import pytest
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from app.models import CrawlError, CrawlQueueItem, FailedRecord, SourceProductRecord, SyncRun
from app.scraping.coverage import CoverageReport
from app.scraping.errors import CrawlHalted, ParserError, ScrapingError
from app.scraping.http import PoliteClient, RateLimiter
from app.scraping.runner import Policy, Runner, create_run
from app.scraping.scope import Scope
from app.scraping.search import CatalogSearch
from tests.fake_site import FakeSite, document

PETS = {"name": "pets", "field": "department", "value": "Pets"}
KITCHEN = {"name": "kitchen", "field": "section", "value": "Kitchen", "partial": True}
SMALL = Policy(max_partition=20, per_page=5, groups_per_page=2)


@pytest.fixture
def start(db: Engine) -> Callable[..., int]:
    def start(*slices: dict, target: int = 1000) -> int:
        with Session(db) as session, session.begin():
            scope = Scope.model_validate({"target_records": target, "slices": slices or [PETS]})
            return create_run(session, scope).id

    return start


def crawl(db: Engine, site: FakeSite, run_id: int, policy: Policy = SMALL) -> CoverageReport:
    def skip_wait(_: float) -> None:
        with db.begin() as connection:
            connection.execute(update(CrawlQueueItem).values(next_attempt_at=func.now()))

    client = PoliteClient(site.client(), RateLimiter(0), {"topdawg.com"})
    return Runner(db, lambda: CatalogSearch.connect(client), policy, skip_wait).execute(run_id)


def rows(db: Engine, model: type, *where: object) -> list:
    with Session(db, expire_on_commit=False) as session:
        return list(session.scalars(select(model).where(*where)))


def pets(count: int) -> list[dict]:
    """Records spread over sections, categories and brands, some with none."""
    return [
        document(
            n,
            section=["Treats", "Beds", ""][n % 3],
            category=f"C{n % 4}",
            brand=["A", "B`x"][n % 2],
        )
        for n in range(count)
    ]


def test_every_record_is_collected_once(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite([*pets(143), document(900, department="Clothing")])
    report = crawl(db, site, start())
    assert report.status == "succeeded" and report.complete
    assert report.collected == 143
    assert report.slices[0].reported == 143
    assert report.counters["new"] == 143 and report.counters["duplicates"] == 0
    stored = rows(db, SourceProductRecord)
    assert {r.source_record_id for r in stored} == {str(n) for n in range(143)}
    assert next(r for r in stored if r.source_record_id == "7").raw == site.documents[7]
    assert len(site.searches) == len(rows(db, CrawlQueueItem))
    assert rows(db, SyncRun)[0].is_complete


def test_killed_crawl_resumes_without_repeating_work(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(143))
    run_id = start()

    def kill(number: int) -> None:
        if number == 40:
            raise KeyboardInterrupt

    site.before_search = kill
    with pytest.raises(KeyboardInterrupt):
        crawl(db, site, run_id)
    before = len(rows(db, SourceProductRecord))
    assert 0 < before < 143
    assert len(rows(db, CrawlQueueItem, CrawlQueueItem.status == "leased")) == 1
    assert not rows(db, SyncRun)[0].is_complete

    site.before_search = lambda number: None
    report = crawl(db, site, run_id)
    assert report.complete and report.collected == 143
    assert report.counters["duplicates"] == 0
    # Only the request that was in progress was sent twice.
    assert len(site.searches) == len(rows(db, CrawlQueueItem)) + 1


def test_refused_access_halts_at_once_and_can_resume(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(60))
    site.before_search = lambda number: httpx.Response(403) if number >= 4 else None
    run_id = start()
    with pytest.raises(CrawlHalted):
        crawl(db, site, run_id)
    assert len(site.searches) == 4
    run = rows(db, SyncRun)[0]
    assert run.status == "halted" and not run.is_complete
    assert rows(db, CrawlError)[0].http_status == 403
    assert not rows(db, CrawlQueueItem, CrawlQueueItem.status == "leased")

    site.before_search = lambda number: None
    assert crawl(db, site, run_id).complete


def test_temporary_error_is_retried(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(30))
    site.before_search = lambda n: (
        httpx.Response(429, headers={"retry-after": "3"}) if n in (2, 3) else None
    )
    report = crawl(db, site, start())
    assert report.complete and report.collected == 30
    assert [e.http_status for e in rows(db, CrawlError)] == [429, 429]


def test_repeated_errors_halt(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(60))
    site.before_search = lambda number: httpx.Response(503) if number > 1 else None
    with pytest.raises(CrawlHalted, match="5 failures in a row"):
        crawl(db, site, start())
    assert len(site.searches) == 6


def test_very_long_wait_halts(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(5))
    site.before_search = lambda number: httpx.Response(429, headers={"retry-after": "86400"})
    with pytest.raises(CrawlHalted, match="86400s"):
        crawl(db, site, start())
    assert len(site.searches) == 1


def test_failed_request_is_kept_and_blocks_completion(
    db: Engine, start: Callable[..., int]
) -> None:
    site = FakeSite(pets(15))
    site.before_search = lambda number: httpx.Response(404) if number == 3 else None
    run_id = start()
    report = crawl(db, site, run_id)
    assert report.status == "failed" and not report.complete
    assert report.requests["failed"] == 1 and report.collected == 10

    site.before_search = lambda number: None
    report = crawl(db, site, run_id)
    assert report.status == "succeeded" and report.complete


def test_changed_format_stores_nothing(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(10))
    changed = {"results": [{"found": 10, "hits": [{"document": {"name": "x"}}]}]}
    site.before_search = lambda n: httpx.Response(200, json=changed) if n == 2 else None
    with pytest.raises(ParserError):
        crawl(db, site, start())
    assert rows(db, SourceProductRecord) == []


def test_missing_records_prevent_completion(db: Engine, start: Callable[..., int]) -> None:
    documents = pets(10)
    documents[4]["title"] = ""
    report = crawl(db, FakeSite(documents), start())
    assert report.status == "succeeded"
    assert not report.complete
    assert (report.slices[0].reported, report.collected) == (10, 9)
    assert rows(db, FailedRecord)[0].reasons == ["empty value: title"]


def test_empty_slice_is_not_complete(db: Engine, start: Callable[..., int]) -> None:
    """A misspelled department must not look like a finished one."""
    assert not crawl(db, FakeSite([]), start()).complete


def test_partial_slice_stops_at_target_without_splitting_groups(
    db: Engine, start: Callable[..., int]
) -> None:
    kitchen = [
        document(1000 + n, group=5000 + n // 3, department="Home", section="Kitchen")
        for n in range(60)
    ]
    site = FakeSite([*pets(10), *kitchen])
    policy = Policy(max_partition=100, per_page=5, groups_per_page=2)
    report = crawl(db, site, start(KITCHEN, PETS, target=20), policy)
    assert report.collected == 22  # 10 pets, then two pages of two groups of three.
    assert report.complete  # The full slice is complete.
    assert not next(s for s in report.slices if s.partial).complete
    assert report.counters["skipped_requests"] > 0


def test_oversized_group_is_collected_whole(db: Engine, start: Callable[..., int]) -> None:
    kitchen = [document(n, group=1, department="Home", section="Kitchen") for n in range(120)]
    policy = Policy(max_partition=500, per_page=50, groups_per_page=2)
    report = crawl(db, FakeSite(kitchen), start(KITCHEN, target=5), policy)
    assert report.collected == 120


def test_second_run_updates_only_changed_records(db: Engine, start: Callable[..., int]) -> None:
    documents = pets(12)
    crawl(db, FakeSite(documents), start())
    first = {r.source_record_id: r for r in rows(db, SourceProductRecord)}
    documents[3] = documents[3] | {"price": 9.0}
    second_id = start()
    report = crawl(db, FakeSite(documents), second_id)
    assert (report.counters["new"], report.counters["changed"]) == (0, 1)
    second = {r.source_record_id: r for r in rows(db, SourceProductRecord)}
    assert second["3"].raw["price"] == 9.0
    assert second["3"].first_seen_at == first["3"].first_seen_at
    assert second["5"].content_hash == first["5"].content_hash
    assert all(r.last_run_id == second_id for r in second.values())


def test_only_one_crawl_runs_at_a_time(db: Engine, start: Callable[..., int]) -> None:
    site = FakeSite(pets(5))
    run_id = start()

    def try_second(number: int) -> None:
        if number == 1:
            with pytest.raises(ScrapingError, match="already running"):
                crawl(db, FakeSite([]), run_id)

    site.before_search = try_second
    assert crawl(db, site, run_id).complete


def test_finished_run_cannot_be_resumed(db: Engine, start: Callable[..., int]) -> None:
    run_id = start()
    crawl(db, FakeSite(pets(5)), run_id)
    with pytest.raises(ScrapingError, match="already finished"):
        crawl(db, FakeSite(pets(5)), run_id)


def test_known_groups_of_a_partial_slice_are_rechecked(
    db: Engine, start: Callable[..., int]
) -> None:
    kitchen = [document(1000 + n, department="Home", section="Kitchen") for n in range(8)]
    policy = Policy(max_partition=100, per_page=5, groups_per_page=2)
    crawl(db, FakeSite(kitchen), start(KITCHEN, target=8), policy)
    # The next crawl reaches its target early. One known record is gone and one has changed.
    kitchen[7] = kitchen[7] | {"price": 9.0}
    second_id = start(KITCHEN, target=2)
    report = crawl(db, FakeSite([d for d in kitchen if d["id"] != "1006"]), second_id, policy)
    assert report.status == "succeeded" and report.counters["rechecked_groups"] == 6
    found = {r.source_record_id: r for r in rows(db, SourceProductRecord)}
    assert found["1007"].raw["price"] == 9.0
    missed = [id_ for id_, record in found.items() if record.last_run_id != second_id]
    assert missed == ["1006"]
