"""Builds the search index from the catalog: one document per active variant."""

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.models import Source, SyncRun
from app.search.client import SearchError, TypesenseClient

log = structlog.get_logger()

ALIAS = "variants"
BATCH = 4000
# An import can run for minutes, and its rows carry the time it started. Looking back
# further than any import takes makes sure an update never skips them.
OVERLAP = timedelta(hours=1)


def _field(name: str, type_: str, **options: Any) -> dict[str, Any]:
    return {"name": name, "type": type_, "optional": True} | options


FIELDS = [
    {"name": "product_id", "type": "string", "facet": True},
    {"name": "title", "type": "string"},
    _field("description", "string"),
    # Every code a person might type: SKU, SKU without the supplier prefix, UPC, MPN.
    {"name": "codes", "type": "string[]"},
    {"name": "sku", "type": "string"},
    _field("upc", "string"),
    _field("mpn", "string"),
    _field("brand", "string", facet=True),
    _field("department", "string", facet=True),
    _field("section", "string", facet=True),
    _field("category", "string", facet=True),
    _field("color", "string", facet=True),
    _field("size", "string", facet=True),
    _field("gender", "string", facet=True),
    _field("age_group", "string", facet=True),
    _field("marketplaces", "string[]", facet=True),
    {"name": "wholesale_price", "type": "float"},
    _field("msrp", "float"),
    _field("selling_price", "float"),
    {"name": "in_stock", "type": "bool", "facet": True},
    _field("inventory", "int32"),
    {"name": "added_at", "type": "int64"},
    # Returned with results, but not searchable.
    _field("image_url", "string", index=False),
    _field("source_url", "string", index=False),
]

DOCUMENTS = """
SELECT v.id, v.product_id, v.title, p.description, v.sku, b.name AS brand, c.path, v.color, v.size,
       v.attributes, v.wholesale_price, v.msrp, v.selling_price, v.is_available,
       v.inventory_quantity, v.image_urls, v.first_seen_at, v.status, r.source_url,
       (SELECT jsonb_agg(jsonb_build_array(i.type, i.original_value, i.normalized_value))
        FROM product_identifiers i WHERE i.variant_id = v.id) AS identifiers
FROM product_variants v
JOIN products p ON p.id = v.product_id
LEFT JOIN brands b ON b.id = p.brand_id
LEFT JOIN categories c ON c.id = p.category_id
LEFT JOIN source_product_records r ON r.variant_id = v.id
WHERE {where}
ORDER BY v.id
"""


def to_document(row: Any) -> dict[str, Any]:
    """Leave out missing values, so that filters never match an invented default."""
    levels = (row.path or "").split(" > ")
    attributes = row.attributes or {}
    identifiers = row.identifiers or []
    codes = {row.sku, row.sku.partition("-")[2]} if row.sku else set()
    for _, original, normalized in identifiers:
        codes |= {original, normalized, normalized.lstrip("0")}
    first = {type_: original for type_, original, _ in reversed(identifiers)}

    def number(value: Any) -> float | None:
        return None if value is None else float(value)

    document = {
        "id": str(row.id),
        "product_id": str(row.product_id),
        "title": row.title,
        "description": row.description,
        "codes": sorted(code for code in codes if code),
        "sku": row.sku or "",
        "upc": first.get("upc") or first.get("gtin"),
        "mpn": first.get("mpn"),
        "brand": row.brand,
        "department": levels[0] or None,
        "section": levels[1] if len(levels) > 1 else None,
        "category": levels[2] if len(levels) > 2 else None,
        "color": row.color,
        "size": row.size,
        "gender": attributes.get("gender"),
        "age_group": attributes.get("age_group"),
        "marketplaces": attributes.get("marketplace_availability"),
        "wholesale_price": number(row.wholesale_price),
        "msrp": number(row.msrp),
        "selling_price": number(row.selling_price),
        "in_stock": bool(row.is_available),
        "inventory": row.inventory_quantity,
        "added_at": int(row.first_seen_at.timestamp()),
        "image_url": (row.image_urls or [None])[0],
        "source_url": row.source_url,
    }
    return {key: value for key, value in document.items() if value is not None}


def _batches(engine: Engine, where: str, **values: Any) -> Iterator[list[Any]]:
    with engine.connect().execution_options(yield_per=BATCH) as connection:
        result = connection.execute(text(DOCUMENTS.format(where=where)), values)
        yield from (list(part) for part in result.partitions())


class CatalogIndex:
    def __init__(self, engine: Engine, client: TypesenseClient, alias: str = ALIAS) -> None:
        self._engine = engine
        self._client = client
        self._alias = alias

    def rebuild(self, record: bool = True) -> dict[str, Any]:
        """Fill a new collection, check it, then switch to it. Search keeps working."""
        started = self._database_time()
        name = f"{self._alias}_{started:%Y%m%d%H%M%S%f}"
        self._client.request(
            "POST",
            "/collections",
            json={"name": name, "fields": FIELDS, "token_separators": ["-", "/"]},
        )
        try:
            sent = 0
            for rows in _batches(self._engine, "v.status = 'active'"):
                self._client.upsert(name, [to_document(row) for row in rows])
                sent += len(rows)
            indexed = self._client.request("GET", f"/collections/{name}")["num_documents"]
            if indexed != sent:
                raise SearchError(f"Sent {sent} documents, but {indexed} were indexed")
        except BaseException:
            self._client.request("DELETE", f"/collections/{name}")
            raise
        self._client.request("PUT", f"/aliases/{self._alias}", json={"collection_name": name})
        for collection in self._client.request("GET", "/collections"):
            old = collection["name"]
            if old != name and old.rpartition("_")[0] == self._alias:
                self._client.request("DELETE", f"/collections/{old}")
        counters = {"indexed": sent, "removed": 0}
        if not record:
            return {"mode": "rebuild"} | counters
        return self._record("rebuild", started, counters)

    def update(self) -> dict[str, Any]:
        """Send only variants that changed since the last run."""
        with Session(self._engine) as session:
            last = session.scalar(
                select(func.max(SyncRun.started_at)).where(
                    SyncRun.kind == "search_index",
                    SyncRun.status == "succeeded",
                    SyncRun.scope["alias"].astext == self._alias,
                )
            )
        if last is None:
            raise SearchError("There is no index yet. Run a rebuild first")
        started = self._database_time()
        indexed = removed = 0
        changed = "greatest(v.updated_at, p.updated_at, v.first_seen_at) >= :since"
        for rows in _batches(self._engine, changed, since=last - OVERLAP):
            active = [row for row in rows if row.status == "active"]
            self._client.upsert(self._alias, [to_document(row) for row in active])
            indexed += len(active)
            gone = [str(row.id) for row in rows if row.status != "active"]
            for start in range(0, len(gone), 100):
                ids = ",".join(gone[start : start + 100])
                removed += self._client.request(
                    "DELETE",
                    f"/collections/{self._alias}/documents",
                    params={"filter_by": f"id:[{ids}]"},
                )["num_deleted"]
        return self._record("update", started, {"indexed": indexed, "removed": removed})

    def _database_time(self) -> datetime:
        with self._engine.connect() as connection:
            return connection.scalar(select(func.now()))

    def _record(self, mode: str, started: datetime, counters: dict[str, Any]) -> dict[str, Any]:
        with Session(self._engine) as session, session.begin():
            source_id = session.scalar(select(func.min(Source.id)))
            if source_id is not None:
                session.add(
                    SyncRun(
                        source_id=source_id,
                        kind="search_index",
                        scope={"alias": self._alias, "mode": mode},
                        status="succeeded",
                        is_complete=True,
                        counters=counters,
                        started_at=started,
                        finished_at=func.now(),
                    )
                )
        log.info("search_indexed", mode=mode, **counters)
        return {"mode": mode} | counters
