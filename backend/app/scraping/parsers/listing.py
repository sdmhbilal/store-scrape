"""Reads one search result from the catalog's listing service."""

from dataclasses import dataclass, field
from typing import Any

from app.scraping.errors import CrawlHalted, ParserError, RequestFailed, RetryableError
from app.scraping.records import RawRecord, RejectedRecord

PARSER_VERSION = "listing-1"
PRODUCT_URL = "https://topdawg.com/dropshipping-products/"
REQUIRED = ("id", "group_id", "title", "price", "sku", "department", "section", "category", "brand")


@dataclass
class ListingPage:
    found: int
    records: list[RawRecord] = field(default_factory=list)
    rejected: list[RejectedRecord] = field(default_factory=list)
    facets: dict[str, dict[str, int]] = field(default_factory=dict)
    # Groups with more variants than the response could hold.
    truncated_groups: list[str] = field(default_factory=list)


def parse_listing(payload: Any) -> ListingPage:
    try:
        result = payload["results"][0]
    except (KeyError, IndexError, TypeError) as error:
        raise ParserError("Search response has no results") from error
    if "error" in result:
        _raise_search_error(result)
    try:
        page = ListingPage(found=int(result["found"]))
        for facet in result.get("facet_counts", []):
            page.facets[facet["field_name"]] = {c["value"]: c["count"] for c in facet["counts"]}
        hits = list(result.get("hits", []))
        for group in result.get("grouped_hits", []):
            hits += group["hits"]
            if (group.get("found") or 0) > len(group["hits"]):
                page.truncated_groups.append(group["group_key"][0])
        documents = [hit["document"] for hit in hits]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise ParserError(f"Search response changed: {error!r}") from error

    for document in documents:
        missing = [key for key in REQUIRED if key not in document]
        empty = [
            key for key in ("id", "group_id", "title", "price") if document.get(key) in ("", None)
        ]
        if reasons := [f"missing key: {k}" for k in missing] + [
            f"empty value: {k}" for k in empty if k not in missing
        ]:
            source_id = document.get("id")
            page.rejected.append(
                RejectedRecord(
                    source_record_id=str(source_id) if source_id else None,
                    reasons=reasons,
                    raw=document,
                )
            )
            continue
        slug = document.get("slug")
        page.records.append(
            RawRecord(
                source_record_id=str(document["id"]),
                source_group_id=str(document["group_id"]),
                source_url=f"{PRODUCT_URL}{slug}" if slug else None,
                parser_version=PARSER_VERSION,
                raw=document,
            )
        )
    # A few bad records are a data problem. Mostly bad records mean the format changed.
    if len(page.rejected) * 2 > len(documents):
        raise ParserError(f"{len(page.rejected)} of {len(documents)} records are unreadable")
    return page


def _raise_search_error(result: dict[str, Any]) -> None:
    """Multi-search answers HTTP 200 and reports each search's error in the body."""
    code = result.get("code")
    message = f"Search error {code}: {str(result['error'])[:200]}"
    if code in (401, 403):
        raise CrawlHalted(message, code)
    if code == 429 or (isinstance(code, int) and code >= 500):
        raise RetryableError(message, code)
    raise RequestFailed(message, code)
