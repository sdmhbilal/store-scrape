"""A small Typesense client. Only the backend uses it, because it holds the admin key."""

import json
from collections.abc import Iterable
from typing import Any

import httpx

from app.core.config import get_settings


class SearchError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class TypesenseClient:
    def __init__(self) -> None:
        settings = get_settings()
        self._http = httpx.Client(
            base_url=settings.typesense_url,
            headers={"X-TYPESENSE-API-KEY": settings.typesense_api_key.get_secret_value()},
            timeout=httpx.Timeout(60, connect=3),
        )

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as error:
            raise SearchError("Typesense cannot be reached") from error
        if not response.is_success:
            raise SearchError(
                f"Typesense HTTP {response.status_code}: {response.text[:300]}",
                response.status_code,
            )
        return response.json()

    def upsert(self, collection: str, documents: Iterable[dict[str, Any]]) -> None:
        """Send one batch. Any rejected document stops the job with its reason."""
        lines = [json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in documents]
        if not lines:
            return
        try:
            response = self._http.post(
                f"/collections/{collection}/documents/import",
                params={"action": "upsert"},
                content="\n".join(lines).encode(),
            )
        except httpx.TransportError as error:
            raise SearchError("Typesense cannot be reached") from error
        if not response.is_success:
            raise SearchError(f"Import failed: {response.text[:300]}", response.status_code)
        # Typesense answers HTTP 200 even when single documents fail.
        results = [json.loads(line) for line in response.text.splitlines()]
        failed = [r for r in results if not r["success"]]
        if failed or len(results) != len(lines):
            reason = failed[0]["error"] if failed else "missing results"
            raise SearchError(f"{len(failed)} documents were rejected; first: {reason}")


def typesense_is_healthy() -> bool:
    try:
        response = httpx.get(f"{get_settings().typesense_url}/health", timeout=3)
        return response.is_success and response.json().get("ok") is True
    except (httpx.HTTPError, ValueError):
        return False
