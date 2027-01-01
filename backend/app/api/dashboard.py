from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_session
from app.pipeline.duplicates import review
from app.schemas import dashboard as schema
from app.services import dashboard as service

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])
SessionDep = Annotated[Session, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=10_000_000)]


@router.get("/overview")
def overview(session: SessionDep) -> schema.Overview:
    return service.overview(session)


@router.get("/runs")
def runs(session: SessionDep, limit: Limit = 50) -> list[schema.RunSummary]:
    return service.list_runs(session, limit)


@router.get("/runs/{run_id}")
def run(session: SessionDep, run_id: int) -> schema.RunDetail:
    detail = service.run_detail(session, run_id)
    if detail is None:
        raise HTTPException(404, "Run not found")
    return detail


@router.get("/changes")
def changes(
    session: SessionDep,
    kind: service.ChangeKind | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schema.ChangePage:
    return service.list_changes(session, kind, limit, offset)


@router.get("/duplicates")
def duplicates(
    session: SessionDep,
    status: Literal["pending", "confirmed", "rejected"] = "pending",
    rule: Literal["gtin", "brand_mpn", "sku", "title"] | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> schema.DuplicatePage:
    return service.list_duplicates(session, status, rule, limit, offset)


@router.post("/duplicates/{candidate_id}/review", status_code=204)
def review_duplicate(session: SessionDep, candidate_id: int, body: schema.ReviewRequest) -> None:
    if get_settings().read_only:
        raise HTTPException(403, "This copy is read-only")
    try:
        review(session, candidate_id, body.decision, body.reviewer, body.note)
    except ValueError as error:
        raise HTTPException(404, "Duplicate pair not found") from error
    session.commit()


@router.get("/problems")
def problems(session: SessionDep, limit: Limit = 50) -> schema.Problems:
    return service.problems(session, limit)


@router.get("/sources")
def sources(session: SessionDep) -> list[schema.SourceStatus]:
    return service.list_sources(session, get_settings().topdawg_live_scraping)
