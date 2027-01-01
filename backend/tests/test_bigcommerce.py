"""The BigCommerce dry run, against a fake store. Nothing here reaches the network."""

from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session

from app.integrations.bigcommerce.cli import record
from app.integrations.bigcommerce.client import WORKERS, StoreError, StoreReader
from app.integrations.bigcommerce.payload import (
    CatalogProduct,
    Variant,
    build_payload,
    find_options,
    payload_hash,
)
from app.integrations.bigcommerce.planner import Plan, load_products, make_plan
from app.models import BigCommerceProductMapping, ProductVariant, SyncRun
from app.pipeline.duplicates import find_candidates
from app.pipeline.importer import import_crawl
from tests.test_import import crawl, item


class FakeStore:
    def __init__(self, products: list[dict[str, Any]] | None = None, currency: str = "USD") -> None:
        self.products = products or []
        self.currency = currency
        self.requests: list[httpx.Request] = []
        self.failures: list[httpx.Response] = []
        self.waits: list[float] = []
        self.reader = StoreReader(
            "abc", "secret", httpx.MockTransport(self.answer), self.waits.append
        )

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failures:
            return self.failures.pop(0)
        if request.url.path.endswith("/v2/store"):
            info = {"name": "S", "domain": "s", "status": "prelaunch", "weight_units": "KGS"}
            return httpx.Response(200, json=info | {"currency": self.currency})
        if request.url.path.endswith("/variants"):
            data = [{"sku": p["sku"], "product_id": p["id"]} for p in self.products]
        else:
            data = [{"id": p["id"], "name": p["name"]} for p in self.products]
        page = int(request.url.params["page"])
        meta = {"pagination": {"total_pages": max(1, len(data))}}
        return httpx.Response(200, json={"data": data[page - 1 : page], "meta": meta})


def variant(number: int, **values: Any) -> Variant:
    defaults = {
        "id": number,
        "sku": f"T-{number}",
        "title": "Ring",
        "color": None,
        "pack_of": "1",
        "upc": None,
        "image_url": f"https://images.example/{number}.webp",
        "wholesale_price": Decimal("10"),
        "msrp": Decimal("30"),
        "selling_price": Decimal("16.00"),
        "map_status": "unknown",
        "is_available": True,
    }
    return Variant(**(defaults | values))


def product(*variants: Variant, **values: Any) -> CatalogProduct:
    defaults = {"id": 1, "title": "Ring", "description": "A", "brand": "B", "category": "Pets"}
    return CatalogProduct(**(defaults | values), variants=list(variants))


def set_prices(db: Engine, price: str | None = "5") -> None:
    with db.begin() as connection:
        connection.execute(update(ProductVariant).values(selling_price=price))


def plan(db: Engine, store: FakeStore, **options: Any) -> Plan:
    with Session(db) as session:
        return make_plan(session, store.reader, **options)


# Payloads


def test_options_must_tell_every_variant_apart() -> None:
    red, blue = variant(1, color="Red"), variant(2, color="Blue")
    assert find_options([red]) == [{}]
    assert find_options([red, blue]) == [{"Color": "Red"}, {"Color": "Blue"}]
    packs = [variant(1, pack_of="1"), variant(2, pack_of="3")]
    assert find_options(packs) == [{"Pack size": "1"}, {"Pack size": "3"}]
    both = [red, variant(2, color="Red", pack_of="2"), variant(3, color="Blue", pack_of="2")]
    assert find_options(both)[1] == {"Color": "Red", "Pack size": "2"}
    titles = [variant(1, title="Ring S"), variant(2, title="Ring M")]
    assert find_options(titles) == [{"Style": "Ring S"}, {"Style": "Ring M"}]
    assert find_options([variant(1), variant(2)]) is None
    assert find_options([red, variant(2, color="red")]) is None
    assert find_options([red, variant(2)]) is None


def test_single_product_payload() -> None:
    body = build_payload(product(variant(1, upc="036000291452"), description="5 < 6\nB"), [{}])
    assert body["description"] == "5 &lt; 6<br>\nB"
    assert (body["price"], body["retail_price"], body["cost_price"]) == (16.0, 30.0, 10.0)
    assert (body["sku"], body["upc"]) == ("T-1", "036000291452")
    assert body["is_visible"] is False
    assert body["images"] == [{"image_url": "https://images.example/1.webp", "is_thumbnail": True}]
    assert "variants" not in body


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        ("00036000291452", "036000291452"),
        ("04006381333931", "4006381333931"),
        ("10036000291459", "10036000291459"),
        (None, ""),
    ],
)
def test_barcodes_are_sent_without_padding(stored: str | None, sent: str) -> None:
    assert build_payload(product(variant(1, upc=stored)), [{}])["upc"] == sent


def test_variant_payload() -> None:
    variants = [
        variant(1, color="Red", selling_price=Decimal("20")),
        variant(2, color="Blue", is_available=False, msrp=Decimal("16")),
    ]
    body = build_payload(product(*variants), find_options(variants))
    assert "sku" not in body
    assert body["price"] == 16.0
    assert body["availability"] == "available"
    red, blue = body["variants"]
    assert (red["price"], red["purchasing_disabled"]) == (20.0, False)
    assert (blue["purchasing_disabled"], blue["retail_price"]) == (True, 0)
    assert blue["option_values"] == [{"option_display_name": "Color", "label": "Blue"}]


def test_a_missing_price_is_never_zero() -> None:
    assert build_payload(product(variant(1, selling_price=None)), [{}])["price"] is None


# The plan


def test_plan_holds_back_what_cannot_be_sold(db: Engine) -> None:
    records = [
        item(1, title="Good"),
        item(2, title="Same name"),
        item(3, title="same NAME"),
        item(4, title="Gone", quantity=False),
        item(5, title="Shipping Protection by Route"),
        item(6, title="Treats - A TopDawg Dev Test Product"),
        item(7, 7, title="Unclear"),
        item(8, 7, title="Unclear"),
        item(9, title="In store"),
        item(10, title="Other"),
    ]
    import_crawl(db, crawl(db, *records))
    set_prices(db)
    store = FakeStore(
        [{"id": 1, "name": "IN STORE", "sku": "x"}, {"id": 2, "name": "y", "sku": "t-10"}]
    )
    result = plan(db, store)
    assert result.products_checked == 9
    assert result.actions == {"create": 2, "hold": 7}
    assert result.held_because == {
        "not_real_goods": 2,
        "name_already_used": 2,
        "out_of_stock": 1,
        "variants_look_the_same": 1,
        "sku_already_used": 1,
    }
    assert [e.payload["name"] for e in result.examples] == ["Good", "Same name"]
    assert result.store_problems == []


def test_products_without_prices_are_held(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1), item(2, title="Two", quantity=False)))
    result = plan(db, FakeStore(currency="PKR"))
    assert result.actions == {"hold": 2}
    assert result.ready_except_price == 1
    assert result.examples[0].payload["price"] is None
    assert "PKR" in result.store_problems[0]


def test_a_second_sync_creates_nothing_again(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1, title="One")))
    set_prices(db)
    with Session(db) as session, session.begin():
        [found] = load_products(session, None)
        body = build_payload(found, [{}])
        session.add(
            BigCommerceProductMapping(
                store_hash="abc",
                product_id=found.id,
                bc_product_id=50,
                synced_hash=payload_hash(body, found.category),
                status="synced",
            )
        )
    store = FakeStore([{"id": 50, "name": "One", "sku": "T-1"}])
    assert plan(db, store).actions == {"unchanged": 1}
    set_prices(db, "6")
    assert plan(db, store).actions == {"update": 1}
    with db.begin() as connection:
        connection.execute(text("UPDATE product_variants SET is_available = false"))
    result = plan(db, store)
    assert result.actions == {"update": 1}
    assert result.examples[0].payload["availability"] == "disabled"


def test_confirmed_duplicates_are_sold_once(db: Engine) -> None:
    upc = "036000291452"
    import_crawl(db, crawl(db, item(1, title="A", upc=upc), item(2, title="B", upc=upc)))
    set_prices(db)
    with Session(db) as session, session.begin():
        find_candidates(session)
    result = plan(db, FakeStore())
    assert result.actions == {"create": 2}
    assert result.notes["possible_duplicate_not_reviewed"] == 2
    with db.begin() as connection:
        connection.execute(text("UPDATE duplicate_candidates SET status = 'confirmed'"))
    result = plan(db, FakeStore())
    assert result.actions == {"create": 1, "hold": 1}
    assert result.held_because == {"confirmed_duplicate": 1}


def test_category_filter_includes_subcategories_only(db: Engine) -> None:
    records = [item(1, title="A", department="Pets"), item(2, title="B", department="Pets Plus")]
    import_crawl(db, crawl(db, *records))
    assert plan(db, FakeStore(), category="Pets").products_checked == 1


def test_dry_run_only_reads_and_is_recorded(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1)))
    store = FakeStore()
    result = plan(db, store)
    assert {request.method for request in store.requests} == {"GET"}
    with Session(db) as session, session.begin():
        run_id = record(session, result)
    with Session(db) as session:
        run = session.get(SyncRun, run_id)
        assert (run.kind, run.counters["checked"]) == ("bigcommerce_dry_run", 1)
        assert session.scalar(select(BigCommerceProductMapping)) is None


# The client


def test_client_reads_every_page() -> None:
    products = [{"id": n, "name": f"N{n}", "sku": f"S{n}"} for n in (1, 2, 3)]
    assert FakeStore(products).reader.skus() == {"s1": 1, "s2": 2, "s3": 3}


def test_client_waits_when_told_to() -> None:
    store = FakeStore()
    store.failures = [
        httpx.Response(429, headers={"x-rate-limit-time-reset-ms": "1500"}),
        httpx.Response(503),
    ]
    assert store.reader.info().currency == "USD"
    assert store.waits[:2] == [pytest.approx(1.5, abs=0.1), 2.0]


def test_client_pauses_before_the_quota_runs_out() -> None:
    store = FakeStore()
    headers = {"x-rate-limit-time-reset-ms": "9000", "x-rate-limit-requests-left": str(WORKERS)}
    store.failures = [httpx.Response(200, json={"data": [], "meta": {}}, headers=headers)]
    store.reader._get("v3/catalog/summary")
    assert store.waits == []
    store.reader.info()
    assert store.waits == [pytest.approx(9, abs=0.1)]


@pytest.mark.parametrize(("status", "calls"), [(401, 1), (404, 1), (302, 1), (500, 5)])
def test_client_errors_never_show_the_token(status: int, calls: int) -> None:
    store = FakeStore()
    store.failures = [httpx.Response(status, text="secret")] * 5
    with pytest.raises(StoreError) as error:
        store.reader.info()
    assert len(store.requests) == calls
    assert "secret" not in str(error.value)


def test_client_needs_credentials() -> None:
    with pytest.raises(StoreError, match="BIGCOMMERCE_STORE_HASH"):
        StoreReader("", "x")
