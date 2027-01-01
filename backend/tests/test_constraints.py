"""Rows here are test doubles in the test database. Each test is rolled back."""

from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    BigCommerceProductMapping,
    Category,
    DuplicateCandidate,
    PricingRule,
    Product,
    ProductVariant,
    Source,
    SourceCategory,
    SyncRun,
)


@pytest.fixture
def product(session: Session) -> Product:
    source = Source(code="test", name="Test double", kind="test")
    session.add(source)
    session.flush()
    product = Product(source_id=source.id, source_group_id="g1", title="Test double")
    session.add(product)
    session.flush()
    return product


def variant(product: Product, source_product_id: str = "v1", **values: object) -> ProductVariant:
    defaults = {"title": "Test double", "wholesale_price": Decimal("1.25"), "currency": "USD"}
    return ProductVariant(
        product_id=product.id,
        source_id=product.source_id,
        source_product_id=source_product_id,
        **(defaults | values),
    )


def assert_rejected(session: Session, *rows: object) -> None:
    with pytest.raises(IntegrityError):
        session.add_all(rows)
        session.flush()


def test_fields_missing_from_the_source_stay_null(session: Session, product: Product) -> None:
    row = variant(product)
    session.add(row)
    session.flush()
    session.refresh(row)
    assert row.inventory_quantity is None
    assert row.map_price is None
    assert row.selling_price is None
    assert row.sku is None
    assert row.attributes is None
    assert row.map_status == "unknown"


def test_source_product_id_is_unique(session: Session, product: Product) -> None:
    assert_rejected(session, variant(product), variant(product))


def test_wholesale_price_is_required(session: Session, product: Product) -> None:
    assert_rejected(session, variant(product, wholesale_price=None))


def test_negative_inventory_is_rejected(session: Session, product: Product) -> None:
    assert_rejected(session, variant(product, inventory_quantity=-1))


def test_map_applies_needs_a_price(session: Session, product: Product) -> None:
    assert_rejected(session, variant(product, map_status="applies"))


def test_only_a_successful_run_can_be_complete(session: Session, product: Product) -> None:
    assert_rejected(
        session,
        SyncRun(source_id=product.source_id, kind="crawl", status="failed", is_complete=True),
    )


def test_top_level_source_category_is_unique(session: Session, product: Product) -> None:
    def row() -> SourceCategory:
        return SourceCategory(source_id=product.source_id, level="department", name="A")

    assert_rejected(session, row(), row())


def test_product_is_mapped_once_per_store(session: Session, product: Product) -> None:
    def row() -> BigCommerceProductMapping:
        return BigCommerceProductMapping(store_hash="s", product_id=product.id)

    assert_rejected(session, row(), row())


def test_duplicate_pair_has_one_order(session: Session, product: Product) -> None:
    a, b = variant(product, "a"), variant(product, "b")
    session.add_all([a, b])
    session.flush()
    low, high = sorted([a.id, b.id])
    assert_rejected(session, DuplicateCandidate(variant_a_id=high, variant_b_id=low, rule="upc"))


def test_one_active_pricing_rule_per_category(session: Session) -> None:
    category = Category(name="A", path="a")
    session.add(category)
    session.flush()

    def rule(active: bool) -> PricingRule:
        return PricingRule(category_id=category.id, multiplier=Decimal("1.5"), is_active=active)

    session.add_all([rule(False), rule(False), rule(True)])
    session.flush()
    assert_rejected(session, rule(True))
