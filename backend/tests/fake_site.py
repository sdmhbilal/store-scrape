"""An in-memory stand-in for the catalog site. Its records are test doubles."""

import json
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

FIXTURES = Path(__file__).parent / "fixtures"
SEARCH_HOST = "5rjkfxspinwlyh3ep.a2.typesense.net"


def document(number: int, group: int | None = None, **values: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "group_id": str(number if group is None else group),
        "title": f"Test double {number}",
        "price": 1.5,
        "sku": f"T-{number}",
        "department": "Pets",
        "section": "Treats",
        "category": "Chews",
        "brand": "A",
        "slug": f"test-double-{number}",
        **values,
    }


class FakeSite:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.documents = documents
        self.searches: list[dict[str, Any]] = []
        self.paths: list[str] = []
        self.robots = httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        # Called before each search is answered. It may return a response or raise.
        self.before_search: Callable[[int], httpx.Response | None] = lambda number: None

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.paths.append(path)
        if request.url.host == SEARCH_HOST:
            assert request.headers["x-typesense-api-key"] == "fake-key-for-tests"
            search = json.loads(request.content)["searches"][0]
            self.searches.append(search)
            override = self.before_search(len(self.searches))
            return override or httpx.Response(200, json={"results": [self.search(search)]})
        if path == "/robots.txt":
            return self.robots
        if path == "/dropshipping-products":
            return httpx.Response(200, html=(FIXTURES / "catalog_page.html").read_text())
        if path.startswith("/_next/static/chunks/pages/dropshipping-products-"):
            return httpx.Response(200, text=(FIXTURES / "catalog_script.js").read_text())
        return httpx.Response(404)

    def search(self, search: dict[str, Any]) -> dict[str, Any]:
        found = self.documents
        for part in search["filter_by"].split(" && "):
            field, op, values = re.fullmatch(r"(\w+):(!?=)\[(.*)\]", part).groups()
            wanted = re.findall(r"`([^`]*)`", values)
            found = [d for d in found if (d[field] in wanted) == (op == "=")]
        size, start = search["per_page"], (search["page"] - 1) * search["per_page"]
        assert size <= 250
        if "group_by" in search:
            groups: dict[str, list[dict[str, Any]]] = {}
            for item in found:
                groups.setdefault(item["group_id"], []).append(item)
            return {
                "found": len(groups),
                "grouped_hits": [
                    {
                        "group_key": [key],
                        "found": len(items),
                        "hits": [{"document": d} for d in items[: search["group_limit"]]],
                    }
                    for key, items in list(groups.items())[start : start + size]
                ],
            }
        result: dict[str, Any] = {
            "found": len(found),
            "hits": [{"document": d} for d in found[start : start + size]],
        }
        if field := search.get("facet_by"):
            counts = Counter(d[field] for d in found if d[field])
            top = counts.most_common(search["max_facet_values"])
            result["facet_counts"] = [
                {"field_name": field, "counts": [{"value": v, "count": n} for v, n in top]}
            ]
        return result
