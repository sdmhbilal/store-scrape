"""Sends products to the store.

Each product is recorded before it is sent and again when the store answers, in separate
transactions. If the answer is lost, the next sync finds the product in the store by SKU.
"""

from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import islice, zip_longest
from typing import Any

import structlog
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.integrations.bigcommerce.client import WORKERS, Rejected, StoreError, StoreWriter
from app.integrations.bigcommerce.payload import PACK_SIZE, payload_hash
from app.integrations.bigcommerce.planner import (
    MAYBE_DUPLICATE,
    NO_DESCRIPTION,
    NO_IMAGE,
    PlannedProduct,
    evaluate,
    store_problems,
)
from app.models import BigCommerceProductMapping, Source, SyncRun
from app.scraping.runner import LOCK_ID

log = structlog.get_logger()
MAX_FAILURES_IN_A_ROW = 5
LOG_EVERY = 25
# Products with one of these notes are added only when named.
NOT_PICKED = {NO_IMAGE, NO_DESCRIPTION, MAYBE_DUPLICATE}
# Set once. After that they belong to whoever manages the store.
ONLY_ON_CREATE = {"is_visible", "images", "variants"}


@contextmanager
def _only_one_job(engine: Engine) -> Iterator[None]:
    """Shares the crawl and import lock, so the catalog cannot change during a sync."""
    with engine.connect() as connection:
        if not connection.scalar(select(func.pg_try_advisory_lock(LOCK_ID))):
            raise StoreError("A crawl, an import or another sync is running")
        try:
            yield
        finally:
            connection.scalar(select(func.pg_advisory_unlock(LOCK_ID)))


def _mapping(
    session: Session, store_hash: str, product_id: int, variant_id: int | None = None
) -> BigCommerceProductMapping:
    table = BigCommerceProductMapping
    row = session.scalar(
        select(table).where(
            table.store_hash == store_hash,
            table.product_id == product_id,
            table.variant_id.is_not_distinct_from(variant_id),
        )
    )
    if row is None:
        row = table(store_hash=store_hash, product_id=product_id, variant_id=variant_id)
        session.add(row)
    return row


def _send(
    store: StoreWriter, product: PlannedProduct, category_id: int
) -> tuple[int, dict[str, int]]:
    """Returns the store's product ID and its variant IDs by SKU."""
    body = product.payload | {"categories": [category_id]}
    if product.bc_product_id is None:
        return store.create_product(body)
    variants = body.get("variants", [])
    ids = store.product_variants(product.bc_product_id)
    skus = {v["sku"].lower() for v in variants} or {body["sku"].lower()}
    if set(ids) != skus:
        raise Rejected("The product's variants have changed. Update it in the store by hand")
    changes = {k: v for k, v in body.items() if k not in ONLY_ON_CREATE}
    if field_id := store.custom_fields(product.bc_product_id).get(PACK_SIZE):
        # Change the field in place. If the pack is gone, one piece is the correct size.
        field = changes.get("custom_fields", [{"name": PACK_SIZE, "value": "1"}])[0]
        changes["custom_fields"] = [field | {"id": field_id}]
    store.update_product(product.bc_product_id, changes)
    store.update_variants(
        [
            {"id": ids[v["sku"].lower()]} | {k: v[k] for k in v if k != "option_values"}
            for v in variants
        ]
    )
    return product.bc_product_id, ids


def _sync_one(
    engine: Engine, store: StoreWriter, product: PlannedProduct, category_id: int
) -> None:
    with Session(engine) as session, session.begin():
        _mapping(session, store.store_hash, product.product_id).status = "pending"
    try:
        bc_id, ids = _send(store, product, category_id)
    except StoreError as error:
        with Session(engine) as session, session.begin():
            row = _mapping(session, store.store_hash, product.product_id)
            row.status, row.last_error = "failed", str(error)
        raise
    with Session(engine) as session, session.begin():
        row = _mapping(session, store.store_hash, product.product_id)
        row.bc_product_id, row.status, row.last_error = bc_id, "synced", None
        row.synced_hash = payload_hash(product.payload, product.category)
        row.synced_at = datetime.now(UTC)
    if product.action != "create":
        return
    variants = product.payload.get("variants") or [product.payload]
    if any(v["sku"].lower() not in ids for v in variants):
        ids = store.product_variants(bc_id)
    with Session(engine) as session, session.begin():
        for variant_id, variant in zip(product.variant_ids, variants, strict=True):
            row = _mapping(session, store.store_hash, product.product_id, variant_id)
            row.bc_product_id, row.bc_variant_id = bc_id, ids.get(variant["sku"].lower())
            row.status, row.synced_at = "synced", datetime.now(UTC)


def _interleave(
    products: list[PlannedProduct], *keys: Callable[[PlannedProduct], Any]
) -> list[PlannedProduct]:
    """Take one product from each group in turn, and do the same inside each group."""
    if not keys:
        return products
    groups: dict[Any, list[PlannedProduct]] = {}
    for product in products:
        groups.setdefault(keys[0](product), []).append(product)
    turns = zip_longest(*(_interleave(group, *keys[1:]) for group in groups.values()))
    return [product for turn in turns for product in turn if product is not None]


def _pick(products: list[PlannedProduct], count: int, category: str | None) -> set[int]:
    """Choose new products, spread over departments, their sections and brands."""
    ready = [
        product
        for product in products
        if product.action == "create"
        and not NOT_PICKED.intersection(product.notes)
        and (category is None or f"{product.category} > ".startswith(f"{category} > "))
    ]
    spread = _interleave(
        ready,
        lambda p: p.category.split(" > ")[0],
        lambda p: " > ".join(p.category.split(" > ")[:2]),
        lambda p: p.payload["brand_name"],
    )
    return {product.product_id for product in spread[:count]}


def _prepare(
    store: StoreWriter, products: list[PlannedProduct], pool: ThreadPoolExecutor
) -> dict[str, int]:
    """Create missing brands and categories first, and return category IDs by path.

    Each is created once, here. Two products sent together could otherwise create it twice.
    """
    known = store.brands()
    names = {(p.payload["brand_name"] or "").lower(): p.payload["brand_name"] for p in products}
    list(pool.map(store.create_brand, [n for key, n in names.items() if key and key not in known]))

    ids = {(parent, name.lower()): id_ for id_, (parent, name) in store.categories().items()}
    paths = {p.category: p.category.split(" > ") for p in products}
    found = dict.fromkeys(paths, 0)
    for level in range(max(map(len, paths.values()))):
        here = {path: names[level] for path, names in paths.items() if len(names) > level}
        missing = {
            (found[path], name.lower()): name
            for path, name in here.items()
            if (found[path], name.lower()) not in ids
        }
        created = pool.map(store.create_category, missing.values(), [key[0] for key in missing])
        ids |= zip(missing, created, strict=True)
        found |= {path: ids[found[path], name.lower()] for path, name in here.items()}
    return found


def _send_all(
    engine: Engine, store: StoreWriter, products: list[PlannedProduct], counts: Counter[str]
) -> None:
    """Send several products at once. After a failure, go one by one until one works."""
    waiting = iter(products)
    running: dict[Future[None], PlannedProduct] = {}
    in_a_row, limit = 0, 1  # Start with one, so that a bad token costs one request.
    with ThreadPoolExecutor(WORKERS) as pool:
        category_ids = _prepare(store, products, pool)
        while True:
            for product in islice(waiting, max(0, limit - len(running))):
                task = pool.submit(
                    _sync_one, engine, store, product, category_ids[product.category]
                )
                running[task] = product
            if not running:
                return
            for task in wait(running, return_when=FIRST_COMPLETED).done:
                product = running.pop(task)
                try:
                    task.result()
                except Rejected as error:
                    counts["failed"] += 1
                    in_a_row, limit = in_a_row + 1, 1
                    log.warning("product_failed", product=product.product_id, error=str(error))
                    if in_a_row == MAX_FAILURES_IN_A_ROW:
                        raise StoreError(f"{in_a_row} products failed in a row") from error
                    continue
                in_a_row, limit = 0, WORKERS
                counts["created" if product.action == "create" else "updated"] += 1
                if (sent := counts["created"] + counts["updated"]) % LOG_EVERY == 0:
                    log.info("sync_progress", sent=sent, of=len(products))


def _start(engine: Engine, wanted: set[int]) -> int:
    with Session(engine) as session, session.begin():
        source_id = session.scalar(select(func.min(Source.id)))
        if source_id is None:
            raise StoreError("The catalog is empty")
        run = SyncRun(source_id=source_id, kind="bigcommerce_sync", scope={"add": sorted(wanted)})
        session.add(run)
        session.flush()
        return run.id


def _finish(engine: Engine, run_id: int, status: str, counters: dict[str, int]) -> None:
    with Session(engine) as session, session.begin():
        run = session.get(SyncRun, run_id)
        run.status, run.counters = status, counters
        run.is_complete = status == "succeeded" and not counters["failed"]
        run.finished_at = datetime.now(UTC)


def sync(
    engine: Engine,
    store: StoreWriter,
    wanted: set[int],
    add: int = 0,
    category: str | None = None,
) -> dict[str, Any]:
    """Update every product already in the store, and create the wanted ones.

    `add` chooses that many more new products, from `category` if one is given.
    """
    with _only_one_job(engine):
        if problems := store_problems(store.info()):
            raise StoreError(" ".join(problems))
        with Session(engine) as session:
            found = list(evaluate(session, store))
        if add:
            wanted = wanted | _pick([p for p in found if p.product_id not in wanted], add, category)
        chosen = [p for p in found if p.bc_product_id is not None or p.product_id in wanted]
        if unknown := wanted - {product.product_id for product in chosen}:
            raise StoreError(f"Not active products: {sorted(unknown)}")
        run_id = _start(engine, wanted)
        counts = Counter(created=0, updated=0, unchanged=0, held=0, failed=0)
        status = "failed"
        try:
            for product in chosen:
                if product.action == "unchanged":
                    counts["unchanged"] += 1
                elif product.action == "hold":
                    counts["held"] += 1
                    log.warning(
                        "product_held", product=product.product_id, why=product.held_because
                    )
            to_send = [p for p in chosen if p.action in ("create", "update")]
            if to_send:
                _send_all(engine, store, to_send, counts)
            status = "succeeded"
        except StoreError:
            status = "halted"
            raise
        finally:
            _finish(engine, run_id, status, dict(counts))
    return {"run_id": run_id} | counts
