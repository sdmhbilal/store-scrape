"""Finds the public search settings that the catalog page gives every browser."""

import re
from dataclasses import dataclass
from urllib.parse import urljoin

from pydantic import SecretStr
from selectolax.lexbor import LexborHTMLParser

from app.scraping.errors import ParserError

SCRIPT = re.compile(r"/_next/static/chunks/pages/dropshipping-products-[0-9a-f]+\.js$")
CONFIG = re.compile(
    r'nearestNode:\{host:"(?P<host>[a-z0-9.-]+\.typesense\.net)".{0,800}?apiKey:"(?P<key>[^"]+)"',
    re.DOTALL,
)


@dataclass(frozen=True)
class SearchConfig:
    host: str
    api_key: SecretStr


def parse_script_url(html: str, base_url: str) -> str:
    for node in LexborHTMLParser(html).css("script[src]"):
        src = node.attributes.get("src") or ""
        if SCRIPT.search(src):
            return urljoin(base_url, src)
    raise ParserError("The catalog page no longer links the expected script")


def parse_search_config(script: str) -> SearchConfig:
    match = CONFIG.search(script)
    if not match:
        raise ParserError("Search settings were not found in the catalog script")
    return SearchConfig(host=match["host"], api_key=SecretStr(match["key"]))
