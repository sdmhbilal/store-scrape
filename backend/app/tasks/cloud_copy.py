"""Copies a sample of the real catalog to the demo database: python -m app.tasks.cloud_copy

The address comes from CLOUD_DATABASE_URL. Rows are copied unchanged and this catalog is only read.
Running it again replaces the sample.
"""

import argparse
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, make_url, text

from app.core.config import get_settings
from app.core.db import get_engine
from app.models import Base
from app.services.dashboard import job_is_running

PRODUCTS = 5000
# A database with more products than this is not a demo, so it is never replaced.
LARGEST_DEMO = 20_000

# Products in the store, some with changes and some possible duplicates come first, so that every
# page has something to show. The rest are spread evenly over the catalog.
CHOOSE = """
CREATE TEMP TABLE chosen ON COMMIT DROP AS
WITH small AS (
    SELECT product_id AS id FROM product_variants GROUP BY 1 HAVING count(*) <= 20
), pairs AS (
    SELECT va.product_id AS a, vb.product_id AS b
    FROM (SELECT *, row_number() OVER (PARTITION BY rule ORDER BY id) AS n
          FROM duplicate_candidates) c
    JOIN product_variants va ON va.id = c.variant_a_id
    JOIN product_variants vb ON vb.id = c.variant_b_id
    WHERE c.n <= 60 AND va.product_id IN (SELECT id FROM small)
      AND vb.product_id IN (SELECT id FROM small)
), ranked AS (
    SELECT product_id AS id, 0 AS rank FROM bigcommerce_product_mappings
    WHERE bc_product_id IS NOT NULL
    UNION ALL SELECT a, 1 FROM pairs UNION ALL SELECT b, 1 FROM pairs
    UNION ALL (SELECT product_id, 2 FROM product_history WHERE product_id IN (SELECT id FROM small)
               GROUP BY 1 ORDER BY max(id) DESC LIMIT 500)
    UNION ALL SELECT id, 3 FROM small
)
SELECT id FROM ranked GROUP BY id ORDER BY min(rank), md5(id::text) LIMIT :products
"""
VARIANTS = "(SELECT id FROM product_variants WHERE product_id IN (SELECT id FROM chosen))"
PAIRS = f"variant_a_id IN {VARIANTS} AND variant_b_id IN {VARIANTS}"
# Tables that are not listed here are copied whole. They are small.
ONLY = {
    "brands": "id IN (SELECT brand_id FROM products WHERE id IN (SELECT id FROM chosen))",
    "products": "id IN (SELECT id FROM chosen)",
    "product_variants": "product_id IN (SELECT id FROM chosen)",
    "product_identifiers": f"variant_id IN {VARIANTS}",
    "product_history": "product_id IN (SELECT id FROM chosen)",
    "source_product_records": f"variant_id IN {VARIANTS}",
    "bigcommerce_product_mappings": "product_id IN (SELECT id FROM chosen)",
    "duplicate_candidates": PAIRS,
    "duplicate_reviews": f"candidate_id IN (SELECT id FROM duplicate_candidates WHERE {PAIRS})",
}


def copy_sample(source: Engine, target: Engine, products: int = PRODUCTS) -> dict[str, int]:
    """Replace the target's rows in one transaction. The target must have the current schema."""
    copied = {}
    snapshot = source.connect().execution_options(isolation_level="REPEATABLE READ")
    with snapshot as read, read.begin(), target.begin() as write:
        if _identity(read) == _identity(write):
            raise ValueError("The demo database is this catalog's own database")
        if write.scalar(text("SELECT count(*) FROM products")) > LARGEST_DEMO:
            raise ValueError("The target holds a full catalog, so it was not replaced")
        read.execute(text(CHOOSE), {"products": products})
        tables = Base.metadata.sorted_tables
        write.execute(text(f"TRUNCATE {', '.join(t.name for t in tables)} CASCADE"))
        for table in tables:
            columns = ", ".join(f'"{column.name}"' for column in table.columns)
            where = ONLY.get(table.name, "true")
            with (
                read.connection.cursor() as reader,
                write.connection.cursor() as writer,
                reader.copy(
                    f"COPY (SELECT {columns} FROM {table.name} WHERE {where}) TO STDOUT"
                ) as rows,
                writer.copy(f"COPY {table.name} ({columns}) FROM STDIN") as sink,
            ):
                for block in rows:
                    sink.write(block)
            copied[table.name] = write.scalar(text(f"SELECT count(*) FROM {table.name}"))
            sequence = f"pg_get_serial_sequence('{table.name}', 'id')"
            following = f"(SELECT coalesce(max(id), 0) + 1 FROM {table.name})"
            write.execute(text(f"SELECT setval({sequence}, {following}, false)"))
    return copied


def _identity(connection: Connection) -> tuple[object, ...]:
    """Names one database, whatever address was used to reach it."""
    query = """SELECT current_database(), pg_postmaster_start_time(),
                      (SELECT oid FROM pg_database WHERE datname = current_database())"""
    return tuple(connection.execute(text(query)).one())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tasks.cloud_copy")
    parser.add_argument("--products", type=int, default=PRODUCTS)
    args = parser.parse_args(argv)
    address = get_settings().cloud_database_url.get_secret_value()
    if not address:
        print("Set CLOUD_DATABASE_URL in .env first", file=sys.stderr)
        return 1
    source = get_engine()
    with source.connect() as connection:
        if job_is_running(connection):
            print("A crawl or import is running. Try again when it has finished", file=sys.stderr)
            return 1
    url = make_url(address).set(drivername="postgresql+psycopg")
    config = Config("alembic.ini")
    config.attributes["url"] = url
    command.upgrade(config, "head")
    try:
        copied = copy_sample(source, create_engine(url), args.products)
    except ValueError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    for name, rows in copied.items():
        print(f"{name:32}{rows:>8,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
