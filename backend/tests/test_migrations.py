from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect

REQUIRED_TABLES = {
    "sources",
    "source_categories",
    "products",
    "product_variants",
    "brands",
    "categories",
    "product_identifiers",
    "source_product_records",
    "sync_runs",
    "crawl_queue",
    "crawl_errors",
    "failed_records",
    "product_history",
    "duplicate_candidates",
    "duplicate_reviews",
    "pricing_rules",
    "bigcommerce_product_mappings",
}


def tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def test_migrations_run_up_and_down(engine: Engine, alembic_config: Config) -> None:
    assert tables(engine) == REQUIRED_TABLES
    command.downgrade(alembic_config, "base")
    assert tables(engine) == set()
    command.upgrade(alembic_config, "head")
    assert tables(engine) == REQUIRED_TABLES


def test_migrations_match_models(engine: Engine, alembic_config: Config) -> None:
    command.check(alembic_config)


def test_migrations_add_no_rows(engine: Engine) -> None:
    with engine.connect() as connection:
        for table in REQUIRED_TABLES:
            assert connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar() == 0
