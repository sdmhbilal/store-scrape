"""Turns a search request into a Typesense query, and its answer into our response."""

from typing import Any

from app.schemas.search import FacetValue, ProductHit, SearchQuery, SearchResults
from app.search.client import SearchError, TypesenseClient
from app.search.index import ALIAS

LIST_FILTERS = {
    "brand": "brand",
    "department": "department",
    "section": "section",
    "category": "category",
    "color": "color",
    "size": "size",
    "gender": "gender",
    "age_group": "age_group",
    "marketplace": "marketplaces",
}
FACETS = ["department", "section", "category", "brand", "color", "gender", "age_group", "in_stock"]
# Field, weight and allowed typos. A code with one digit changed is a different product,
# so codes must match exactly.
SEARCHED = [
    ("codes", "10", "0"),
    ("title", "8", "2"),
    ("brand", "5", "1"),
    ("category", "3", "1"),
    ("color", "3", "1"),
]
PRICES = {"wholesale": "wholesale_price", "selling": "selling_price", "msrp": "msrp"}


def build_filter(query: SearchQuery) -> str:
    parts = []
    for name, field in LIST_FILTERS.items():
        if values := getattr(query, name):
            parts.append(f"{field}:=[{','.join(f'`{value}`' for value in values)}]")
    for name in ("sku", "upc", "mpn"):
        if value := getattr(query, name):
            parts.append(f"{name}:=`{value}`")
    if query.in_stock is not None:
        parts.append(f"in_stock:={str(query.in_stock).lower()}")
    price = PRICES[query.price]
    if query.min_price is not None:
        parts.append(f"{price}:>={query.min_price:f}")
    if query.max_price is not None:
        parts.append(f"{price}:<={query.max_price:f}")
    return " && ".join(parts)


def build_params(query: SearchQuery) -> dict[str, Any]:
    price = PRICES[query.price]
    sort = {
        "relevance": "_text_match:desc,in_stock:desc,added_at:desc",
        "price_asc": f"{price}(missing_values: last):asc,_text_match:desc",
        "price_desc": f"{price}(missing_values: last):desc,_text_match:desc",
        "newest": "added_at:desc,_text_match:desc",
    }[query.sort]
    fields = SEARCHED + ([("description", "1", "0")] if query.in_descriptions else [])
    return {
        "q": query.q.strip() or "*",
        "query_by": ",".join(name for name, _, _ in fields),
        "query_by_weights": ",".join(weight for _, weight, _ in fields),
        "num_typos": ",".join(typos for _, _, typos in fields),
        "filter_by": build_filter(query),
        "facet_by": ",".join([*FACETS, "product_id"]),
        "max_facet_values": 50,
        "group_by": "product_id",
        "group_limit": 1,
        "sort_by": sort,
        "page": query.page,
        "per_page": query.per_page,
        "exclude_fields": "description,codes",
        "highlight_fields": "none",
    }


def search_catalog(
    client: TypesenseClient, query: SearchQuery, alias: str = ALIAS
) -> SearchResults:
    answer = client.request(
        "POST",
        "/multi_search",
        json={"searches": [{"collection": alias} | build_params(query)]},
    )["results"][0]
    if "error" in answer:
        raise SearchError(answer["error"], answer.get("code"))
    results = []
    for group in answer["grouped_hits"]:
        document = group["hits"][0]["document"]
        results.append(
            ProductHit(
                **{k: v for k, v in document.items() if k in ProductHit.model_fields},
                variant_id=document["id"],
                matching_variants=group.get("found") or len(group["hits"]),
            )
        )
    facets = {facet["field_name"]: facet for facet in answer["facet_counts"]}
    # Typesense only estimates `found` for large grouped results. This count is exact.
    products = facets.pop("product_id", None)
    return SearchResults(
        products_found=products["stats"]["total_values"] if products else answer["found"],
        variants_found=answer["found_docs"],
        page=query.page,
        per_page=query.per_page,
        results=results,
        facets={
            name: [FacetValue(value=c["value"], products=c["count"]) for c in facet["counts"]]
            for name, facet in facets.items()
        },
    )
