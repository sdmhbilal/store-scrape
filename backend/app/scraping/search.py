from typing import Any, Literal, TypedDict

from app.scraping.errors import ParserError
from app.scraping.http import PoliteClient
from app.scraping.parsers.listing import ListingPage, parse_listing
from app.scraping.parsers.search_config import SearchConfig, parse_script_url, parse_search_config

BASE_URL = "https://topdawg.com"
CATALOG_URL = f"{BASE_URL}/dropshipping-products"
MAX_FACET_VALUES = 200  # The limit the site itself uses.
GROUP_LIMIT = 99  # Typesense's maximum.


class Filter(TypedDict):
    field: str
    op: Literal["in", "not_in"]
    values: list[str]


def can_quote(value: str) -> bool:
    """Typesense quotes values with backticks and has no way to escape one."""
    return bool(value) and "`" not in value


def filter_text(filters: list[Filter]) -> str:
    """Build the same filter syntax that the catalog page sends."""
    parts = []
    for item in filters:
        if not all(can_quote(value) for value in item["values"]):
            raise ValueError("filter value cannot be quoted")
        values = ",".join(f"`{value}`" for value in item["values"])
        parts.append(f"{item['field']}:{'=' if item['op'] == 'in' else '!='}[{values}]")
    return " && ".join(parts)


class CatalogSearch:
    def __init__(self, client: PoliteClient, config: SearchConfig) -> None:
        self._client = client
        self._config = config

    @classmethod
    def connect(cls, client: PoliteClient) -> "CatalogSearch":
        """Read the search settings from the live page. They are kept in memory only."""
        client.load_robots(BASE_URL)
        script_url = parse_script_url(client.get(CATALOG_URL).text, BASE_URL)
        config = parse_search_config(client.get(script_url).text)
        client.allowed_hosts.add(config.host)
        return cls(client, config)

    def count(self, filters: list[Filter], facet: str | None = None) -> ListingPage:
        """The number of matching records, optionally broken down by one field."""
        extra = {"facet_by": facet, "max_facet_values": MAX_FACET_VALUES} if facet else {}
        return self._search(filters, per_page=0, page=1, **extra)

    def page(self, filters: list[Filter], page: int, per_page: int) -> ListingPage:
        return self._search(filters, page=page, per_page=per_page)

    def group_page(self, filters: list[Filter], page: int, per_page: int) -> ListingPage:
        """A page of whole product groups. `found` counts groups, not records."""
        return self._search(
            filters, page=page, per_page=per_page, group_by="group_id", group_limit=GROUP_LIMIT
        )

    def _search(self, filters: list[Filter], **params: Any) -> ListingPage:
        search = {"collection": "products", "q": "*", "filter_by": filter_text(filters)} | params
        response = self._client.post_json(
            f"https://{self._config.host}/multi_search",
            {"searches": [search]},
            {"X-TYPESENSE-API-KEY": self._config.api_key.get_secret_value()},
        )
        try:
            payload = response.json()
        except ValueError as error:
            raise ParserError("Search response is not JSON") from error
        return parse_listing(payload)
