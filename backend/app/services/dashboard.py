"""Everything the dashboard shows. Each number is read from the database on request."""

from typing import Any, Literal

from sqlalchemy import Row, func, select, text
from sqlalchemy.orm import Session

from app.models import CrawlError, FailedRecord, Source, SyncRun
from app.schemas import dashboard as schema
from app.scraping.coverage import CoverageReport, build_report
from app.scraping.runner import LOCK_ID

ChangeKind = Literal["price", "stock", "content", "discontinued", "returned"]
CHANGE_FILTERS: dict[str, str] = {
    "price": "h.field IN ('wholesale_price', 'msrp', 'map_price')",
    "stock": "h.field IN ('is_available', 'inventory_quantity')",
    "content": "h.field IN ('title', 'description', 'sku', 'color', 'image_urls')",
    "discontinued": "h.field = 'status' AND h.new_value = 'discontinued'",
    "returned": "h.field = 'status' AND h.new_value = 'active'",
}


def job_is_running(session: Session) -> bool:
    """Crawls and imports hold this lock for as long as their process is alive."""
    return bool(
        session.scalar(
            text("""SELECT EXISTS (SELECT FROM pg_locks WHERE locktype = 'advisory' AND granted
                    AND classid = 0 AND objid = :id AND objsubid = 1
                    AND database = (SELECT oid FROM pg_database
                                    WHERE datname = current_database()))"""),
            {"id": LOCK_ID},
        )
    )


def _summary(run: SyncRun | None, job_running: bool) -> schema.RunSummary | None:
    if run is None:
        return None
    # A daily update pauses between its steps. It marks interrupted ones itself when it restarts.
    idle = run.status == "running" and not job_running and run.kind != "daily_update"
    status = "interrupted" if idle else run.status
    scope = run.scope
    detail = None
    if run.kind == "listing_crawl":
        detail = ", ".join(s["name"] for s in scope.get("slices", [])) or None
    elif run.kind == "catalog_import":
        detail = f"From crawl {scope.get('crawl_run_id')}"
    elif run.kind == "search_index":
        detail = scope.get("mode")
    elif run.kind == "daily_update":
        detail = f"Step: {scope.get('step')}"
    return schema.RunSummary(
        id=run.id,
        kind=run.kind,
        status=status,
        is_complete=run.is_complete,
        started_at=run.started_at,
        finished_at=run.finished_at,
        seconds=(run.finished_at - run.started_at).total_seconds() if run.finished_at else None,
        counters={k: v for k, v in run.counters.items() if isinstance(v, int)},
        detail=detail,
    )


def _coverage(
    session: Session, run: SyncRun | None, newest_id: int | None
) -> CoverageReport | None:
    """None when unknown: crawls from before counts were saved can only be counted while newest."""
    if run is None or run.kind != "listing_crawl" or not run.scope.get("slices"):
        return None
    if "collected" not in run.counters and run.id != newest_id:
        return None
    return build_report(session, run)


def _newest_crawl(session: Session) -> SyncRun | None:
    return session.scalar(
        select(SyncRun).where(SyncRun.kind == "listing_crawl").order_by(SyncRun.id.desc()).limit(1)
    )


def _latest(session: Session, kind: str, source_id: int | None = None) -> SyncRun | None:
    query = select(SyncRun).where(SyncRun.kind == kind, SyncRun.status == "succeeded")
    if source_id is not None:
        query = query.where(SyncRun.source_id == source_id)
    return session.scalar(query.order_by(SyncRun.id.desc()).limit(1))


def _one(session: Session, query: str, **values: Any) -> Row[Any]:
    return session.execute(text(query), values).one()


def overview(session: Session) -> schema.Overview:
    running = job_is_running(session)
    latest_crawl = _newest_crawl(session)
    totals = _one(
        session,
        """
        SELECT (SELECT count(*) FROM products) AS products,
               (SELECT count(*) FROM products WHERE status = 'active') AS active_products,
               count(*) AS variants,
               count(*) FILTER (WHERE status = 'active' AND is_available) AS in_stock_variants,
               count(*) FILTER (WHERE selling_price IS NOT NULL) AS variants_with_selling_price,
               (SELECT count(*) FROM brands) AS brands,
               (SELECT count(*) FROM duplicate_candidates WHERE status = 'pending')
                   AS pending_duplicates,
               (SELECT count(*) FROM failed_records WHERE resolved_at IS NULL)
                   AS open_failed_records
        FROM product_variants
        """,
    )
    departments = session.execute(
        text("""
        WITH RECURSIVE tree AS (
            SELECT id, name AS department FROM categories WHERE parent_id IS NULL
            UNION ALL
            SELECT c.id, t.department FROM categories c JOIN tree t ON c.parent_id = t.id)
        SELECT t.department AS name, count(*) AS products
        FROM products p JOIN tree t ON t.id = p.category_id
        WHERE p.status = 'active' GROUP BY 1 ORDER BY 2 DESC, 1
        """)
    )
    brands = session.execute(
        text("""SELECT b.name, count(*) AS products FROM products p
                JOIN brands b ON b.id = p.brand_id
                WHERE p.status = 'active' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10""")
    )
    queue = _one(
        session,
        """SELECT count(*) FILTER (WHERE status = 'queued') AS queued,
                  count(*) FILTER (WHERE status = 'leased') AS active,
                  count(*) FILTER (WHERE status = 'done') AS completed,
                  count(*) FILTER (WHERE status = 'failed') AS failed,
                  count(*) FILTER (WHERE attempts > 1) AS retried
           FROM crawl_queue WHERE run_id = :run_id""",
        run_id=latest_crawl.id if latest_crawl else None,
    )
    counted = ", ".join(
        f"count(*) FILTER (WHERE {condition}) AS {kind}"
        for kind, condition in CHANGE_FILTERS.items()
    )
    changes = _one(session, f"SELECT {counted} FROM product_history h")
    new_variants = _one(
        session,
        "SELECT count(*) AS n FROM product_variants WHERE first_seen_at >= :since",
        since=latest_crawl.started_at if latest_crawl else None,
    ).n
    publishing = _one(
        session,
        """SELECT count(*) FILTER (WHERE bc_product_id IS NOT NULL) AS created,
                  count(*) FILTER (WHERE status = 'synced') AS synced,
                  count(*) FILTER (WHERE status = 'failed') AS failed,
                  count(*) FILTER (WHERE status = 'pending') AS pending
           FROM bigcommerce_product_mappings WHERE variant_id IS NULL""",
    )
    return schema.Overview(
        **totals._mapping,
        departments=[schema.NamedCount(**r._mapping) for r in departments],
        top_brands=[schema.NamedCount(**r._mapping) for r in brands],
        last_crawl=_summary(latest_crawl, running),
        last_import=_summary(_latest(session, "catalog_import"), running),
        last_index=_summary(_latest(session, "search_index"), running),
        coverage=_coverage(session, latest_crawl, latest_crawl.id if latest_crawl else None),
        queue=schema.QueueStatus(**queue._mapping),
        job_running=running,
        changes=schema.ChangeCounts(**changes._mapping, new_variants=new_variants),
        publishing=schema.PublishingStatus(**publishing._mapping),
    )


def list_runs(session: Session, limit: int) -> list[schema.RunSummary]:
    running = job_is_running(session)
    runs = session.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(limit))
    return [_summary(run, running) for run in runs]


def _error_row(error: CrawlError) -> schema.CrawlErrorRow:
    return schema.CrawlErrorRow.model_validate(error, from_attributes=True)


def run_detail(session: Session, run_id: int) -> schema.RunDetail | None:
    run = session.get(SyncRun, run_id)
    if run is None:
        return None
    newest = _newest_crawl(session)
    errors = session.scalars(
        select(CrawlError)
        .where(CrawlError.run_id == run_id)
        .order_by(CrawlError.id.desc())
        .limit(50)
    )
    return schema.RunDetail(
        run=_summary(run, job_is_running(session)),
        coverage=_coverage(session, run, newest.id if newest else None),
        retried_requests=_one(
            session,
            "SELECT count(*) AS n FROM crawl_queue WHERE run_id = :id AND attempts > 1",
            id=run_id,
        ).n,
        errors=[_error_row(error) for error in errors],
    )


def list_changes(
    session: Session, kind: ChangeKind | None, limit: int, offset: int
) -> schema.ChangePage:
    where = CHANGE_FILTERS[kind] if kind else "true"
    total = _one(session, f"SELECT count(*) AS n FROM product_history h WHERE {where}").n
    rows = session.execute(
        text(f"""
        SELECT h.id, h.product_id, h.variant_id, h.run_id, coalesce(v.title, p.title) AS title,
               v.sku, h.field, left(h.old_value, 300) AS old_value,
               left(h.new_value, 300) AS new_value, h.changed_at
        FROM product_history h JOIN products p ON p.id = h.product_id
        LEFT JOIN product_variants v ON v.id = h.variant_id
        WHERE {where} ORDER BY h.id DESC LIMIT :limit OFFSET :offset
        """),
        {"limit": limit, "offset": offset},
    )
    return schema.ChangePage(total=total, changes=[schema.Change(**r._mapping) for r in rows])


def _side(alias: str) -> str:
    return f"""jsonb_build_object(
        'variant_id', {alias}.id, 'title', {alias}.title, 'sku', {alias}.sku,
        'color', {alias}.color, 'wholesale_price', {alias}.wholesale_price,
        'image_url', {alias}.image_urls ->> 0,
        'brand', (SELECT b.name FROM products p JOIN brands b ON b.id = p.brand_id
                  WHERE p.id = {alias}.product_id),
        'upc', (SELECT min(i.original_value) FROM product_identifiers i
                WHERE i.variant_id = {alias}.id AND i.type = 'upc'),
        'source_url', (SELECT min(r.source_url) FROM source_product_records r
                       WHERE r.variant_id = {alias}.id))"""


def list_duplicates(
    session: Session, status: str, rule: str | None, limit: int, offset: int
) -> schema.DuplicatePage:
    counts = session.execute(
        text("SELECT rule, count(*) FROM duplicate_candidates WHERE status = :s GROUP BY 1"),
        {"s": status},
    )
    by_rule = {name: count for name, count in counts}
    rows = session.execute(
        text(f"""
        SELECT c.id, c.rule, c.score, c.status, {_side("va")} AS a, {_side("vb")} AS b
        FROM (SELECT * FROM duplicate_candidates
              WHERE status = :status AND (cast(:rule AS text) IS NULL OR rule = :rule)
              ORDER BY id LIMIT :limit OFFSET :offset) c
        JOIN product_variants va ON va.id = c.variant_a_id
        JOIN product_variants vb ON vb.id = c.variant_b_id
        ORDER BY c.id
        """),
        {"status": status, "rule": rule, "limit": limit, "offset": offset},
    )
    return schema.DuplicatePage(
        total=by_rule.get(rule, 0) if rule else sum(by_rule.values()),
        counts=by_rule,
        pairs=[schema.DuplicatePair(**r._mapping) for r in rows],
    )


def problems(session: Session, limit: int) -> schema.Problems:
    open_records = select(FailedRecord).where(FailedRecord.resolved_at.is_(None))
    records = session.scalars(open_records.order_by(FailedRecord.id.desc()).limit(limit))
    errors = session.scalars(select(CrawlError).order_by(CrawlError.id.desc()).limit(limit))
    return schema.Problems(
        failed_records_total=session.scalar(
            select(func.count()).select_from(open_records.subquery())
        ),
        failed_records=[
            schema.FailedRecordRow.model_validate(r, from_attributes=True) for r in records
        ],
        crawl_errors_total=session.scalar(select(func.count()).select_from(CrawlError)),
        crawl_errors=[_error_row(error) for error in errors],
    )


def list_sources(session: Session, live_scraping: bool) -> list[schema.SourceStatus]:
    running = job_is_running(session)
    return [
        schema.SourceStatus(
            code=source.code,
            name=source.name,
            kind=source.kind,
            permission_status=source.permission_status,
            live_scraping=live_scraping,
            records=_one(
                session,
                "SELECT count(*) AS n FROM source_product_records WHERE source_id = :id",
                id=source.id,
            ).n,
            last_crawl=_summary(_latest(session, "listing_crawl", source.id), running),
            last_import=_summary(_latest(session, "catalog_import", source.id), running),
            last_export_date=session.scalar(
                select(func.max(SyncRun.export_date)).where(SyncRun.source_id == source.id)
            ),
        )
        for source in session.scalars(select(Source).order_by(Source.name))
    ]
