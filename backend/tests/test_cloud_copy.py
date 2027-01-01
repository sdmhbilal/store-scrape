"""The online demo: a sample is copied unchanged, and nothing can be edited there."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, text

from app.core.config import get_settings
from app.main import app
from app.pipeline.importer import import_crawl
from app.tasks.cloud_copy import copy_sample
from tests.test_import import crawl, item


@pytest.fixture
def demo(test_url: URL, alembic_config: Config) -> Iterator[Engine]:
    url = test_url.set(database=f"{test_url.database}_demo")
    admin = create_engine(test_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    config = Config(alembic_config.config_file_name)
    config.attributes["url"] = url
    command.upgrade(config, "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE "{url.database}" WITH (FORCE)'))
    admin.dispose()


def rows(engine: Engine, table: str) -> list[tuple[object, ...]]:
    with engine.connect() as connection:
        return [tuple(r) for r in connection.execute(text(f"SELECT * FROM {table} ORDER BY id"))]


def test_a_sample_is_copied_unchanged_and_can_be_replaced(db: Engine, demo: Engine) -> None:
    import_crawl(db, crawl(db, *(item(n) for n in range(1, 6))))
    before = rows(db, "products")
    for size in (3, 2):
        assert copy_sample(db, demo, size)["products"] == size
        for table in ("products", "product_variants", "source_product_records"):
            copied = rows(demo, table)
            assert copied and set(map(repr, copied)) <= set(map(repr, rows(db, table)))
    assert rows(db, "products") == before


def test_the_catalog_never_overwrites_itself(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1)))
    with pytest.raises(ValueError, match="own database"):
        copy_sample(db, db)
    assert len(rows(db, "products")) == 1


def test_a_read_only_copy_refuses_decisions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "read_only", True)
    response = TestClient(app).post(
        "/api/v1/dashboard/duplicates/1/review",
        json={"decision": "confirmed", "reviewer": "Test"},
    )
    assert response.status_code == 403
