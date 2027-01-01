"""Measure the pipeline at several catalog sizes, using copies of real source records.

Usage, from backend/:  .venv/bin/python -m scripts.benchmark [SIZE ...]

It works in its own database and search index and removes both afterwards. The catalog is only
read. Products are never split, so each size is the nearest whole number of products below it.
"""

import json
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Source, SyncRun
from app.pipeline.duplicates import find_candidates
from app.pipeline.importer import import_crawl
from app.schemas.search import SearchQuery
from app.search.client import SearchError, TypesenseClient
from app.search.index import CatalogIndex
from app.search.query import search_catalog
from app.services.dashboard import overview

DATABASE = "catalog_benchmark"
ALIAS = "benchmark_variants"
SIZES = [10_000, 50_000, 100_000, 200_000]
COLUMNS = "source_record_id, source_group_id, raw, content_hash, source_url, parser_version"
# A fixed shuffle, so that each size is a fair mix and contains the smaller ones.
PICK = f"""
COPY (SELECT {COLUMNS} FROM (
    SELECT *, max(running) OVER (PARTITION BY source_group_id) AS group_end FROM (
        SELECT {COLUMNS}, count(*) OVER (ORDER BY md5(source_group_id), source_group_id
                                         ROWS UNBOUNDED PRECEDING) AS running
        FROM source_product_records) numbered) grouped
    WHERE group_end <= {{limit}}) TO STDOUT
"""
SEARCHES: list[dict[str, Any]] = [
    {"q": "dog bed"},
    {"q": "necklace"},
    {"q": "throw pillow"},
    {"q": "stainless steel"},
    {"q": "chrismas ornament"},  # A deliberate typing mistake.
    {"q": "ring", "in_stock": True, "sort": "price_asc"},
    {"q": "toy", "department": ["Pets"]},
    {"q": "lamp", "min_price": 20, "max_price": 80},
    {"q": "", "department": ["Electronics"], "in_stock": True},
    {"q": "", "brand": ["HomeRoots"], "sort": "price_desc"},
]


def timed(action: Callable[[], Any]) -> tuple[float, Any]:
    start = time.perf_counter()
    result = action()
    return round(time.perf_counter() - start, 4), result


def add_crawl(engine: Engine) -> int:
    """Mark every copied record as seen by a new crawl, as a repeat crawl would."""
    with Session(engine) as session, session.begin():
        source = session.get(Source, 1)
        run = SyncRun(source_id=source.id, kind="listing_crawl", status="succeeded", scope={})
        session.add(run)
        session.flush()
        session.execute(text("UPDATE source_product_records SET last_run_id = :id"), {"id": run.id})
        return run.id


def copy_records(catalog: Engine, engine: Engine, limit: int) -> None:
    with Session(engine) as session, session.begin():
        session.add(Source(id=1, code="benchmark", name="Benchmark", kind="website"))
        session.flush()
        session.add(SyncRun(source_id=1, kind="listing_crawl", status="succeeded", scope={}))
    with catalog.connect() as source, engine.begin() as target:
        reader = source.connection.driver_connection.cursor()
        writer = target.connection.driver_connection.cursor()
        writer.execute("ALTER TABLE source_product_records ALTER source_id SET DEFAULT 1")
        writer.execute("ALTER TABLE source_product_records ALTER last_run_id SET DEFAULT 1")
        with (
            reader.copy(PICK.format(limit=limit)) as rows,
            writer.copy(f"COPY source_product_records ({COLUMNS}) FROM STDIN") as out,
        ):
            for block in rows:
                out.write(block)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM ANALYZE"))


def search_times(client: TypesenseClient) -> dict[str, float]:
    times = []
    for turn in range(11):
        for query in SEARCHES:
            seconds, _ = timed(lambda q=query: search_catalog(client, SearchQuery(**q), ALIAS))
            if turn:  # The first turn only warms up.
                times.append(seconds * 1000)
    return {
        "search_median_ms": round(statistics.median(times)),
        "search_p95_ms": round(statistics.quantiles(times, n=20)[-1]),
        "search_slowest_ms": round(max(times)),
    }


def measure(catalog: Engine, engine: Engine, client: TypesenseClient, limit: int) -> dict[str, Any]:
    copy_records(catalog, engine, limit)
    first_seconds, first = timed(lambda: import_crawl(engine, add_crawl(engine)))
    again_seconds, again = timed(lambda: import_crawl(engine, add_crawl(engine)))
    if again["products_created"] or again["variants_updated"] or again["changes_recorded"]:
        raise RuntimeError(f"The repeated import changed something: {again}")
    with Session(engine) as session, session.begin():
        duplicate_seconds, _ = timed(lambda: find_candidates(session))
    index_seconds, index = timed(lambda: CatalogIndex(engine, client, ALIAS).rebuild())
    with Session(engine) as session:
        overview(session)
        overview_seconds, _ = timed(lambda: overview(session))
        size = session.scalar(text("SELECT pg_database_size(current_database())"))
    variants = first["variants_created"]
    if index["indexed"] != variants:
        raise RuntimeError(f"Indexed {index['indexed']} of {variants}")
    return {
        "variants": variants,
        "products": first["products_created"],
        "first_import_s": round(first_seconds, 1),
        "repeat_import_s": round(again_seconds, 1),
        "duplicates_s": round(duplicate_seconds, 1),
        "index_s": round(index_seconds, 1),
        **search_times(client),
        "overview_ms": round(overview_seconds * 1000),
        "database_mb": round(size / 1_000_000),
    }


def drop_index(client: TypesenseClient) -> None:
    for collection in client.request("GET", "/collections"):
        if collection["name"].startswith(f"{ALIAS}_"):
            client.request("DELETE", f"/collections/{collection['name']}")
    try:
        client.request("DELETE", f"/aliases/{ALIAS}")
    except SearchError as error:
        if error.status != 404:
            raise


def main() -> None:
    settings = get_settings()
    catalog = create_engine(settings.database_url)
    admin = create_engine(settings.database_url, isolation_level="AUTOCOMMIT")
    url = settings.database_url.set(database=DATABASE)
    config = Config(Path(__file__).parents[1] / "alembic.ini")
    config.attributes["url"] = url
    client = TypesenseClient()
    for limit in [int(size) for size in sys.argv[1:]] or SIZES:
        # The largest size takes everything, because the scope slightly exceeds its target.
        limit = 1_000_000 if limit == SIZES[-1] else limit
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))
            connection.execute(text(f"CREATE DATABASE {DATABASE}"))
        engine = create_engine(url)
        try:
            command.upgrade(config, "head")
            print(json.dumps(measure(catalog, engine, client, limit)), flush=True)
        finally:
            engine.dispose()
            with admin.connect() as connection:
                connection.execute(text(f"DROP DATABASE {DATABASE} WITH (FORCE)"))
            drop_index(client)


if __name__ == "__main__":
    main()
