from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import routes
from app.core.config import Settings
from app.core.db import get_session
from app.main import app


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_live(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_ready(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "typesense_is_healthy", lambda: True)
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": True, "typesense": True}


def test_not_ready_without_typesense(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "typesense_is_healthy", lambda: False)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["typesense"] is False


def test_not_ready_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "typesense_is_healthy", lambda: True)
    unreachable = create_engine("postgresql+psycopg://u:p@127.0.0.1:1/none")
    with Session(unreachable) as broken:
        app.dependency_overrides[get_session] = lambda: broken
        try:
            response = TestClient(app).get("/health/ready")
        finally:
            app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["database"] is False


def test_stats_are_zero_for_an_empty_catalog(client: TestClient) -> None:
    assert set(client.get("/api/v1/catalog/stats").json().values()) == {0}


def test_live_scraping_is_off_by_default() -> None:
    assert Settings.model_fields["topdawg_live_scraping"].default is False
