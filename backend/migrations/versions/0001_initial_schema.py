"""initial schema

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "brands",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("normalized_name", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_brands")),
        sa.UniqueConstraint("normalized_name", name=op.f("uq_brands_normalized_name")),
    )
    op.create_table(
        "categories",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("parent_id", sa.BigInteger(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["categories.id"], name=op.f("fk_categories_parent_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
        sa.UniqueConstraint("path", name=op.f("uq_categories_path")),
    )
    op.create_index(op.f("ix_categories_parent_id"), "categories", ["parent_id"], unique=False)
    op.create_table(
        "sources",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("permission_status", sa.String(), server_default="unknown", nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "permission_status IN ('unknown', 'reported', 'verified', 'denied')",
            name=op.f("ck_sources_permission_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sources")),
        sa.UniqueConstraint("code", name=op.f("uq_sources_code")),
    )
    op.create_table(
        "pricing_rules",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("multiplier", sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "valid_from",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("multiplier > 0", name=op.f("ck_pricing_rules_multiplier")),
        sa.ForeignKeyConstraint(
            ["category_id"], ["categories.id"], name=op.f("fk_pricing_rules_category_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pricing_rules")),
    )
    op.create_index(
        "uq_pricing_rules_active_category",
        "pricing_rules",
        ["category_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_table(
        "products",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("source_group_id", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("brand_id", sa.BigInteger(), nullable=True),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column("manufacturer", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default="active", nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('active', 'discontinued')", name=op.f("ck_products_status")),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], name=op.f("fk_products_brand_id")),
        sa.ForeignKeyConstraint(
            ["category_id"], ["categories.id"], name=op.f("fk_products_category_id")
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], name=op.f("fk_products_source_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
        sa.UniqueConstraint(
            "source_id", "source_group_id", name=op.f("uq_products_source_id_source_group_id")
        ),
    )
    op.create_index(op.f("ix_products_brand_id"), "products", ["brand_id"], unique=False)
    op.create_index(op.f("ix_products_category_id"), "products", ["category_id"], unique=False)
    op.create_index(
        "ix_products_title_trgm",
        "products",
        ["title"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.create_table(
        "source_categories",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("parent_id", sa.BigInteger(), nullable=True),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("reported_count", sa.BigInteger(), nullable=True),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["category_id"], ["categories.id"], name=op.f("fk_source_categories_category_id")
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["source_categories.id"], name=op.f("fk_source_categories_parent_id")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["sources.id"], name=op.f("fk_source_categories_source_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_categories")),
        sa.UniqueConstraint(
            "source_id",
            "parent_id",
            "level",
            "name",
            name=op.f("uq_source_categories_source_id_parent_id_level_name"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column(
            "scope", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("status", sa.String(), server_default="running", nullable=False),
        sa.Column("is_complete", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "counters", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("file_hash", sa.String(), nullable=True),
        sa.Column("export_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "NOT is_complete OR status = 'succeeded'", name=op.f("ck_sync_runs_complete_succeeded")
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'halted')",
            name=op.f("ck_sync_runs_status"),
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], name=op.f("fk_sync_runs_source_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_runs")),
    )
    op.create_index(
        op.f("ix_sync_runs_source_id_started_at"),
        "sync_runs",
        ["source_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "crawl_queue",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("slice", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("request", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("request_hash", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="queued", nullable=False),
        sa.Column("attempts", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("leased_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'leased', 'done', 'failed')", name=op.f("ck_crawl_queue_status")
        ),
        sa.ForeignKeyConstraint(["run_id"], ["sync_runs.id"], name=op.f("fk_crawl_queue_run_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_queue")),
        sa.UniqueConstraint(
            "run_id", "request_hash", name=op.f("uq_crawl_queue_run_id_request_hash")
        ),
    )
    op.create_index(
        op.f("ix_crawl_queue_status_next_attempt_at"),
        "crawl_queue",
        ["status", "next_attempt_at"],
        unique=False,
    )
    op.create_table(
        "failed_records",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("source_record_id", sa.String(), nullable=True),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["sync_runs.id"], name=op.f("fk_failed_records_run_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_failed_records")),
    )
    op.create_index(
        op.f("ix_failed_records_run_id_stage"), "failed_records", ["run_id", "stage"], unique=False
    )
    op.create_table(
        "product_variants",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("source_product_id", sa.String(), nullable=False),
        sa.Column("tdid", sa.String(), nullable=True),
        sa.Column("sku", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("color", sa.String(), nullable=True),
        sa.Column("size", sa.String(), nullable=True),
        sa.Column("wholesale_price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("plan_prices", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("msrp", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("map_price", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("map_status", sa.String(), server_default="unknown", nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("inventory_quantity", sa.BigInteger(), nullable=True),
        sa.Column("is_available", sa.Boolean(), nullable=True),
        sa.Column("weight", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("dimensions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("shipping", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("attributes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("image_urls", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("multiplier", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("selling_price", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("priced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(), server_default="active", nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "map_status <> 'applies' OR map_price IS NOT NULL",
            name=op.f("ck_product_variants_map_price"),
        ),
        sa.CheckConstraint(
            "map_status IN ('unknown', 'none', 'applies')",
            name=op.f("ck_product_variants_map_status"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'discontinued')", name=op.f("ck_product_variants_status")
        ),
        sa.CheckConstraint(
            "inventory_quantity >= 0", name=op.f("ck_product_variants_inventory_quantity")
        ),
        sa.CheckConstraint(
            "wholesale_price >= 0", name=op.f("ck_product_variants_wholesale_price")
        ),
        sa.ForeignKeyConstraint(
            ["product_id"], ["products.id"], name=op.f("fk_product_variants_product_id")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["sources.id"], name=op.f("fk_product_variants_source_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_variants")),
        sa.UniqueConstraint(
            "source_id",
            "source_product_id",
            name=op.f("uq_product_variants_source_id_source_product_id"),
        ),
    )
    op.create_index(
        op.f("ix_product_variants_product_id"), "product_variants", ["product_id"], unique=False
    )
    op.create_index(op.f("ix_product_variants_sku"), "product_variants", ["sku"], unique=False)
    op.create_table(
        "bigcommerce_product_mappings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("store_hash", sa.String(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("variant_id", sa.BigInteger(), nullable=True),
        sa.Column("bc_product_id", sa.BigInteger(), nullable=True),
        sa.Column("bc_variant_id", sa.BigInteger(), nullable=True),
        sa.Column("synced_hash", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'synced', 'failed')",
            name=op.f("ck_bigcommerce_product_mappings_status"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"], ["products.id"], name=op.f("fk_bigcommerce_product_mappings_product_id")
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"],
            ["product_variants.id"],
            name=op.f("fk_bigcommerce_product_mappings_variant_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bigcommerce_product_mappings")),
        sa.UniqueConstraint(
            "store_hash",
            "product_id",
            "variant_id",
            name=op.f("uq_bigcommerce_product_mappings_store_hash_product_id_variant_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        op.f("ix_bigcommerce_product_mappings_status"),
        "bigcommerce_product_mappings",
        ["status"],
        unique=False,
    )
    op.create_table(
        "crawl_errors",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("queue_id", sa.BigInteger(), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("http_status", sa.BigInteger(), nullable=True),
        sa.Column("error_type", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["queue_id"], ["crawl_queue.id"], name=op.f("fk_crawl_errors_queue_id")
        ),
        sa.ForeignKeyConstraint(["run_id"], ["sync_runs.id"], name=op.f("fk_crawl_errors_run_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_errors")),
    )
    op.create_index(op.f("ix_crawl_errors_queue_id"), "crawl_errors", ["queue_id"], unique=False)
    op.create_index(op.f("ix_crawl_errors_run_id"), "crawl_errors", ["run_id"], unique=False)
    op.create_table(
        "duplicate_candidates",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("variant_a_id", sa.BigInteger(), nullable=False),
        sa.Column("variant_b_id", sa.BigInteger(), nullable=False),
        sa.Column("rule", sa.String(), nullable=False),
        sa.Column("score", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected')",
            name=op.f("ck_duplicate_candidates_status"),
        ),
        sa.CheckConstraint(
            "variant_a_id < variant_b_id", name=op.f("ck_duplicate_candidates_ordered_pair")
        ),
        sa.ForeignKeyConstraint(
            ["variant_a_id"],
            ["product_variants.id"],
            name=op.f("fk_duplicate_candidates_variant_a_id"),
        ),
        sa.ForeignKeyConstraint(
            ["variant_b_id"],
            ["product_variants.id"],
            name=op.f("fk_duplicate_candidates_variant_b_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_duplicate_candidates")),
        sa.UniqueConstraint(
            "variant_a_id",
            "variant_b_id",
            "rule",
            name=op.f("uq_duplicate_candidates_variant_a_id_variant_b_id_rule"),
        ),
    )
    op.create_index(
        op.f("ix_duplicate_candidates_status"), "duplicate_candidates", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_duplicate_candidates_variant_b_id"),
        "duplicate_candidates",
        ["variant_b_id"],
        unique=False,
    )
    op.create_table(
        "product_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("variant_id", sa.BigInteger(), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("field", sa.String(), nullable=False),
        sa.Column("old_value", sa.String(), nullable=True),
        sa.Column("new_value", sa.String(), nullable=True),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["product_id"], ["products.id"], name=op.f("fk_product_history_product_id")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["sync_runs.id"], name=op.f("fk_product_history_run_id")
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"], ["product_variants.id"], name=op.f("fk_product_history_variant_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_history")),
    )
    op.create_index(
        op.f("ix_product_history_field_changed_at"),
        "product_history",
        ["field", "changed_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_history_product_id"), "product_history", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_product_history_variant_id_changed_at"),
        "product_history",
        ["variant_id", "changed_at"],
        unique=False,
    )
    op.create_table(
        "product_identifiers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("variant_id", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("original_value", sa.String(), nullable=False),
        sa.Column("normalized_value", sa.String(), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "type IN ('upc', 'gtin', 'mpn')", name=op.f("ck_product_identifiers_type")
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"], ["product_variants.id"], name=op.f("fk_product_identifiers_variant_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_identifiers")),
        sa.UniqueConstraint(
            "variant_id",
            "type",
            "normalized_value",
            name=op.f("uq_product_identifiers_variant_id_type_normalized_value"),
        ),
    )
    op.create_index(
        op.f("ix_product_identifiers_type_normalized_value"),
        "product_identifiers",
        ["type", "normalized_value"],
        unique=False,
    )
    op.create_table(
        "source_product_records",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("source_record_id", sa.String(), nullable=False),
        sa.Column("source_group_id", sa.String(), nullable=True),
        sa.Column("variant_id", sa.BigInteger(), nullable=True),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("source_url", sa.String(), nullable=True),
        sa.Column("parser_version", sa.String(), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_run_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["last_run_id"], ["sync_runs.id"], name=op.f("fk_source_product_records_last_run_id")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["sources.id"], name=op.f("fk_source_product_records_source_id")
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"],
            ["product_variants.id"],
            name=op.f("fk_source_product_records_variant_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_product_records")),
        sa.UniqueConstraint(
            "source_id",
            "source_record_id",
            name=op.f("uq_source_product_records_source_id_source_record_id"),
        ),
    )
    op.create_index(
        op.f("ix_source_product_records_last_run_id"),
        "source_product_records",
        ["last_run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_product_records_variant_id"),
        "source_product_records",
        ["variant_id"],
        unique=False,
    )
    op.create_table(
        "duplicate_reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=False),
        sa.Column("decision", sa.String(), nullable=False),
        sa.Column("reviewer", sa.String(), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column(
            "reviewed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('confirmed', 'rejected')", name=op.f("ck_duplicate_reviews_decision")
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["duplicate_candidates.id"],
            name=op.f("fk_duplicate_reviews_candidate_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_duplicate_reviews")),
    )
    op.create_index(
        op.f("ix_duplicate_reviews_candidate_id"),
        "duplicate_reviews",
        ["candidate_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_duplicate_reviews_candidate_id"), table_name="duplicate_reviews")
    op.drop_table("duplicate_reviews")
    op.drop_index(op.f("ix_source_product_records_variant_id"), table_name="source_product_records")
    op.drop_index(
        op.f("ix_source_product_records_last_run_id"), table_name="source_product_records"
    )
    op.drop_table("source_product_records")
    op.drop_index(
        op.f("ix_product_identifiers_type_normalized_value"), table_name="product_identifiers"
    )
    op.drop_table("product_identifiers")
    op.drop_index(op.f("ix_product_history_variant_id_changed_at"), table_name="product_history")
    op.drop_index(op.f("ix_product_history_product_id"), table_name="product_history")
    op.drop_index(op.f("ix_product_history_field_changed_at"), table_name="product_history")
    op.drop_table("product_history")
    op.drop_index(op.f("ix_duplicate_candidates_variant_b_id"), table_name="duplicate_candidates")
    op.drop_index(op.f("ix_duplicate_candidates_status"), table_name="duplicate_candidates")
    op.drop_table("duplicate_candidates")
    op.drop_index(op.f("ix_crawl_errors_run_id"), table_name="crawl_errors")
    op.drop_index(op.f("ix_crawl_errors_queue_id"), table_name="crawl_errors")
    op.drop_table("crawl_errors")
    op.drop_index(
        op.f("ix_bigcommerce_product_mappings_status"), table_name="bigcommerce_product_mappings"
    )
    op.drop_table("bigcommerce_product_mappings")
    op.drop_index(op.f("ix_product_variants_sku"), table_name="product_variants")
    op.drop_index(op.f("ix_product_variants_product_id"), table_name="product_variants")
    op.drop_table("product_variants")
    op.drop_index(op.f("ix_failed_records_run_id_stage"), table_name="failed_records")
    op.drop_table("failed_records")
    op.drop_index(op.f("ix_crawl_queue_status_next_attempt_at"), table_name="crawl_queue")
    op.drop_table("crawl_queue")
    op.drop_index(op.f("ix_sync_runs_source_id_started_at"), table_name="sync_runs")
    op.drop_table("sync_runs")
    op.drop_table("source_categories")
    op.drop_index(
        "ix_products_title_trgm",
        table_name="products",
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_products_category_id"), table_name="products")
    op.drop_index(op.f("ix_products_brand_id"), table_name="products")
    op.drop_table("products")
    op.drop_index(
        "uq_pricing_rules_active_category",
        table_name="pricing_rules",
        postgresql_where=sa.text("is_active"),
    )
    op.drop_table("pricing_rules")
    op.drop_table("sources")
    op.drop_index(op.f("ix_categories_parent_id"), table_name="categories")
    op.drop_table("categories")
    op.drop_table("brands")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
