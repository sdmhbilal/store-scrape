from functools import lru_cache
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.schemas.search import SearchQuery, SearchResults
from app.schemas.status import CatalogStats, Liveness, Readiness
from app.search.client import SearchError, TypesenseClient, typesense_is_healthy
from app.search.query import search_catalog
from app.services.status import catalog_stats, database_is_healthy

router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]
log = structlog.get_logger()


@lru_cache
def get_search_client() -> TypesenseClient:
    return TypesenseClient()


@router.get("/health", tags=["health"])
def live() -> Liveness:
    return Liveness()


@router.get("/health/ready", tags=["health"])
def ready(session: SessionDep, response: Response) -> Readiness:
    database, typesense = database_is_healthy(session), typesense_is_healthy()
    is_ready = database and typesense
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(
        status="ready" if is_ready else "not_ready", database=database, typesense=typesense
    )


@router.get("/api/v1/catalog/stats", tags=["catalog"])
def stats(session: SessionDep) -> CatalogStats:
    return catalog_stats(session)


@router.get("/api/v1/products/search", tags=["catalog"])
def search(
    query: Annotated[SearchQuery, Query()],
    client: Annotated[TypesenseClient, Depends(get_search_client)],
) -> SearchResults:
    try:
        return search_catalog(client, query)
    except SearchError as error:
        # The details stay in the log. They can name internal hosts and collections.
        log.error("search_failed", error=str(error), status=error.status)
        raise HTTPException(503, "Search is unavailable") from error
