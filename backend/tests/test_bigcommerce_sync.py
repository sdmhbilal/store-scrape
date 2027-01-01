"""Writing to BigCommerce, against a fake store that keeps what it is sent."""

import json
import threading
import time
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.integrations.bigcommerce.client import WORKERS, StoreError, StoreWriter
from app.integrations.bigcommerce.sync import sync
from app.models import BigCommerceProductMapping, Product, SyncRun
from app.pipeline.importer import import_crawl
from app.scraping.runner import LOCK_ID
from tests.test_bigcommerce import set_prices
from tests.test_import import crawl, item


class LiveStore:
    def __init__(self) -> None:
        self.currency = "USD"
        self.products: dict[int, dict[str, Any]] = {}
        self.categories: dict[int, dict[str, Any]] = {}
        self.writes: list[tuple[str, str]] = []
        self.lose_answer = False
        self.reject: int | None = None
        self.brands: list[str] = []
        self.lock = threading.Lock()
        self.at_once = self.most_at_once = 0
        self.writer = StoreWriter(
            "abc", "secret", httpx.MockTransport(self.answer), lambda seconds: None
        )

    def variants(self) -> list[dict[str, Any]]:
        return [v for p in self.products.values() for v in p["variants"]]

    def answer(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.at_once += 1
            self.most_at_once = max(self.most_at_once, self.at_once)
        time.sleep(0.01)
        with self.lock:
            self.at_once -= 1
            return self.handle(request)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/abc/")[1]
        if request.method == "GET":
            return httpx.Response(200, json=self.read(path))
        self.writes.append((request.method, path))
        body = json.loads(request.content)
        if path == "v3/catalog/categories":
            id_ = len(self.categories) + 1
            self.categories[id_] = {"id": id_} | body
            return httpx.Response(200, json={"data": {"id": id_}})
        if path == "v3/catalog/brands":
            assert body["name"] not in self.brands
            self.brands.append(body["name"])
            return httpx.Response(200, json={"data": {"id": len(self.brands)}})
        if self.reject:
            return httpx.Response(self.reject, json={"title": "refused"})
        if path == "v3/catalog/variants":
            for change in body:
                next(v for v in self.variants() if v["id"] == change["id"]).update(change)
            return httpx.Response(200, json={"data": []})
        if request.method == "PUT":
            id_ = int(path.split("/")[-1])
            self.products[id_].update(body)
            return httpx.Response(200, json={"data": {"id": id_}})
        id_ = 100 + len(self.products)
        rows = body.get("variants") or [{"sku": body["sku"]}]
        rows = [v | {"id": id_ * 10 + n, "product_id": id_} for n, v in enumerate(rows)]
        self.products[id_] = body | {"id": id_, "variants": rows}
        if self.lose_answer:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json={"data": {"id": id_}})

    def read(self, path: str) -> dict[str, Any]:
        if path == "v2/store":
            info = {"name": "S", "domain": "s", "status": "prelaunch", "weight_units": "KGS"}
            return info | {"currency": self.currency}
        if path == "v3/catalog/products":
            data = list(self.products.values())
        elif path == "v3/catalog/categories":
            data = list(self.categories.values())
        elif path == "v3/catalog/variants":
            data = self.variants()
        elif path == "v3/catalog/brands":
            data = [{"name": name} for name in self.brands]
        elif path.endswith("/custom-fields"):
            data = self.products[int(path.split("/")[3])].get("custom_fields", [])
        else:
            data = self.products[int(path.split("/")[3])]["variants"]
        return {"data": data, "meta": {"pagination": {"total_pages": 1}}}


@pytest.fixture
def store() -> LiveStore:
    return LiveStore()


@pytest.fixture
def catalog(db: Engine) -> Engine:
    records = [
        item(1, 1, title="Collar", color="Red"),
        item(2, 1, title="Collar", color="Blue", quantity=False),
        item(3, title="Bowl"),
        item(4, title="Unwanted"),
    ]
    import_crawl(db, crawl(db, *records))
    set_prices(db)
    return db


def ids(db: Engine, *titles: str) -> set[int]:
    with Session(db) as session:
        return set(session.scalars(select(Product.id).where(Product.title.in_(titles))))


def mappings(db: Engine) -> list[BigCommerceProductMapping]:
    with Session(db, expire_on_commit=False) as session:
        table = BigCommerceProductMapping
        return list(session.scalars(select(table).order_by(table.id)))


def test_second_sync_creates_no_duplicates(catalog: Engine, store: LiveStore) -> None:
    wanted = ids(catalog, "Collar", "Bowl")
    first = sync(catalog, store.writer, wanted)
    assert (first["created"], first["failed"]) == (2, 0)
    assert {p["name"] for p in store.products.values()} == {"Collar", "Bowl"}
    assert all(p["is_visible"] is False for p in store.products.values())
    assert all(c["is_visible"] is False for c in store.categories.values())
    rows = mappings(catalog)
    assert len(rows) == 5  # Two products and three variants.
    assert all(r.status == "synced" and r.bc_product_id for r in rows)
    assert all(r.bc_variant_id for r in rows if r.variant_id)

    store.writes.clear()
    second = sync(catalog, store.writer, wanted)
    assert (second["created"], second["updated"], second["unchanged"]) == (0, 0, 2)
    assert store.writes == []


def test_categories_are_reused(catalog: Engine, store: LiveStore) -> None:
    sync(catalog, store.writer, ids(catalog, "Collar", "Bowl"))
    created = [(c["parent_id"], c["name"]) for c in store.categories.values()]
    assert len(created) == len(set(created))
    used = {c for p in store.products.values() for c in p["categories"]}
    assert used == {len(store.categories)}


def test_changes_are_sent_without_touching_visibility(catalog: Engine, store: LiveStore) -> None:
    sync(catalog, store.writer, ids(catalog, "Collar", "Bowl"))
    for product in store.products.values():
        product["is_visible"] = True
    set_prices(catalog, "7")
    result = sync(catalog, store.writer, set())
    assert (result["created"], result["updated"]) == (0, 2)
    assert all(p["price"] == 7 and p["is_visible"] for p in store.products.values())
    assert all(v["price"] == 7 for v in store.variants() if "price" in v)


def test_a_lost_answer_does_not_create_a_second_product(catalog: Engine, store: LiveStore) -> None:
    wanted = ids(catalog, "Bowl")
    store.lose_answer = True
    assert sync(catalog, store.writer, wanted)["failed"] == 1
    assert mappings(catalog)[0].status == "failed"
    store.lose_answer = False
    result = sync(catalog, store.writer, wanted)
    assert (result["created"], result["updated"]) == (0, 1)
    assert len(store.products) == 1
    assert (mappings(catalog)[0].status, mappings(catalog)[0].last_error) == ("synced", None)


def test_a_refused_product_is_recorded_and_retried(catalog: Engine, store: LiveStore) -> None:
    store.reject = 422
    wanted = ids(catalog, "Bowl", "Collar")
    assert sync(catalog, store.writer, wanted)["failed"] == 2
    assert "422" in mappings(catalog)[0].last_error
    store.reject = None
    assert sync(catalog, store.writer, wanted)["created"] == 2


def test_lost_access_stops_the_sync(catalog: Engine, store: LiveStore) -> None:
    store.reject = 403
    with pytest.raises(StoreError, match="token"):
        sync(catalog, store.writer, ids(catalog, "Bowl", "Collar"))
    assert sum(path == "v3/catalog/products" for _, path in store.writes) == 1
    with Session(catalog) as session:
        run = session.scalar(select(SyncRun).order_by(SyncRun.id.desc()).limit(1))
        assert (run.kind, run.status) == ("bigcommerce_sync", "halted")


def test_changed_variants_need_a_person(catalog: Engine, store: LiveStore) -> None:
    sync(catalog, store.writer, ids(catalog, "Collar"))
    store.products[100]["variants"].pop()
    set_prices(catalog, "7")
    assert sync(catalog, store.writer, set())["failed"] == 1
    assert "by hand" in mappings(catalog)[0].last_error


def test_nothing_is_sent_when_the_sync_must_not_run(catalog: Engine, store: LiveStore) -> None:
    store.currency = "PKR"
    with pytest.raises(StoreError, match="PKR"):
        sync(catalog, store.writer, ids(catalog, "Bowl"))
    store.currency = "USD"
    with pytest.raises(StoreError, match="999"):
        sync(catalog, store.writer, {999})
    with catalog.connect() as connection:
        connection.scalar(select(func.pg_advisory_lock(LOCK_ID)))
        try:
            with pytest.raises(StoreError, match="running"):
                sync(catalog, store.writer, ids(catalog, "Bowl"))
        finally:
            connection.scalar(select(func.pg_advisory_unlock(LOCK_ID)))
    assert store.writes == []


def test_held_products_are_not_sent(catalog: Engine, store: LiveStore) -> None:
    with catalog.begin() as connection:
        connection.execute(text("UPDATE product_variants SET selling_price = NULL"))
    assert sync(catalog, store.writer, ids(catalog, "Bowl"))["held"] == 1
    assert store.writes == []


def many(db: Engine, count: int) -> None:
    """Every fourth product is in Electronics and the others are in Pets."""
    records = [
        item(
            n,
            title=f"Thing {n}",
            department="Electronics" if n % 4 == 0 else "Pets",
            description="A thing",
            picture_url=f"https://x.test/{n}.webp",
        )
        for n in range(1, count + 1)
    ]
    import_crawl(db, crawl(db, *records))
    set_prices(db)


def test_many_products_are_sent_at_once(db: Engine, store: LiveStore) -> None:
    many(db, 30)
    result = sync(db, store.writer, set(), add=30)
    assert (result["created"], result["failed"]) == (30, 0)
    assert 1 < store.most_at_once <= WORKERS
    assert len(store.products) == len({p["name"] for p in store.products.values()}) == 30
    created = [(c["parent_id"], c["name"]) for c in store.categories.values()]
    assert len(created) == len(set(created))
    assert {m.status for m in mappings(db)} == {"synced"}
    assert sync(db, store.writer, set())["unchanged"] == 30


def test_added_products_are_spread_over_departments(db: Engine, store: LiveStore) -> None:
    many(db, 30)
    assert sync(db, store.writer, set(), add=6)["created"] == 6
    roots = {id_: c["name"] for id_, c in store.categories.items() if c["parent_id"] == 0}

    def root(id_: int) -> str:
        return roots.get(id_) or root(store.categories[id_]["parent_id"])

    found = [root(p["categories"][0]) for p in store.products.values()]
    assert sorted(found) == ["Electronics"] * 3 + ["Pets"] * 3
    assert sync(db, store.writer, set(), add=4, category="Pets")["created"] == 4
    found = [root(p["categories"][0]) for p in store.products.values()]
    assert found.count("Pets") == 7


def test_pack_size_is_sent_and_kept_up_to_date(db: Engine, store: LiveStore) -> None:
    records = [
        item(1, title="Cable", pack_of=" 24 Pieces"),
        item(2, title="Lamp", pack_of="1 Piece"),
        item(3, 3, title="Lead S", pack_of="6"),
        item(4, 3, title="Lead M", pack_of="3"),
        item(5, 3, title="Lead L", pack_of="3"),
    ]
    import_crawl(db, crawl(db, *records))
    set_prices(db)
    sync(db, store.writer, ids(db, "Cable", "Lamp", "Lead S"))
    sent = {p["name"]: p for p in store.products.values()}
    assert sent["Cable"]["custom_fields"] == [{"name": "Pack size", "value": "24 Pieces"}]
    assert "custom_fields" not in sent["Lamp"] and "custom_fields" not in sent["Lead S"]
    labels = sorted(v["option_values"][0]["label"] for v in sent["Lead S"]["variants"])
    assert labels == ["Lead L (pack size: 3)", "Lead M (pack size: 3)", "Lead S (pack size: 6)"]

    sent["Cable"]["custom_fields"][0]["id"] = 7
    for pack, shown in (("12", "12"), ("1", "1")):
        with db.begin() as connection:
            connection.execute(
                text(
                    """UPDATE source_product_records SET raw = raw || jsonb_build_object(
                       'pack_of', cast(:pack AS text)) WHERE source_record_id = '1'"""
                ),
                {"pack": pack},
            )
        assert sync(db, store.writer, set())["updated"] == 1
        field = {"name": "Pack size", "value": shown, "id": 7}
        assert sent["Cable"]["custom_fields"] == [field]


def test_spaces_in_image_addresses_are_encoded(db: Engine, store: LiveStore) -> None:
    import_crawl(db, crawl(db, item(1, title="Ball", picture_url="https://x.test/a b%20c.webp")))
    set_prices(db)
    sync(db, store.writer, ids(db, "Ball"))
    assert store.products[100]["images"][0]["image_url"] == "https://x.test/a%20b%20c.webp"


def test_repeated_failures_stop_the_sync(db: Engine, store: LiveStore) -> None:
    many(db, 30)
    store.reject = 422
    with pytest.raises(StoreError, match="in a row"):
        sync(db, store.writer, set(), add=30)
    assert sum(path == "v3/catalog/products" for _, path in store.writes) == 5


def test_products_under_review_are_held(db: Engine, store: LiveStore) -> None:
    import_crawl(db, crawl(db, item(1, title="Brace", section="Catalog Review")))
    set_prices(db)
    assert sync(db, store.writer, ids(db, "Brace"))["held"] == 1
    assert store.writes == []


def test_products_gone_from_the_source_become_unavailable(
    catalog: Engine, store: LiveStore
) -> None:
    sync(catalog, store.writer, ids(catalog, "Collar", "Bowl"))
    with catalog.begin() as connection:
        connection.execute(
            text("""UPDATE product_variants SET status = 'discontinued'
                    WHERE title = 'Bowl' OR color = 'Red'""")
        )
        connection.execute(text("UPDATE products SET status = 'discontinued' WHERE title = 'Bowl'"))
    result = sync(catalog, store.writer, set())
    assert (result["updated"], result["failed"]) == (2, 0)
    sent = {p["name"]: p for p in store.products.values()}
    assert sent["Bowl"]["availability"] == "disabled"
    assert all(v["purchasing_disabled"] for v in sent["Collar"]["variants"])


def test_a_new_variant_does_not_block_updates(catalog: Engine, store: LiveStore) -> None:
    sync(catalog, store.writer, ids(catalog, "Collar", "Bowl"))
    import_crawl(
        catalog,
        crawl(
            catalog,
            item(1, 1, title="Collar", color="Red"),
            item(2, 1, title="Collar", color="Blue", quantity=True),
            item(3, title="Bowl"),
            item(9, 3, title="Bowl"),
        ),
    )
    set_prices(catalog, "7")
    result = sync(catalog, store.writer, set())
    assert (result["updated"], result["failed"], result["held"]) == (2, 0, 0)
    assert all(p["price"] == 7 for p in store.products.values())
    assert not any(v.get("purchasing_disabled") for v in store.variants())
