from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api.dashboard import router as dashboard_router
from app.api.routes import router
from app.core.config import get_settings
from app.core.logging import configure_logging


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    log = structlog.get_logger()
    log.info("backend_started", live_scraping=settings.topdawg_live_scraping)
    yield
    log.info("backend_stopped")


app = FastAPI(title="Catalog API", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.include_router(dashboard_router)
