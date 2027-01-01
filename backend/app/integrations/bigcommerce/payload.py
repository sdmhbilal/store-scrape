"""Turns a catalog product into the body BigCommerce expects. Missing facts are never filled in."""

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from typing import Any
from urllib.parse import quote

MAX_NAME = 250
MAX_VARIANTS = 600
PACK_SIZE = "Pack size"  # The theme shows a custom field with this name under the price.


@dataclass(frozen=True)
class Variant:
    id: int
    sku: str
    title: str
    color: str | None
    pack_of: str | None
    upc: str | None
    image_url: str | None
    wholesale_price: Decimal
    msrp: Decimal | None
    selling_price: Decimal | None
    map_status: str
    is_available: bool


@dataclass(frozen=True)
class CatalogProduct:
    id: int
    title: str
    description: str | None
    brand: str | None
    category: str | None
    variants: list[Variant]


def pack_size(variant: Variant) -> str | None:
    """How many pieces the price covers, in the supplier's words, or None for a single piece."""
    text = (variant.pack_of or "").strip()
    return text if any(int(number) > 1 for number in re.findall(r"\d+", text)) else None


def _style(variant: Variant) -> str:
    pack = pack_size(variant)
    return f"{variant.title} ({PACK_SIZE.lower()}: {pack})" if pack else variant.title


def find_options(variants: list[Variant]) -> list[dict[str, str]] | None:
    """The choices a shopper makes for each variant, or None if two variants look the same."""
    if len(variants) == 1:
        return [{}]
    choices = {
        "Color": [v.color for v in variants],
        PACK_SIZE: [v.pack_of for v in variants],
    }
    used = {
        name: values
        for name, values in choices.items()
        if all(values) and len({str(value).lower() for value in values}) > 1
    }
    same_pack = len({v.pack_of for v in variants}) == 1
    styles = [v.title if same_pack else _style(v) for v in variants]
    for candidate in (used, {"Style": styles}):
        options = [
            {name: str(values[i]) for name, values in candidate.items()}
            for i in range(len(variants))
        ]
        if len({tuple(v.lower() for v in option.values()) for option in options}) == len(variants):
            return options
    return None


def _upc(variant: Variant) -> str:
    """The catalog pads barcodes to 14 digits for matching. Stores expect 12, or 13 for EAN."""
    upc = variant.upc or ""
    while len(upc) > 12 and upc.startswith("0"):
        upc = upc[1:]
    return upc


def _prices(variant: Variant) -> dict[str, float | None]:
    price, msrp = variant.selling_price, variant.msrp
    return {
        "price": None if price is None else float(price),
        # Shown crossed out, so only useful when it is above the selling price.
        "retail_price": float(msrp) if msrp and price is not None and msrp > price else 0,
        "cost_price": float(variant.wholesale_price),
    }


def _web_address(url: str | None) -> str:
    """Some image addresses contain spaces, which BigCommerce refuses."""
    return quote(url or "", safe=":/?&=%#+,;@~!$'()*")


def build_payload(product: CatalogProduct, options: list[dict[str, str]]) -> dict[str, Any]:
    """Products start hidden. Categories are added as IDs when a live sync creates them."""
    variants = product.variants
    cheapest = min(variants, key=lambda v: (v.selling_price or 0, v.wholesale_price, v.id))
    available = any(v.is_available for v in variants)
    payload: dict[str, Any] = {
        "name": product.title,
        "type": "physical",
        "description": "<br>\n".join(escape(product.description or "").splitlines()),
        "weight": 0,  # Required by BigCommerce. TopDawg's listings do not give a weight.
        **_prices(cheapest),
        "brand_name": product.brand,
        "availability": "available" if available else "disabled",
        "inventory_tracking": "none",
        "is_visible": False,
    }
    # Packs that differ between variants are part of the choices instead.
    if len({v.pack_of for v in variants}) == 1 and (pack := pack_size(variants[0])):
        payload["custom_fields"] = [{"name": PACK_SIZE, "value": pack}]
    if len(variants) == 1:
        payload |= {"sku": variants[0].sku, "upc": _upc(variants[0])}
    else:
        payload["variants"] = [
            {
                "sku": variant.sku,
                "upc": _upc(variant),
                **_prices(variant),
                "image_url": _web_address(variant.image_url),
                "purchasing_disabled": not variant.is_available,
                "purchasing_disabled_message": "" if variant.is_available else "Out of stock",
                "option_values": [
                    {"option_display_name": name, "label": label} for name, label in option.items()
                ],
            }
            for variant, option in zip(variants, options, strict=True)
        ]
    images = list(dict.fromkeys(v.image_url for v in variants if v.image_url))
    if images:
        payload["images"] = [{"image_url": _web_address(images[0]), "is_thumbnail": True}]
    return payload


def payload_hash(payload: dict[str, Any], category: str | None) -> str:
    body = json.dumps([payload, category], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()
