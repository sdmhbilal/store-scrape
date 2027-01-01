"""Works out what a sync would do. It reads the catalog and the store, and sends nothing."""

import re
import tomllib
from collections import Counter
from collections.abc import Iterator
from itertools import groupby
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.integrations.bigcommerce.client import StoreInfo, StoreReader
from app.integrations.bigcommerce.payload import (
    MAX_NAME,
    MAX_VARIANTS,
    CatalogProduct,
    Variant,
    build_payload,
    find_options,
    pack_size,
    payload_hash,
)
from app.models import BigCommerceProductMapping

CONFIG = Path(__file__).parents[3] / "config" / "bigcommerce.toml"

# Why a product is held back. Each is counted in the report.
NOT_GOODS = "not_real_goods"
IN_REVIEW = "supplier_is_reviewing_details"
NO_PRICE = "no_selling_price"
UNCLEAR_VARIANTS = "variants_look_the_same"
TOO_MANY = "too_many_variants"
LONG_NAME = "name_too_long"
NAME_USED = "name_already_used"
SKU_USED = "sku_already_used"
NO_STOCK = "out_of_stock"
DUPLICATE = "confirmed_duplicate"
# These stop a product from being added. One already in the store still needs its stock and
# price kept up to date.
ONLY_WHEN_NEW = {NOT_GOODS, IN_REVIEW, UNCLEAR_VARIANTS, DUPLICATE}
# Worth knowing, but not a reason to hold a product back.
NO_IMAGE = "no_image"
NO_DESCRIPTION = "no_description"
MAP_UNKNOWN = "map_price_unknown"
MAYBE_DUPLICATE = "possible_duplicate_not_reviewed"
PACK = "price_is_for_a_pack"

# A product in the store keeps the variants it was sent with. Those that TopDawg no longer
# lists become unavailable, and variants it adds later are left out.
PRODUCTS = """
WITH in_store AS (
    SELECT product_id, variant_id FROM bigcommerce_product_mappings
    WHERE store_hash = :store_hash AND variant_id IS NOT NULL
), chosen AS (
    SELECT product_id, variant_id FROM in_store
    UNION ALL
    SELECT v.product_id, v.id FROM product_variants v JOIN products p ON p.id = v.product_id
    WHERE v.status = 'active' AND p.status = 'active'
      AND v.product_id NOT IN (SELECT product_id FROM in_store)
)
SELECT p.id AS product_id, p.title AS product_title, p.description, b.name AS brand,
       c.path AS category, v.id, v.sku, v.title, v.color, v.image_urls ->> 0 AS image_url,
       v.wholesale_price, v.msrp, v.selling_price, v.map_status,
       coalesce(v.is_available, false) AND v.status = 'active' AS is_available,
       (SELECT min(i.normalized_value) FROM product_identifiers i
        WHERE i.variant_id = v.id AND i.type = 'upc' AND i.is_valid) AS upc,
       (SELECT min(r.raw ->> 'pack_of') FROM source_product_records r
        WHERE r.variant_id = v.id) AS pack_of
FROM chosen
JOIN products p ON p.id = chosen.product_id
JOIN product_variants v ON v.id = chosen.variant_id
LEFT JOIN brands b ON b.id = p.brand_id
LEFT JOIN categories c ON c.id = p.category_id
WHERE cast(:category AS text) IS NULL OR c.path = :category
   OR starts_with(c.path, :category || ' > ')
ORDER BY p.id, v.id
"""


class PlannedProduct(BaseModel):
    product_id: int
    bc_product_id: int | None
    variant_ids: list[int]  # In the same order as the payload's variants.
    action: str  # create, update, unchanged or hold
    held_because: list[str]
    notes: list[str]
    category: str | None
    payload: dict[str, Any] | None


class Plan(BaseModel):
    store: StoreInfo
    category: str | None
    store_problems: list[str]
    products_checked: int
    actions: dict[str, int]
    ready_except_price: int
    held_because: dict[str, int]
    notes: dict[str, int]
    examples: list[PlannedProduct]


def load_products(
    session: Session, category: str | None, store_hash: str = ""
) -> Iterator[CatalogProduct]:
    rows = session.execute(text(PRODUCTS), {"category": category, "store_hash": store_hash})
    for product_id, group in groupby(rows, key=lambda row: row.product_id):
        records = list(group)
        first = records[0]
        yield CatalogProduct(
            id=product_id,
            title=first.product_title,
            description=first.description,
            brand=first.brand,
            category=first.category,
            variants=[
                Variant(**{name: getattr(r, name) for name in Variant.__dataclass_fields__})
                for r in records
            ],
        )


def _products_in_pairs(session: Session, status: str) -> list[tuple[int, int]]:
    query = """SELECT a.product_id, b.product_id FROM duplicate_candidates c
               JOIN product_variants a ON a.id = c.variant_a_id
               JOIN product_variants b ON b.id = c.variant_b_id
               WHERE c.status = :status AND a.product_id <> b.product_id
                 AND a.status = 'active' AND b.status = 'active'"""
    return [tuple(row) for row in session.execute(text(query), {"status": status})]


def _problems(
    product: CatalogProduct, excluded: re.Pattern[str], excluded_categories: set[str]
) -> list[str]:
    variants = product.variants
    checks = {
        NOT_GOODS: any(excluded.search(t) for t in (product.title, *(v.title for v in variants))),
        IN_REVIEW: not excluded_categories.isdisjoint((product.category or "").split(" > ")),
        NO_PRICE: any(not v.selling_price for v in variants),
        UNCLEAR_VARIANTS: find_options(variants) is None,
        TOO_MANY: len(variants) > MAX_VARIANTS,
        LONG_NAME: len(product.title) > MAX_NAME,
    }
    return [name for name, failed in checks.items() if failed]


def _notes(product: CatalogProduct, unreviewed: set[int]) -> list[str]:
    checks = {
        NO_IMAGE: not any(v.image_url for v in product.variants),
        NO_DESCRIPTION: not product.description,
        MAP_UNKNOWN: any(v.map_status == "unknown" for v in product.variants),
        MAYBE_DUPLICATE: product.id in unreviewed,
        PACK: any(pack_size(v) for v in product.variants),
    }
    return [name for name, applies in checks.items() if applies]


def evaluate(
    session: Session, store: StoreReader, category: str | None = None
) -> Iterator[PlannedProduct]:
    """Decide on every product. Names are claimed in order, so the whole scope must be read."""
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    excluded = re.compile("|".join(config["excluded_titles"]), re.IGNORECASE)
    mappings = {
        mapping.product_id: mapping
        for mapping in session.scalars(
            select(BigCommerceProductMapping).where(
                BigCommerceProductMapping.store_hash == store.store_hash,
                BigCommerceProductMapping.variant_id.is_(None),
            )
        )
    }
    names = {name.lower(): id_ for id_, name in store.product_names().items()}
    skus = store.skus()
    # Of two products confirmed to be the same, the one added first is the one to sell.
    repeated = {max(pair) for pair in _products_in_pairs(session, "confirmed")}
    unreviewed = {id_ for pair in _products_in_pairs(session, "pending") for id_ in pair}

    for product in load_products(session, category, store.store_hash):
        mapping = mappings.get(product.id)
        own_id = mapping.bc_product_id if mapping else None
        if mapping and own_id is None:
            # An earlier sync sent it but never got the answer. Use it if it did arrive.
            own_id = skus.get(product.variants[0].sku.lower())
        reasons = _problems(product, excluded, set(config["excluded_categories"]))
        if product.id in repeated:
            reasons.append(DUPLICATE)
        if own_id is not None:
            reasons = [reason for reason in reasons if reason not in ONLY_WHEN_NEW]
        # A product already in the store is kept and marked as unavailable instead.
        if own_id is None and not any(v.is_available for v in product.variants):
            reasons.append(NO_STOCK)
        if any(skus.get(v.sku.lower(), own_id) != own_id for v in product.variants):
            reasons.append(SKU_USED)
        name = product.title.lower()
        if names.get(name, own_id) != own_id:
            reasons.append(NAME_USED)
        elif not set(reasons) - {NO_PRICE}:
            # BigCommerce needs unique names. The first product that can be sold gets the name.
            names[name] = own_id if own_id is not None else -product.id

        notes = _notes(product, unreviewed)
        options = find_options(product.variants)
        if options is None and own_id is not None:
            options = [{} for _ in product.variants]  # Choices are only sent for new products.
        payload = build_payload(product, options) if options is not None else None
        if reasons:
            action = "hold"
        elif own_id is None:
            action = "create"
        elif mapping.synced_hash == payload_hash(payload, product.category):
            action = "unchanged"
        else:
            action = "update"
        yield PlannedProduct(
            product_id=product.id,
            bc_product_id=own_id,
            variant_ids=[v.id for v in product.variants],
            action=action,
            held_because=reasons,
            notes=notes,
            category=product.category,
            payload=payload,
        )


def store_problems(info: StoreInfo) -> list[str]:
    if info.currency == "USD":
        return []
    return [
        f"The store's currency is {info.currency}, but catalog prices are in USD. "
        "Prices would be wrong until the store's default currency is USD."
    ]


def make_plan(
    session: Session, store: StoreReader, category: str | None = None, examples: int = 20
) -> Plan:
    info = store.info()
    checked = almost = 0
    actions: Counter[str] = Counter()
    held: Counter[str] = Counter()
    noted: Counter[str] = Counter()
    ready: list[PlannedProduct] = []
    unpriced: list[PlannedProduct] = []
    for planned in evaluate(session, store, category):
        checked += 1
        reasons = planned.held_because
        actions[planned.action] += 1
        held.update(reasons)
        if reasons == [NO_PRICE]:
            almost += 1
            if len(unpriced) < examples:
                unpriced.append(planned)
        if not reasons or reasons == [NO_PRICE]:
            noted.update(planned.notes)
        if planned.action in ("create", "update") and len(ready) < examples:
            ready.append(planned)

    return Plan(
        store=info,
        category=category,
        store_problems=store_problems(info),
        products_checked=checked,
        actions=dict(actions),
        ready_except_price=almost,
        held_because=dict(held.most_common()),
        notes=dict(noted.most_common()),
        examples=(ready + unpriced)[:examples],
    )
