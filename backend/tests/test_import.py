"""Imports into the test database. All records are test doubles."""

from decimal import Decimal

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.models import (
    Brand,
    Category,
    FailedRecord,
    Product,
    ProductIdentifier,
    ProductVariant,
    Source,
    SourceCategory,
    SourceProductRecord,
    SyncRun,
)
from app.pipeline import importer
from app.pipeline.identifiers import normalize_gtin
from app.pipeline.importer import ImportFailed, import_crawl
from app.scraping.parsers.listing import ListingPage
from app.scraping.records import RawRecord
from app.scraping.store import store_page
from tests.fake_site import document


def crawl(
    db: Engine,
    *documents: dict,
    status: str = "succeeded",
    complete: bool = True,
    scope: dict | None = None,
    reported: dict | None = None,
) -> int:
    with Session(db) as session, session.begin():
        source = session.scalar(select(Source)) or Source(code="t", name="T", kind="test")
        session.add(source)
        session.flush()
        run = SyncRun(
            source_id=source.id,
            kind="listing_crawl",
            status=status,
            is_complete=complete and status == "succeeded",
            scope=scope or {},
            counters={"reported": reported or {}},
        )
        session.add(run)
        session.flush()
        records = [
            RawRecord(
                source_record_id=d["id"],
                source_group_id=d["group_id"],
                source_url=None,
                parser_version="t",
                raw=d,
            )
            for d in documents
        ]
        store_page(session, source.id, run.id, ListingPage(found=len(records), records=records))
        return run.id


def rows(db: Engine, model: type) -> list:
    with Session(db, expire_on_commit=False) as session:
        return list(session.scalars(select(model).order_by(model.id)))


def item(number: int, group: int | None = None, **values: object) -> dict:
    return document(number, group, **({"msrp": 3, "quantity": True, "upc": ""} | values))


def test_records_become_products_and_variants(db: Engine) -> None:
    result = import_crawl(
        db,
        crawl(
            db,
            item(10, 1, title=" Ten ", color="Red", price=2.5, **{"price_Start-Up": 2.5}),
            item(9, 1, title="Nine", upc="036000291452", picture_url="https://x.test/a.webp"),
            item(20, 2, brand="  a ", gender="Unisex", quantity=False),
        ),
    )
    assert result | {"run_id": 0} == {
        "run_id": 0,
        "read": 3,
        "rejected": 0,
        "products_created": 2,
        "products_updated": 0,
        "variants_created": 3,
        "variants_updated": 0,
        "changes_recorded": 0,
        "variants_discontinued": 0,
        "slices_held_back": 0,
        "prices_calculated": 0,
    }
    products = {p.source_group_id: p for p in rows(db, Product)}
    assert products["1"].title == "Nine"  # From the lowest source ID.
    variants = {v.source_product_id: v for v in rows(db, ProductVariant)}
    assert variants["10"].product_id == variants["9"].product_id == products["1"].id
    ten = variants["10"]
    assert (ten.title, ten.color, ten.wholesale_price) == ("Ten", "Red", Decimal("2.5"))
    assert ten.plan_prices == {"Start-Up": 2.5}
    assert variants["9"].image_urls == ["https://x.test/a.webp"]
    assert variants["20"].is_available is False
    assert variants["20"].attributes == {"gender": "Unisex"}
    assert len(rows(db, Brand)) == 1  # "A" and "  a " are the same brand.
    assert all(r.variant_id for r in rows(db, SourceProductRecord))


def test_missing_values_stay_null(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1, msrp="", description="", color="", brand="")))
    variant = rows(db, ProductVariant)[0]
    for name in ("msrp", "color", "inventory_quantity", "map_price", "size", "weight"):
        assert getattr(variant, name) is None
    for name in ("plan_prices", "attributes", "shipping", "image_urls", "selling_price"):
        assert getattr(variant, name) is None
    assert variant.map_status == "unknown"
    product = rows(db, Product)[0]
    assert product.description is None and product.brand_id is None
    assert rows(db, ProductIdentifier) == []


def test_category_tree(db: Engine) -> None:
    import_crawl(
        db,
        crawl(
            db,
            item(1, department="Pets", section="Beds ", category="Dogs"),
            item(2, department="Pets", section="Beds", category=""),
            item(3, department="Toys", section="Beds", category="Dogs"),
        ),
    )
    categories = {c.path: c for c in rows(db, Category)}
    assert set(categories) == {
        "Pets",
        "Pets > Beds",
        "Pets > Beds > Dogs",
        "Toys",
        "Toys > Beds",
        "Toys > Beds > Dogs",
    }
    assert categories["Pets"].parent_id is None
    assert categories["Pets > Beds > Dogs"].parent_id == categories["Pets > Beds"].id
    products = {p.source_group_id: p.category_id for p in rows(db, Product)}
    assert products["1"] == categories["Pets > Beds > Dogs"].id
    assert products["2"] == categories["Pets > Beds"].id
    beds = [c for c in rows(db, SourceCategory) if c.level == "section"]
    assert sorted(c.name for c in beds) == ["Beds", "Beds", "Beds "]  # Source names are kept.


def test_invalid_records_are_logged_and_the_rest_imported(db: Engine) -> None:
    bad = item(2, price=0, title=" ")
    result = import_crawl(db, crawl(db, item(1), bad))
    assert (result["rejected"], result["variants_created"]) == (1, 1)
    failed = rows(db, FailedRecord)[0]
    assert (failed.source_record_id, failed.stage, failed.raw) == ("2", "validation", bad)
    assert [r.split(":")[0] for r in failed.reasons] == ["title", "price"]
    assert not rows(db, SyncRun)[-1].is_complete


def test_repeating_an_import_changes_nothing(db: Engine) -> None:
    documents = [item(1, 1, upc="036000291452"), item(2, 1)]
    import_crawl(db, crawl(db, *documents))
    before = [(v.id, v.updated_at) for v in rows(db, ProductVariant)]
    result = import_crawl(db, crawl(db, *documents))
    changes = {k: v for k, v in result.items() if k.endswith(("created", "updated"))}
    assert set(changes.values()) == {0}
    assert [(v.id, v.updated_at) for v in rows(db, ProductVariant)] == before
    assert len(rows(db, ProductIdentifier)) == 1


def test_only_changed_variants_are_updated(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1, 1, upc="036000291452"), item(2, 1)))
    result = import_crawl(db, crawl(db, item(1, 1, price=9, upc="4006381333931"), item(2, 1)))
    assert (result["variants_updated"], result["products_updated"]) == (1, 0)
    assert rows(db, ProductVariant)[0].wholesale_price == 9
    assert [i.normalized_value for i in rows(db, ProductIdentifier)] == ["04006381333931"]


def test_products_absent_from_a_crawl_are_left_alone(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1), item(2)))
    import_crawl(db, crawl(db, item(1)))
    assert [v.status for v in rows(db, ProductVariant)] == ["active", "active"]


@pytest.mark.parametrize("status", ["running", "halted", "failed"])
def test_unfinished_crawls_are_refused(db: Engine, status: str) -> None:
    with pytest.raises(ImportFailed, match=status):
        import_crawl(db, crawl(db, item(1), status=status))
    assert rows(db, Product) == []


def test_a_failure_leaves_no_partial_import(db: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = crawl(db, item(1), item(2, price=0))
    monkeypatch.setattr(importer, "AFTER", ["SELECT 1/0"])
    with pytest.raises(Exception, match="division by zero"):
        import_crawl(db, run_id)
    for model in (Product, ProductVariant, Brand, Category, FailedRecord):
        assert rows(db, model) == []
    with Session(db) as session:
        assert session.scalar(select(func.count()).select_from(SyncRun)) == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("036000291452", ("00036000291452", True)),
        ("0 36000 29145-2", ("00036000291452", True)),
        ("4006381333931", ("04006381333931", True)),
        ("036000291453", ("036000291453", False)),
        ("000000000000", ("000000000000", False)),
        ("12345", ("12345", False)),
        ("N/A", ("N/A", False)),
    ],
)
def test_gtin_check(value: str, expected: tuple[str, bool]) -> None:
    assert normalize_gtin(value) == expected
