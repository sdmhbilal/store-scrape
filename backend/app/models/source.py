from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigId, CreatedAt, one_of


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint(
            one_of("permission_status", "unknown", "reported", "verified", "denied"),
            name="permission_status",
        ),
    )

    id: Mapped[BigId]
    code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    kind: Mapped[str]
    permission_status: Mapped[str] = mapped_column(server_default="unknown")
    is_enabled: Mapped[bool] = mapped_column(server_default="false")
    created_at: Mapped[CreatedAt]


class SourceCategory(Base):
    __tablename__ = "source_categories"
    __table_args__ = (
        UniqueConstraint(
            "source_id", "parent_id", "level", "name", postgresql_nulls_not_distinct=True
        ),
    )

    id: Mapped[BigId]
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("source_categories.id"))
    level: Mapped[str]
    name: Mapped[str]
    reported_count: Mapped[int | None]
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))


class SourceProductRecord(Base):
    """The record exactly as the source supplied it."""

    __tablename__ = "source_product_records"
    __table_args__ = (
        UniqueConstraint("source_id", "source_record_id"),
        Index(None, "variant_id"),
        Index(None, "last_run_id"),
    )

    id: Mapped[BigId]
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    source_record_id: Mapped[str]
    source_group_id: Mapped[str | None]
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"))
    raw: Mapped[dict[str, Any]]
    content_hash: Mapped[str]
    source_url: Mapped[str | None]
    parser_version: Mapped[str]
    first_seen_at: Mapped[CreatedAt]
    last_seen_at: Mapped[CreatedAt]
    last_run_id: Mapped[int] = mapped_column(ForeignKey("sync_runs.id"))


class SyncRun(Base):
    __tablename__ = "sync_runs"
    __table_args__ = (
        CheckConstraint(
            one_of("status", "running", "succeeded", "failed", "halted"), name="status"
        ),
        CheckConstraint("NOT is_complete OR status = 'succeeded'", name="complete_succeeded"),
        Index(None, "source_id", "started_at"),
    )

    id: Mapped[BigId]
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    kind: Mapped[str]
    scope: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    status: Mapped[str] = mapped_column(server_default="running")
    is_complete: Mapped[bool] = mapped_column(server_default="false")
    counters: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    file_hash: Mapped[str | None]
    export_date: Mapped[datetime | None]
    started_at: Mapped[CreatedAt]
    finished_at: Mapped[datetime | None]


class CrawlQueueItem(Base):
    __tablename__ = "crawl_queue"
    __table_args__ = (
        UniqueConstraint("run_id", "request_hash"),
        CheckConstraint(one_of("status", "queued", "leased", "done", "failed"), name="status"),
        Index(None, "status", "next_attempt_at"),
    )

    id: Mapped[BigId]
    run_id: Mapped[int] = mapped_column(ForeignKey("sync_runs.id"))
    slice: Mapped[str]
    kind: Mapped[str]
    request: Mapped[dict[str, Any]]
    request_hash: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="queued")
    attempts: Mapped[int] = mapped_column(server_default="0")
    leased_until: Mapped[datetime | None]
    next_attempt_at: Mapped[CreatedAt]


class CrawlError(Base):
    __tablename__ = "crawl_errors"
    __table_args__ = (Index(None, "run_id"), Index(None, "queue_id"))

    id: Mapped[BigId]
    queue_id: Mapped[int | None] = mapped_column(ForeignKey("crawl_queue.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("sync_runs.id"))
    http_status: Mapped[int | None]
    error_type: Mapped[str]
    message: Mapped[str]
    occurred_at: Mapped[CreatedAt]


class FailedRecord(Base):
    __tablename__ = "failed_records"
    __table_args__ = (Index(None, "run_id", "stage"),)

    id: Mapped[BigId]
    run_id: Mapped[int] = mapped_column(ForeignKey("sync_runs.id"))
    source_record_id: Mapped[str | None]
    stage: Mapped[str]
    reasons: Mapped[list[Any]]
    raw: Mapped[dict[str, Any]]
    created_at: Mapped[CreatedAt]
    resolved_at: Mapped[datetime | None]
