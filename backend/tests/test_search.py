"""Search against the local Typesense, in a separate test index. Records are test doubles."""

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.api.routes import get_search_client
from app.main import app
from app.pipeline.importer import import_crawl
from app.pipeline.normalize import clean_color
from app.schemas.search import SearchQuery, SearchResults
from app.search import index as index_module
from app.search import query as query_module
from app.search.client import SearchError, TypesenseClient
from app.search.index import CatalogIndex
from app.search.query import build_filter, search_catalog
from tests.test_import import crawl, item
from tests.test_processing import price

ALIAS = "test_variants"


@pytest.fixture
def client() -> Iterator[TypesenseClient]:
    client = TypesenseClient()

    def clean() -> None:
        for collection in client.request("GET", "/collections"):
            if collection["name"].startswith(f"{ALIAS}_"):
                client.request("DELETE", f"/collections/{collection['name']}")
        if any(a["name"] == ALIAS for a in client.request("GET", "/aliases")["aliases"]):
            client.request("DELETE", f"/aliases/{ALIAS}")

    clean()
    yield client
    clean()


@pytest.fixture
def index(db: Engine, client: TypesenseClient) -> CatalogIndex:
    return CatalogIndex(db, client, ALIAS)


@pytest.fixture
def find(client: TypesenseClient) -> Callable[..., SearchResults]:
    return lambda **query: search_catalog(client, SearchQuery(**query), ALIAS)


def titles(results: SearchResults) -> list[str]:
    return [hit.title for hit in results.results]


DOCUMENTS = [
    item(1, 1, title="Oval Dog Bed", brand="Acme", price=40, color="Red", upc="036000291452"),
    item(2, 1, title="Oval Dog Bed", brand="Acme", price=50, color="Blue", quantity=False),
    item(3, title="Cat Tower", brand="Purr & Co", price=20, sku="77-ABC-9", gender="Unisex"),
    item(4, title="Steel Lamp", department="Home, Garden", section="Lights", price=9.99),
    item(5, title="Dog Pin", description="Wear it to bed", price=2, quantity=False),
]


@pytest.fixture
def filled(db: Engine, index: CatalogIndex) -> CatalogIndex:
    import_crawl(db, crawl(db, *DOCUMENTS))
    assert index.rebuild() == {"mode": "rebuild", "indexed": 5, "removed": 0}
    return index


@pytest.mark.usefixtures("filled")
class TestSearching:
    def test_variants_are_grouped_by_product(self, find: Callable) -> None:
        results = find()
        assert (results.products_found, results.variants_found) == (4, 5)
        bed = next(hit for hit in find(q="bed").results if hit.title == "Oval Dog Bed")
        assert bed.matching_variants == 2

    def test_words_and_typos(self, find: Callable) -> None:
        assert titles(find(q="dog bed")) == ["Oval Dog Bed"]
        assert titles(find(q="towr")) == ["Cat Tower"]
        assert titles(find(q="purr")) == ["Cat Tower"]
        assert titles(find(q="zebra")) == []

    def test_descriptions_are_searched_only_on_request(self, find: Callable) -> None:
        assert "Dog Pin" not in titles(find(q="dog bed"))
        assert "Dog Pin" in titles(find(q="dog bed", in_descriptions=True))

    @pytest.mark.parametrize("code", ["77-ABC-9", "ABC-9", "abc-9"])
    def test_sku_with_or_without_prefix(self, find: Callable, code: str) -> None:
        assert titles(find(q=code)) == ["Cat Tower"]

    @pytest.mark.parametrize("code", ["036000291452", "36000291452", "00036000291452"])
    def test_upc_in_any_length(self, find: Callable, code: str) -> None:
        assert titles(find(q=code)) == ["Oval Dog Bed"]

    def test_a_wrong_digit_finds_nothing(self, find: Callable) -> None:
        assert titles(find(q="036000291453")) == []

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ({"brand": ["Purr & Co"]}, {"Cat Tower"}),
            ({"brand": ["Purr & Co", "Acme"]}, {"Cat Tower", "Oval Dog Bed"}),
            ({"department": ["Home, Garden"]}, {"Steel Lamp"}),
            ({"department": ["Pets"], "in_stock": True}, {"Cat Tower", "Oval Dog Bed"}),
            ({"in_stock": False}, {"Oval Dog Bed", "Dog Pin"}),
            ({"color": ["Blue"]}, {"Oval Dog Bed"}),
            ({"gender": ["Unisex"]}, {"Cat Tower"}),
            ({"sku": "77-ABC-9"}, {"Cat Tower"}),
            ({"upc": "036000291452"}, {"Oval Dog Bed"}),
            ({"min_price": 9.99, "max_price": 20}, {"Steel Lamp", "Cat Tower"}),
            ({"price": "msrp", "min_price": 4}, set()),
            ({"price": "selling", "min_price": 0}, set()),  # No selling prices exist yet.
        ],
    )
    def test_filters(self, find: Callable, query: dict[str, Any], expected: set[str]) -> None:
        assert set(titles(find(**query))) == expected

    def test_sorting_and_pages(self, find: Callable) -> None:
        by_price = ["Dog Pin", "Steel Lamp", "Cat Tower", "Oval Dog Bed"]
        assert titles(find(sort="price_asc")) == by_price
        assert titles(find(sort="price_desc")) == by_price[::-1]
        assert titles(find(sort="price_asc", per_page=3, page=2)) == ["Oval Dog Bed"]

    def test_facets_count_products(self, find: Callable) -> None:
        facets = find().facets
        assert {f.value: f.products for f in facets["department"]} == {"Pets": 3, "Home, Garden": 1}
        assert "product_id" not in facets

    def test_missing_values_are_not_invented(self, find: Callable) -> None:
        lamp = find(q="lamp").results[0]
        assert (lamp.upc, lamp.selling_price, lamp.image_url) == (None, None, None)


# Keeping the index up to date


def test_update_follows_the_catalog(db: Engine, filled: CatalogIndex, find: Callable) -> None:
    changed = [DOCUMENTS[0] | {"price": 45}, *DOCUMENTS[1:], item(6, title="New Kite")]
    import_crawl(db, crawl(db, *changed))
    price(db, Pets="2")
    with db.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE product_variants SET status='discontinued', updated_at=now()"
            " WHERE source_product_id='3'"
        )
    assert filled.update()["removed"] == 1
    assert find(q="oval", color=["Red"]).results[0].wholesale_price == 45
    assert find(q="oval", color=["Red"]).results[0].selling_price == 90
    assert titles(find(q="kite")) == ["New Kite"]
    assert titles(find(q="tower")) == []


def test_update_sends_only_recent_changes(db: Engine, filled: CatalogIndex) -> None:
    with db.begin() as connection:
        for table in ("products", "product_variants"):
            connection.exec_driver_sql(
                f"UPDATE {table} SET updated_at = now() - interval '2 days',"
                " first_seen_at = now() - interval '2 days'"
            )
        connection.exec_driver_sql(
            "UPDATE product_variants SET updated_at = now() WHERE source_product_id = '4'"
        )
    assert filled.update()["indexed"] == 1


def test_update_needs_a_first_build(index: CatalogIndex) -> None:
    with pytest.raises(SearchError, match="rebuild first"):
        index.update()


def test_failed_rebuild_keeps_the_old_index(
    filled: CatalogIndex,
    find: Callable,
    client: TypesenseClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(index_module, "to_document", lambda row: {"id": str(row.id)})
    with pytest.raises(SearchError, match="rejected"):
        filled.rebuild()
    assert find().variants_found == 5
    names = [c["name"] for c in client.request("GET", "/collections")]
    assert len([n for n in names if n.startswith(f"{ALIAS}_")]) == 1


def test_rebuild_removes_only_its_own_old_index(
    filled: CatalogIndex, client: TypesenseClient
) -> None:
    before = {c["name"] for c in client.request("GET", "/collections")}
    filled.rebuild()
    after = {c["name"] for c in client.request("GET", "/collections")}
    assert len(before - after) == len(after - before) == 1
    assert all(name.startswith(f"{ALIAS}_") for name in before - after)


# Request handling


def test_filter_values_cannot_change_the_filter() -> None:
    with pytest.raises(ValueError, match="backticks"):
        SearchQuery(brand=["x`] || in_stock:=[true"])
    text = build_filter(SearchQuery(brand=["A] && b:=[c"], max_price=5))
    assert text == "brand:=[`A] && b:=[c`] && wholesale_price:<=5.000000"


def test_barcodes_are_not_colors() -> None:
    assert clean_color("194030763018") is None
    assert clean_color(" Navy  Blue ") == "Navy Blue"
    assert clean_color("10") == "10"


@pytest.fixture
def api(client: TypesenseClient) -> Iterator[TestClient]:
    app.dependency_overrides[get_search_client] = lambda: client
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_search_api(api: TestClient, filled: CatalogIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(query_module, "ALIAS", ALIAS)
    monkeypatch.setattr(query_module.search_catalog, "__defaults__", (ALIAS,))
    response = api.get("/api/v1/products/search?q=dog&brand=Acme&brand=Other&max_price=45")
    assert response.status_code == 200
    body = response.json()
    assert (body["products_found"], body["results"][0]["title"]) == (1, "Oval Dog Bed")


@pytest.mark.parametrize(
    "query",
    ["per_page=500", "page=0", "min_price=-1", "min_price=9&max_price=2", "sort=x", "colour=red"]
    + ["brand=a%60b", "min_price=nan"],
)
def test_bad_requests_are_refused(api: TestClient, query: str) -> None:
    assert api.get(f"/api/v1/products/search?{query}").status_code == 422


def test_outage_gives_503_without_details() -> None:
    down = TypesenseClient()
    down._http = httpx.Client(base_url="http://127.0.0.1:1")
    app.dependency_overrides[get_search_client] = lambda: down
    try:
        response = TestClient(app).get("/api/v1/products/search?q=dog")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json() == {"detail": "Search is unavailable"}
