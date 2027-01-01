import hashlib
import json
from typing import Any

from pydantic import BaseModel


def stable_hash(value: Any) -> str:
    """The same content gives the same hash, whatever the key order."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


class RawRecord(BaseModel):
    """One source record, unchanged. Every collection method produces this."""

    source_record_id: str
    source_group_id: str | None
    source_url: str | None
    parser_version: str
    raw: dict[str, Any]

    @property
    def content_hash(self) -> str:
        return stable_hash(self.raw)


class RejectedRecord(BaseModel):
    """A record that could not be read. It is logged, never dropped silently."""

    source_record_id: str | None
    reasons: list[str]
    raw: dict[str, Any]
