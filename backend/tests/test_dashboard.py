"""Dashboard figures, checked against known test doubles."""

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_session
from app.main import app
from app.models import DuplicateCandidate, DuplicateReview, Product, SyncRun
from app.pipeline.duplicates import find_candidates
from app.pipeline.importer import import_crawl
from app.scraping.runner import LOCK_ID
from tests.fake_site import FakeSite
from tests.test_crawl import crawl as run_crawl
from tests.test_crawl import pets, start  # noqa: F401
from tests.test_import import crawl, item

API = "/api/v1/dashboard"


@pytest.fixture
def api(db: Engine) -> Iterator[TestClient]:
    def session() -> Iterator[Session]:
        with Session(db) as value:
            yield value

    app.dependency_overrides[get_session] = session
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_everything_works_on_an_empty_database(api: TestClient) -> None:
    body = api.get(f"{API}/overview").json()
    assert body["products"] == body["variants"] == body["changes"]["new_variants"] == 0
    assert body["last_crawl"] is body["coverage"] is None
    assert body["departments"] == []
    for path in ("runs", "sources"):
        assert api.get(f"{API}/{path}").json() == []
    for path in ("changes", "duplicates", "problems"):
        assert api.get(f"{API}/{path}").status_code == 200
    assert api.get(f"{API}/runs/1").status_code == 404


def test_overview_counts(db: Engine, api: TestClient) -> None:
    import_crawl(
        db,
        crawl(
            db,
            item(1, 1, department="Pets", brand="A"),
            item(2, 1, department="Pets", brand="A", quantity=False),
            item(3, department="Pets", brand="B"),
            item(4, department="Toys", section="", category="", brand="A"),
            item(5, price=0),
        ),
    )
    body = api.get(f"{API}/overview").json()
    assert (body["products"], body["variants"], body["in_stock_variants"]) == (3, 4, 3)
    assert body["departments"] == [
        {"name": "Pets", "products": 2},
        {"name": "Toys", "products": 1},
    ]
    assert body["top_brands"][0] == {"name": "A", "products": 2}
    assert body["open_failed_records"] == 1
    assert body["variants_with_selling_price"] == 0
    assert body["last_import"]["counters"]["variants_created"] == 4
    assert body["publishing"] == {"created": 0, "synced": 0, "failed": 0, "pending": 0}
    problems = api.get(f"{API}/problems").json()
    assert problems["failed_records"][0]["source_record_id"] == "5"


def test_changes_are_grouped_by_kind(db: Engine, api: TestClient) -> None:
    import_crawl(db, crawl(db, item(1), item(2)))
    import_crawl(db, crawl(db, item(1, price=2, quantity=False), item(2, color="Red"), item(3)))
    counts = api.get(f"{API}/overview").json()["changes"]
    assert counts == {
        "price": 1,
        "stock": 1,
        "content": 1,
        "discontinued": 0,
        "returned": 0,
        "new_variants": 1,
    }
    page = api.get(f"{API}/changes?kind=price").json()
    assert page["total"] == 1
    change = page["changes"][0]
    assert (change["old_value"], change["new_value"], change["sku"]) == ("1.5000", "2.0000", "T-1")
    assert api.get(f"{API}/changes").json()["total"] == 3
    assert api.get(f"{API}/changes?offset=2").json()["changes"][0]["id"] == 1
    assert api.get(f"{API}/changes?kind=x").status_code == 422


def test_a_finished_crawl_keeps_its_coverage(
    db: Engine,
    api: TestClient,
    start: Callable[..., int],  # noqa: F811
) -> None:
    first = start()
    run_crawl(db, FakeSite(pets(30)), first)
    run_crawl(db, FakeSite(pets(25)), start())
    coverage = api.get(f"{API}/runs/{first}").json()["coverage"]
    assert coverage["collected"] == coverage["slices"][0]["collected"] == 30
    assert coverage["complete"] is True
    assert coverage["requests"]["done"] > 0


def test_old_crawl_without_saved_counts_shows_no_coverage(
    db: Engine,
    api: TestClient,
    start: Callable[..., int],  # noqa: F811
) -> None:
    first = start()
    run_crawl(db, FakeSite(pets(5)), first)
    with Session(db) as session, session.begin():
        run = session.get(SyncRun, first)
        run.counters = {k: v for k, v in run.counters.items() if k != "collected"}
    assert api.get(f"{API}/runs/{first}").json()["coverage"]["collected"] == 5
    run_crawl(db, FakeSite(pets(5)), start())
    assert api.get(f"{API}/runs/{first}").json()["coverage"] is None


def test_dead_jobs_are_not_shown_as_running(db: Engine, api: TestClient) -> None:
    run_id = crawl(db, item(1), status="running")
    assert api.get(f"{API}/runs").json()[0]["status"] == "interrupted"
    with db.connect() as connection:
        connection.scalar(select(func.pg_advisory_lock(LOCK_ID)))
        try:
            body = api.get(f"{API}/overview").json()
            assert body["job_running"] is True
            assert body["last_crawl"]["id"] == run_id
            assert body["last_crawl"]["status"] == "running"
        finally:
            connection.scalar(select(func.pg_advisory_unlock(LOCK_ID)))


def test_reviewing_a_duplicate(db: Engine, api: TestClient) -> None:
    upc = "036000291452"
    import_crawl(db, crawl(db, item(1, upc=upc), item(2, upc=upc, color="Red")))
    with Session(db) as session, session.begin():
        find_candidates(session)
    page = api.get(f"{API}/duplicates?rule=gtin").json()
    assert (page["total"], page["counts"]) == (1, {"gtin": 1})
    pair = page["pairs"][0]
    assert (pair["a"]["sku"], pair["b"]["color"], pair["a"]["upc"]) == ("T-1", "Red", upc)
    assert api.get(f"{API}/duplicates?rule=title").json()["pairs"] == []

    url = f"{API}/duplicates/{pair['id']}/review"
    assert api.post(url, json={"decision": "merge", "reviewer": "x"}).status_code == 422
    assert api.post(url, json={"decision": "rejected", "reviewer": " "}).status_code == 422
    # A plain web form on another site cannot send JSON, so it cannot reach this endpoint.
    form = api.post(
        url,
        content='{"decision":"rejected","reviewer":"x"}',
        headers={"content-type": "text/plain"},
    )
    assert form.status_code == 422
    assert api.post(url, json={"decision": "rejected", "reviewer": "Sam"}).status_code == 204
    missing = f"{API}/duplicates/999/review"
    assert api.post(missing, json={"decision": "rejected", "reviewer": "x"}).status_code == 404

    assert api.get(f"{API}/duplicates").json()["total"] == 0
    assert api.get(f"{API}/duplicates?status=rejected").json()["total"] == 1
    with Session(db) as session:
        assert session.scalar(select(DuplicateReview.reviewer)) == "Sam"
        assert session.scalar(select(DuplicateCandidate.status)) == "rejected"
        assert session.scalar(select(func.count()).select_from(Product)) == 2


def test_sources(db: Engine, api: TestClient) -> None:
    import_crawl(db, crawl(db, item(1)))
    source = api.get(f"{API}/sources").json()[0]
    assert (source["records"], source["last_export_date"]) == (1, None)
    assert source["last_import"]["status"] == "succeeded"
    assert source["live_scraping"] is get_settings().topdawg_live_scraping


def test_run_list_is_newest_first(db: Engine, api: TestClient) -> None:
    import_crawl(db, crawl(db, item(1)))
    runs = api.get(f"{API}/runs").json()
    assert [r["kind"] for r in runs] == ["catalog_import", "listing_crawl"]
    assert runs[0]["detail"] == f"From crawl {runs[1]['id']}"
    assert runs[0]["seconds"] >= 0
    with Session(db) as session:
        assert session.scalar(select(func.count()).select_from(SyncRun)) == 2
