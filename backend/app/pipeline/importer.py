"""Creates and updates the catalog from the source records of one finished crawl."""

import json
from typing import Any

import structlog
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, func, select, text
from sqlalchemy.orm import Session

from app.models import FailedRecord, SourceProductRecord, SyncRun
from app.pipeline.identifiers import normalize_gtin
from app.pipeline.normalize import (
    brand_key,
    clean_category,
    clean_color,
    clean_description,
    clean_line,
)
from app.pipeline.pricing import apply_prices
from app.pipeline.reconcile import mark_discontinued
from app.schemas.topdawg import TopDawgListing
from app.scraping.runner import LOCK_ID

log = structlog.get_logger()

# TopDawg lists US suppliers and shows prices with "$"; its records carry no currency field.
CURRENCY = "USD"
ATTRIBUTES = ("gender", "age_group", "pack_of", "marketplace_availability")

STAGE = """
CREATE TEMP TABLE stage (
    record_id bigint, source_product_id text, group_id text, title text, description text,
    sku text, tdid text, brand text, brand_key text, color text,
    price numeric(12,4), msrp numeric(12,4),
    plan_prices jsonb, is_available boolean, shipping jsonb, attributes jsonb, image_urls jsonb,
    raw_department text, raw_section text, raw_category text,
    department text, section text, category text,
    upc text, upc_normalized text, upc_valid boolean,
    first_seen_at timestamptz, last_seen_at timestamptz
) ON COMMIT DROP
"""

BRANDS = """
INSERT INTO brands (name, normalized_name)
SELECT min(brand), brand_key FROM stage WHERE brand IS NOT NULL GROUP BY 2
ON CONFLICT (normalized_name) DO NOTHING
"""


def _path(columns: list[str]) -> str:
    return f"concat_ws(' > ', {', '.join(columns)})"


def _categories(columns: list[str]) -> str:
    """Create one level of categories below the level before it."""
    parent = _path(columns[:-1]) if len(columns) > 1 else "NULL"
    return f"""
    INSERT INTO categories (parent_id, name, path)
    SELECT p.id, s.name, s.path
    FROM (SELECT DISTINCT {columns[-1]} AS name, {_path(columns)} AS path, {parent} AS parent
          FROM stage WHERE {columns[-1]} IS NOT NULL) s
    LEFT JOIN categories p ON p.path = s.parent
    ON CONFLICT (path) DO NOTHING
    """


def _source_categories(columns: list[str]) -> str:
    """Record the source's own category names, linked to our cleaned ones."""
    raw = [f"raw_{column}" for column in columns]
    joins, parent = "", "NULL::bigint"
    for depth, column in enumerate(raw[:-1]):
        joins += f"""
        JOIN source_categories p{depth} ON p{depth}.source_id = :source_id
             AND p{depth}.name = s.{column}
             AND p{depth}.parent_id IS NOT DISTINCT FROM {parent}"""
        parent = f"p{depth}.id"
    return f"""
    INSERT INTO source_categories (source_id, parent_id, level, name, category_id)
    SELECT :source_id, {parent}, '{columns[-1]}', s.{raw[-1]}, c.id
    FROM (SELECT DISTINCT {", ".join(raw)}, {_path(columns)} AS path FROM stage
          WHERE {" AND ".join(f"{c} IS NOT NULL" for c in columns)}) s
    JOIN categories c ON c.path = s.path {joins}
    ON CONFLICT (source_id, parent_id, level, name)
    DO UPDATE SET category_id = excluded.category_id
    WHERE source_categories.category_id IS DISTINCT FROM excluded.category_id
    """


LEVELS = ["department", "section", "category"]

PRODUCT_FIELDS = ["title", "description", "brand_id", "category_id", "status"]
VARIANT_FIELDS = [
    "product_id",
    "tdid",
    "sku",
    "title",
    "color",
    "wholesale_price",
    "plan_prices",
    "msrp",
    "currency",
    "is_available",
    "shipping",
    "attributes",
    "image_urls",
    "status",
]


def _update_if_changed(table: str, fields: list[str]) -> str:
    """Leave unchanged rows alone, so updated_at always means a real change."""
    return f"""
    DO UPDATE SET {", ".join(f"{f} = excluded.{f}" for f in fields)}, updated_at = now()
    WHERE ({", ".join(f"{table}.{f}" for f in fields)})
          IS DISTINCT FROM ({", ".join(f"excluded.{f}" for f in fields)})
    RETURNING (xmax = 0) AS inserted
    """


# A product takes its shared fields from the group's lowest source ID, so repeat
# imports always choose the same one.
PRODUCT_STAGE = f"""
CREATE TEMP TABLE product_stage ON COMMIT DROP AS
SELECT s.group_id, s.title, s.description, b.id AS brand_id, c.id AS category_id,
       'active' AS status, s.first_seen, s.last_seen
FROM (SELECT DISTINCT ON (group_id) *, {_path(LEVELS)} AS path,
             min(first_seen_at) OVER (PARTITION BY group_id) AS first_seen,
             max(last_seen_at) OVER (PARTITION BY group_id) AS last_seen
      FROM stage ORDER BY group_id, length(source_product_id), source_product_id) s
LEFT JOIN brands b ON b.normalized_name = s.brand_key
LEFT JOIN categories c ON c.path = s.path
"""

PRODUCTS = f"""
INSERT INTO products (source_id, source_group_id, {", ".join(PRODUCT_FIELDS)},
                      first_seen_at, last_seen_at)
SELECT :source_id, group_id, {", ".join(PRODUCT_FIELDS)}, first_seen, last_seen
FROM product_stage
ON CONFLICT (source_id, source_group_id) {_update_if_changed("products", PRODUCT_FIELDS)}
"""

VARIANTS = f"""
INSERT INTO product_variants (source_id, source_product_id, {", ".join(VARIANT_FIELDS)},
                              first_seen_at, last_seen_at)
SELECT :source_id, s.source_product_id, p.id, s.tdid, s.sku, s.title, s.color, s.price,
       s.plan_prices, s.msrp, :currency, s.is_available, s.shipping, s.attributes,
       s.image_urls, 'active', s.first_seen_at, s.last_seen_at
FROM stage s JOIN products p ON p.source_id = :source_id AND p.source_group_id = s.group_id
ON CONFLICT (source_id, source_product_id)
{_update_if_changed("product_variants", VARIANT_FIELDS)}
"""

JOIN_VARIANT = "v.source_id = :source_id AND v.source_product_id = s.source_product_id"

# Catalog column -> staged column. Each difference becomes one history row.
VARIANT_HISTORY = {
    "wholesale_price": "price",
    "msrp": "msrp",
    "is_available": "is_available",
    "title": "title",
    "sku": "sku",
    "color": "color",
    "image_urls": "image_urls",
}
HISTORY = [
    f"""INSERT INTO product_history (product_id, variant_id, run_id, field, old_value, new_value)
        SELECT v.product_id, v.id, :run_id, '{field}', v.{field}::text, s.{staged}::text
        FROM stage s JOIN product_variants v ON {JOIN_VARIANT}
        WHERE v.{field} IS DISTINCT FROM s.{staged}"""
    for field, staged in VARIANT_HISTORY.items()
] + [
    f"""INSERT INTO product_history (product_id, run_id, field, old_value, new_value)
        SELECT p.id, :run_id, '{field}', p.{field}::text, s.{field}::text
        FROM product_stage s JOIN products p
             ON p.source_id = :source_id AND p.source_group_id = s.group_id
        WHERE p.{field} IS DISTINCT FROM s.{field}"""
    for field in ("title", "description")
]
REACTIVATED = f"""
INSERT INTO product_history (product_id, variant_id, run_id, field, old_value, new_value)
SELECT v.product_id, v.id, :run_id, 'status', v.status, 'active'
FROM stage s JOIN product_variants v ON {JOIN_VARIANT} WHERE v.status <> 'active'
"""

AFTER = [
    # Identifiers the source no longer lists are removed; the originals stay in the raw record.
    f"""DELETE FROM product_identifiers i USING product_variants v, stage s
        WHERE {JOIN_VARIANT} AND i.variant_id = v.id AND i.type = 'upc'
          AND i.normalized_value IS DISTINCT FROM s.upc_normalized""",
    f"""INSERT INTO product_identifiers
            (variant_id, type, original_value, normalized_value, is_valid)
        SELECT v.id, 'upc', s.upc, s.upc_normalized, s.upc_valid
        FROM stage s JOIN product_variants v ON {JOIN_VARIANT} WHERE s.upc IS NOT NULL
        ON CONFLICT DO NOTHING""",
    f"""UPDATE source_product_records r SET variant_id = v.id
        FROM stage s JOIN product_variants v ON {JOIN_VARIANT}
        WHERE r.id = s.record_id AND r.variant_id IS DISTINCT FROM v.id""",
    f"""UPDATE product_variants v SET last_seen_at = s.last_seen_at FROM stage s
        WHERE {JOIN_VARIANT} AND v.last_seen_at < s.last_seen_at""",
    """UPDATE products p SET last_seen_at = s.seen
       FROM (SELECT group_id, max(last_seen_at) AS seen FROM stage GROUP BY 1) s
       WHERE p.source_id = :source_id AND p.source_group_id = s.group_id
         AND p.last_seen_at < s.seen""",
    # Brands and categories left empty by better cleaning. Deepest categories go first.
    "DELETE FROM brands b WHERE NOT EXISTS (SELECT FROM products WHERE brand_id = b.id)",
    *[
        """DELETE FROM categories c
           WHERE NOT EXISTS (SELECT FROM products WHERE category_id = c.id)
             AND NOT EXISTS (SELECT FROM source_categories WHERE category_id = c.id)
             AND NOT EXISTS (SELECT FROM pricing_rules WHERE category_id = c.id)
             AND NOT EXISTS (SELECT FROM categories WHERE parent_id = c.id)"""
    ]
    * 3,
]


class ImportFailed(Exception):
    pass


def import_crawl(engine: Engine, crawl_run_id: int) -> dict[str, int]:
    """Import one crawl in a single transaction. On any error nothing is changed."""
    with Session(engine) as session, session.begin():
        if not session.scalar(select(func.pg_try_advisory_xact_lock(LOCK_ID))):
            raise ImportFailed("A crawl or another import is running")
        crawl = session.get(SyncRun, crawl_run_id)
        if crawl is None or crawl.kind != "listing_crawl":
            raise ImportFailed(f"Run {crawl_run_id} is not a crawl")
        if crawl.status != "succeeded":
            raise ImportFailed(f"Crawl {crawl_run_id} has status {crawl.status}")

        # Importing the same crawl again applies new cleaning rules. Nothing changed at the
        # source, so that must not appear as product history.
        reprocessing = bool(
            session.scalar(
                select(func.count())
                .select_from(SyncRun)
                .where(
                    SyncRun.kind == "catalog_import",
                    SyncRun.status == "succeeded",
                    SyncRun.scope["crawl_run_id"].as_integer() == crawl.id,
                )
            )
        )
        run = SyncRun(
            source_id=crawl.source_id, kind="catalog_import", scope={"crawl_run_id": crawl.id}
        )
        session.add(run)
        session.flush()

        connection = session.connection()
        connection.execute(text(STAGE))
        read, rejected = _stage_records(engine, connection, session, crawl.id, run.id)
        connection.execute(text("ANALYZE stage"))

        parameters = {"source_id": crawl.source_id, "currency": CURRENCY, "run_id": run.id}
        connection.execute(text(BRANDS))
        for depth in range(1, 4):
            connection.execute(text(_categories(LEVELS[:depth])))
        for depth in range(1, 4):
            connection.execute(text(_source_categories(LEVELS[:depth])), parameters)
        connection.execute(text(PRODUCT_STAGE))
        changes = 0
        for statement in [REACTIVATED] if reprocessing else [*HISTORY, REACTIVATED]:
            changes += connection.execute(text(statement), parameters).rowcount
        counters = {"read": read, "rejected": rejected, "changes_recorded": changes}
        for name, statement in (("products", PRODUCTS), ("variants", VARIANTS)):
            inserted = connection.execute(text(statement), parameters).scalars().all()
            counters[f"{name}_created"] = sum(inserted)
            counters[f"{name}_updated"] = len(inserted) - sum(inserted)
        for statement in AFTER:
            connection.execute(text(statement), parameters)
        counters |= mark_discontinued(session, crawl, run.id)
        counters["prices_calculated"] = apply_prices(connection)

        run.counters = counters
        run.status = "succeeded"
        run.is_complete = crawl.is_complete and rejected == 0
        run.finished_at = func.clock_timestamp()
        log.info("catalog_imported", run_id=run.id, crawl_run_id=crawl.id, **counters)
        return {"run_id": run.id} | counters


def _stage_records(
    engine: Engine, connection: Connection, session: Session, crawl_run_id: int, run_id: int
) -> tuple[int, int]:
    """Validate every record. Good ones are copied to `stage`, bad ones are logged."""
    query = (
        select(
            SourceProductRecord.id,
            SourceProductRecord.source_record_id,
            SourceProductRecord.raw,
            SourceProductRecord.first_seen_at,
            SourceProductRecord.last_seen_at,
        )
        .where(SourceProductRecord.last_run_id == crawl_run_id)
        .order_by(SourceProductRecord.id)
    )
    read, failures = 0, []
    cursor = connection.connection.cursor()
    # A second connection streams the input while this one copies the output.
    with (
        engine.connect().execution_options(yield_per=2000) as reader,
        cursor.copy("COPY stage FROM STDIN") as copy,
    ):
        for row in reader.execute(query):
            read += 1
            try:
                listing = TopDawgListing.model_validate(row.raw)
            except ValidationError as error:
                reasons = [
                    f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                    for e in error.errors(include_url=False)
                ]
                failures.append(
                    FailedRecord(
                        run_id=run_id,
                        source_record_id=row.source_record_id,
                        stage="validation",
                        reasons=reasons,
                        raw=row.raw,
                    )
                )
                continue
            copy.write_row(_stage_row(row, listing))
    session.add_all(failures)
    session.flush()
    return read, len(failures)


def _stage_row(row: Any, listing: TopDawgListing) -> tuple[Any, ...]:
    raw = row.raw
    plans = {k.removeprefix("price_"): v for k, v in raw.items() if k.startswith("price_")}
    attributes = {k: raw[k] for k in ATTRIBUTES if raw.get(k) not in (None, "", [])}
    ship_from = raw.get("ship_from")
    brand = clean_line(listing.brand)
    upc, upc_valid = normalize_gtin(listing.upc) if listing.upc else (None, None)
    return (
        row.id,
        listing.id,
        listing.group_id,
        clean_line(listing.title) or listing.title,
        clean_description(listing.description),
        listing.sku,
        listing.tdid,
        brand,
        brand_key(brand) if brand else None,
        clean_color(listing.color),
        listing.price,
        listing.msrp,
        json.dumps(plans) if plans else None,
        listing.quantity,
        json.dumps({"ship_from": ship_from}) if ship_from else None,
        json.dumps(attributes) if attributes else None,
        json.dumps([raw["picture_url"]]) if listing.picture_url else None,
        raw["department"],
        raw.get("section") or "",
        raw.get("category") or "",
        clean_category(listing.department),
        clean_category(listing.section),
        clean_category(listing.category),
        listing.upc,
        upc,
        upc_valid,
        row.first_seen_at,
        row.last_seen_at,
    )
