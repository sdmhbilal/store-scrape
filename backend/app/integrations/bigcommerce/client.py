"""Access to one BigCommerce store.

`StoreReader` has no way to write, so a dry run cannot change a store. `StoreWriter` can
create and update, and has no way to delete.
"""

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx
from pydantic import BaseModel

from app.core.config import get_settings

ATTEMPTS = 5
MAX_WAIT = 60.0
VARIANT_BATCH = 50
# Products sent at the same time. Requests stop while this many are left in the quota, so
# that the ones already on their way still fit.
WORKERS = 6


class StoreError(Exception):
    pass


class Rejected(StoreError):
    """The store refused this one request. Others may still work."""


class StoreInfo(BaseModel):
    name: str
    domain: str
    status: str
    currency: str
    weight_units: str


class StoreReader:
    def __init__(
        self,
        store_hash: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not store_hash or not token:
            raise StoreError("Set BIGCOMMERCE_STORE_HASH and BIGCOMMERCE_ACCESS_TOKEN in .env")
        self.store_hash = store_hash
        self._sleep = sleep
        self._lock = threading.Lock()
        self._quota_returns_at = 0.0
        self._http = httpx.Client(
            base_url=f"https://api.bigcommerce.com/stores/{store_hash}/",
            headers={"X-Auth-Token": token, "Accept": "application/json"},
            timeout=httpx.Timeout(30, connect=10),
            follow_redirects=False,  # A redirect would carry the token to another address.
            transport=transport,
        )

    @classmethod
    def from_settings(cls) -> "StoreReader":
        settings = get_settings()
        return cls(
            settings.bigcommerce_store_hash, settings.bigcommerce_access_token.get_secret_value()
        )

    def _get(self, path: str, **params: Any) -> Any:
        problem = ""
        for attempt in range(ATTEMPTS):
            self._wait_for_quota()
            try:
                response = self._http.get(path, params=params)
            except httpx.TransportError as error:
                problem = f"BigCommerce cannot be reached ({type(error).__name__})"
                self._sleep(2.0**attempt)
                continue
            self._note_quota(response)
            if response.is_success:
                return response.json()
            problem = f"BigCommerce returned HTTP {response.status_code} for {path}"
            if response.status_code in (401, 403):
                raise StoreError(f"{problem}. Check the access token and its permissions")
            if response.status_code != 429 and response.status_code < 500:
                raise StoreError(problem)
            if response.status_code != 429:
                self._sleep(2.0**attempt)
        raise StoreError(f"{problem}, after {ATTEMPTS} attempts")

    @staticmethod
    def _reset_seconds(response: httpx.Response) -> float:
        value = response.headers.get("x-rate-limit-time-reset-ms", "")
        return min(int(value) / 1000, MAX_WAIT) if value.isdigit() else 5.0

    def _note_quota(self, response: httpx.Response) -> None:
        """Hold back every thread until the next window when the quota is nearly used up."""
        left = response.headers.get("x-rate-limit-requests-left", "")
        if response.status_code == 429 or (left.isdigit() and int(left) <= WORKERS):
            returns_at = time.monotonic() + self._reset_seconds(response)
            with self._lock:
                self._quota_returns_at = max(self._quota_returns_at, returns_at)

    def _wait_for_quota(self) -> None:
        with self._lock:
            seconds = self._quota_returns_at - time.monotonic()
        if seconds > 0:
            self._sleep(seconds)

    def _pages(self, path: str, **params: Any) -> Iterator[dict[str, Any]]:
        page = 1
        while True:
            body = self._get(path, limit=250, page=page, **params)
            yield from body["data"]
            if page >= body["meta"]["pagination"]["total_pages"]:
                return
            page += 1

    def categories(self) -> dict[int, tuple[int, str]]:
        """Each category's parent (0 at the top level) and name."""
        found = self._pages("v3/catalog/categories", include_fields="name,parent_id")
        return {c["id"]: (c["parent_id"], c["name"]) for c in found}

    def brands(self) -> set[str]:
        """Brand names, in lower case."""
        found = self._pages("v3/catalog/brands", include_fields="name")
        return {b["name"].lower() for b in found}

    def info(self) -> StoreInfo:
        return StoreInfo.model_validate(self._get("v2/store"))

    def product_names(self) -> dict[int, str]:
        return {
            p["id"]: p["name"] for p in self._pages("v3/catalog/products", include_fields="name")
        }

    def skus(self) -> dict[str, int]:
        """Each SKU in the store, in lower case, and the product that uses it."""
        variants = self._pages("v3/catalog/variants", include_fields="sku,product_id")
        return {v["sku"].lower(): v["product_id"] for v in variants if v.get("sku")}


class StoreWriter(StoreReader):
    def _send(self, method: str, path: str, body: Any) -> Any:
        """Send one change. Only a 429 is retried, because then nothing was done.

        After a timeout or a server error the change may have been made. Repeating it could
        create a product twice, so the next sync looks for it in the store instead.
        """
        for _ in range(ATTEMPTS):
            self._wait_for_quota()
            try:
                # The store downloads images before it answers, which can be slow.
                response = self._http.request(method, path, json=body, timeout=120)
            except httpx.TransportError as error:
                raise Rejected(f"No answer from BigCommerce ({type(error).__name__})") from error
            self._note_quota(response)
            if response.status_code == 429:
                continue
            if response.status_code in (401, 403):
                raise StoreError(
                    f"BigCommerce refused access with HTTP {response.status_code}. "
                    "Check the access token and its permissions"
                )
            if not response.is_success:
                raise Rejected(f"HTTP {response.status_code}: {response.text[:500]}")
            return response.json()["data"]
        raise StoreError(f"BigCommerce is still limiting requests after {ATTEMPTS} attempts")

    def create_category(self, name: str, parent_id: int) -> int:
        body = {"name": name, "parent_id": parent_id, "is_visible": False}
        return self._send("POST", "v3/catalog/categories", body)["id"]

    def create_brand(self, name: str) -> None:
        self._send("POST", "v3/catalog/brands", {"name": name})

    def create_product(self, body: dict[str, Any]) -> tuple[int, dict[str, int]]:
        """The new product's ID, and its variant IDs by SKU, in lower case."""
        created = self._send("POST", "v3/catalog/products", body)
        variants = created.get("variants") or []
        return created["id"], {v["sku"].lower(): v["id"] for v in variants if v.get("sku")}

    def custom_fields(self, product_id: int) -> dict[str, int]:
        """The IDs of the product's custom fields by name."""
        found = self._pages(f"v3/catalog/products/{product_id}/custom-fields")
        return {field["name"]: field["id"] for field in found}

    def update_product(self, product_id: int, body: dict[str, Any]) -> None:
        self._send("PUT", f"v3/catalog/products/{product_id}", body)

    def update_variants(self, variants: list[dict[str, Any]]) -> None:
        for start in range(0, len(variants), VARIANT_BATCH):
            self._send("PUT", "v3/catalog/variants", variants[start : start + VARIANT_BATCH])

    def product_variants(self, product_id: int) -> dict[str, int]:
        """The product's variant IDs by SKU, in lower case."""
        found = self._pages(f"v3/catalog/products/{product_id}/variants", include_fields="sku")
        return {v["sku"].lower(): v["id"] for v in found if v.get("sku")}
