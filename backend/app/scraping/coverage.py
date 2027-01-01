from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import SourceProductRecord, SyncRun
from app.scraping import queue
from app.scraping.scope import Scope

TOLERANCE = 0.005  # The catalog can change while a run is in progress.


class SliceCoverage(BaseModel):
    name: str
    partial: bool
    reported: int | None
    collected: int
    complete: bool


class CoverageReport(BaseModel):
    """Coverage of the chosen scope. It says nothing about the rest of the catalog."""

    run_id: int
    status: str
    complete: bool
    collected: int
    slices: list[SliceCoverage]
    requests: dict[str, int]
    counters: dict[str, int]


def collected(session: Session, run_id: int, field: str | None = None, value: str = "") -> int:
    query = select(func.count()).where(SourceProductRecord.last_run_id == run_id)
    if field:
        query = query.where(SourceProductRecord.raw[field].astext == value)
    return session.scalar(query) or 0


def build_report(session: Session, run: SyncRun) -> CoverageReport:
    requests = queue.counts(session, run.id)
    finished = requests["queued"] == requests["leased"] == requests["failed"] == 0
    reported = run.counters.get("reported", {})
    # Later crawls move the "last seen" marks, so a finished run uses its saved counts.
    saved = run.counters.get("collected")
    slices = []
    for item in Scope.model_validate(run.scope).slices:
        expected = reported.get(item.name)
        actual = (
            saved["slices"].get(item.name, 0)
            if saved
            else collected(session, run.id, item.field, item.value)
        )
        slices.append(
            SliceCoverage(
                name=item.name,
                partial=item.partial,
                reported=expected,
                collected=actual,
                complete=not item.partial
                and finished
                and bool(expected)
                and abs(expected - actual) <= expected * TOLERANCE,
            )
        )
    full = [s for s in slices if not s.partial]
    return CoverageReport(
        run_id=run.id,
        status=run.status,
        complete=bool(full) and all(s.complete for s in full),
        collected=saved["total"] if saved else collected(session, run.id),
        slices=slices,
        requests=requests,
        counters={k: v for k, v in run.counters.items() if isinstance(v, int)},
    )
