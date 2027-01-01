from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, StringConstraints

from app.scraping.coverage import CoverageReport


class NamedCount(BaseModel):
    name: str
    products: int


class RunSummary(BaseModel):
    id: int
    kind: str
    # "interrupted" means the run is marked as running, but no process is working on it.
    status: Literal["running", "interrupted", "succeeded", "failed", "halted"]
    is_complete: bool
    started_at: datetime
    finished_at: datetime | None
    seconds: float | None
    counters: dict[str, int]
    detail: str | None


class RunDetail(BaseModel):
    run: RunSummary
    coverage: CoverageReport | None
    retried_requests: int
    errors: list["CrawlErrorRow"]


class CrawlErrorRow(BaseModel):
    id: int
    run_id: int
    http_status: int | None
    error_type: str
    message: str
    occurred_at: datetime


class QueueStatus(BaseModel):
    queued: int
    active: int
    completed: int
    failed: int
    retried: int


class ChangeCounts(BaseModel):
    price: int
    stock: int
    content: int
    discontinued: int
    returned: int
    new_variants: int


class PublishingStatus(BaseModel):
    created: int
    synced: int
    failed: int
    pending: int


class Overview(BaseModel):
    products: int
    active_products: int
    variants: int
    in_stock_variants: int
    variants_with_selling_price: int
    brands: int
    departments: list[NamedCount]
    top_brands: list[NamedCount]
    pending_duplicates: int
    open_failed_records: int
    last_crawl: RunSummary | None
    last_import: RunSummary | None
    last_index: RunSummary | None
    coverage: CoverageReport | None
    queue: QueueStatus
    job_running: bool
    changes: ChangeCounts
    publishing: PublishingStatus


class Change(BaseModel):
    id: int
    product_id: int
    variant_id: int | None
    run_id: int
    title: str
    sku: str | None
    field: str
    old_value: str | None
    new_value: str | None
    changed_at: datetime


class ChangePage(BaseModel):
    total: int
    changes: list[Change]


class DuplicateSide(BaseModel):
    variant_id: int
    title: str
    sku: str | None
    upc: str | None
    brand: str | None
    color: str | None
    wholesale_price: float
    image_url: str | None
    source_url: str | None


class DuplicatePair(BaseModel):
    id: int
    rule: str
    score: float | None
    status: str
    a: DuplicateSide
    b: DuplicateSide


class DuplicatePage(BaseModel):
    total: int
    counts: dict[str, int]
    pairs: list[DuplicatePair]


class ReviewRequest(BaseModel):
    decision: Literal["confirmed", "rejected"]
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class FailedRecordRow(BaseModel):
    id: int
    run_id: int
    source_record_id: str | None
    stage: str
    reasons: list[Any]
    created_at: datetime


class Problems(BaseModel):
    failed_records_total: int
    failed_records: list[FailedRecordRow]
    crawl_errors_total: int
    crawl_errors: list[CrawlErrorRow]


class SourceStatus(BaseModel):
    code: str
    name: str
    kind: str
    permission_status: str
    live_scraping: bool
    records: int
    last_crawl: RunSummary | None
    last_import: RunSummary | None
    last_export_date: datetime | None
