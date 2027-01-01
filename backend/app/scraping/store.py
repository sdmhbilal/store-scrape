from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import FailedRecord, SourceProductRecord
from app.scraping.parsers.listing import ListingPage

Record = SourceProductRecord


def store_page(session: Session, source_id: int, run_id: int, page: ListingPage) -> dict[str, int]:
    """Save source records unchanged and log unreadable ones. Returns what happened."""
    records = {record.source_record_id: record for record in page.records}
    known: dict[str, Any] = {
        row.source_record_id: row
        for row in session.execute(
            select(Record.source_record_id, Record.content_hash, Record.last_run_id).where(
                Record.source_id == source_id, Record.source_record_id.in_(records)
            )
        )
    }
    if records:
        statement = insert(Record).values(
            [
                {
                    "source_id": source_id,
                    "source_record_id": record.source_record_id,
                    "source_group_id": record.source_group_id,
                    "raw": record.raw,
                    "content_hash": record.content_hash,
                    "source_url": record.source_url,
                    "parser_version": record.parser_version,
                    "last_run_id": run_id,
                }
                for record in records.values()
            ]
        )
        new = statement.excluded
        # An unchanged record keeps its stored JSON; only the "seen" columns move.
        changed = Record.content_hash != new.content_hash
        updates: dict[str, Any] = {
            name: case((changed, new[name]), else_=getattr(Record, name))
            for name in ("source_group_id", "raw", "content_hash", "source_url", "parser_version")
        }
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[Record.source_id, Record.source_record_id],
                set_=updates | {"last_run_id": new.last_run_id, "last_seen_at": func.now()},
            )
        )
    session.add_all(
        FailedRecord(
            run_id=run_id,
            source_record_id=rejected.source_record_id,
            stage="extraction",
            reasons=rejected.reasons,
            raw=rejected.raw,
        )
        for rejected in page.rejected
    )
    return {
        "new": len(records.keys() - known.keys()),
        "changed": sum(known[k].content_hash != records[k].content_hash for k in known),
        "duplicates": len(page.records)
        - len(records)
        + sum(row.last_run_id == run_id for row in known.values()),
        "rejected": len(page.rejected),
    }
