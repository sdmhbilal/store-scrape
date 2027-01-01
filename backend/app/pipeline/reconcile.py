"""Marks products that the source no longer lists."""

import structlog
from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

from app.models import SyncRun
from app.scraping.scope import Scope

log = structlog.get_logger()

# A larger drop is more likely a fault at the source than real discontinuations.
MAX_MISSING_SHARE = 0.10

MISSING = """
FROM source_product_records r JOIN product_variants v ON v.id = r.variant_id
WHERE r.source_id = :source_id AND r.last_run_id <> :crawl_id AND v.status = 'active'
  AND r.raw ->> :field = :value
"""


def mark_discontinued(session: Session, crawl: SyncRun, run_id: int) -> dict[str, int]:
    """Only slices that this crawl collected completely are considered.

    A partial slice counts once all of its known groups have been asked for again.
    """
    result = {"variants_discontinued": 0, "slices_held_back": 0}
    newer = session.scalar(
        select(
            exists().where(
                SyncRun.source_id == crawl.source_id,
                SyncRun.kind == "listing_crawl",
                SyncRun.id > crawl.id,
            )
        )
    )
    # A newer crawl has already moved the "last seen" marks that this check relies on.
    if not crawl.is_complete or newer or not crawl.scope:
        return result
    for item in Scope.model_validate(crawl.scope).slices:
        if item.partial and "rechecked_groups" not in crawl.counters:
            continue
        values = {
            "source_id": crawl.source_id,
            "crawl_id": crawl.id,
            "field": item.field,
            "value": item.value,
            "run_id": run_id,
        }
        missing = session.execute(text(f"SELECT count(*) {MISSING}"), values).scalar_one()
        if not missing:
            continue
        if item.partial:
            seen = crawl.counters.get("collected", {}).get("slices", {}).get(item.name, 0)
        else:
            seen = crawl.counters.get("reported", {}).get(item.name, 0)
        if missing > (missing + seen) * MAX_MISSING_SHARE:
            log.warning("discontinued_held_back", slice=item.name, missing=missing)
            result["slices_held_back"] += 1
            continue
        session.execute(
            text(f"""
            WITH gone AS (
                UPDATE product_variants SET status = 'discontinued', updated_at = now()
                WHERE id IN (SELECT v.id {MISSING}) RETURNING id, product_id
            )
            INSERT INTO product_history
                (product_id, variant_id, run_id, field, old_value, new_value)
            SELECT product_id, id, :run_id, 'status', 'active', 'discontinued' FROM gone
            """),
            values,
        )
        result["variants_discontinued"] += missing
    if result["variants_discontinued"]:
        session.execute(
            text("""
            UPDATE products p SET status = 'discontinued', updated_at = now()
            WHERE p.source_id = :source_id AND p.status = 'active' AND NOT EXISTS (
                SELECT FROM product_variants v WHERE v.product_id = p.id AND v.status = 'active')
            """),
            {"source_id": crawl.source_id},
        )
    return result
