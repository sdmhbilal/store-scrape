from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CHAR, CheckConstraint, ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigId, CreatedAt, Money, one_of


class Brand(Base):
    __tablename__ = "brands"

    id: Mapped[BigId]
    name: Mapped[str]
    normalized_name: Mapped[str] = mapped_column(unique=True)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (Index(None, "parent_id"),)

    id: Mapped[BigId]
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))
    name: Mapped[str]
    path: Mapped[str] = mapped_column(unique=True)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("source_id", "source_group_id"),
        CheckConstraint(one_of("status", "active", "discontinued"), name="status"),
        Index(None, "brand_id"),
        Index(None, "category_id"),
        Index(
            "ix_products_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
    )

    id: Mapped[BigId]
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    source_group_id: Mapped[str]
    title: Mapped[str]
    description: Mapped[str | None]
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id"))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))
    manufacturer: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="active")
    first_seen_at: Mapped[CreatedAt]
    last_seen_at: Mapped[CreatedAt]
    updated_at: Mapped[CreatedAt]


class ProductVariant(Base):
    """One sellable record. Columns the source did not supply stay null."""

    __tablename__ = "product_variants"
    __table_args__ = (
        UniqueConstraint("source_id", "source_product_id"),
        CheckConstraint(one_of("status", "active", "discontinued"), name="status"),
        CheckConstraint(one_of("map_status", "unknown", "none", "applies"), name="map_status"),
        CheckConstraint("map_status <> 'applies' OR map_price IS NOT NULL", name="map_price"),
        CheckConstraint("wholesale_price >= 0", name="wholesale_price"),
        CheckConstraint("inventory_quantity >= 0", name="inventory_quantity"),
        Index(None, "product_id"),
        Index(None, "sku"),
    )

    id: Mapped[BigId]
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    source_product_id: Mapped[str]
    tdid: Mapped[str | None]
    sku: Mapped[str | None]
    title: Mapped[str]
    color: Mapped[str | None]
    size: Mapped[str | None]
    wholesale_price: Mapped[Money]
    plan_prices: Mapped[dict[str, Any] | None]
    msrp: Mapped[Money | None]
    map_price: Mapped[Money | None]
    map_status: Mapped[str] = mapped_column(server_default="unknown")
    currency: Mapped[str] = mapped_column(CHAR(3))
    inventory_quantity: Mapped[int | None]
    is_available: Mapped[bool | None]
    weight: Mapped[dict[str, Any] | None]
    dimensions: Mapped[dict[str, Any] | None]
    shipping: Mapped[dict[str, Any] | None]
    attributes: Mapped[dict[str, Any] | None]
    image_urls: Mapped[list[Any] | None]
    multiplier: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    selling_price: Mapped[Money | None]
    priced_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default="active")
    first_seen_at: Mapped[CreatedAt]
    last_seen_at: Mapped[CreatedAt]
    updated_at: Mapped[CreatedAt]


class ProductIdentifier(Base):
    __tablename__ = "product_identifiers"
    __table_args__ = (
        UniqueConstraint("variant_id", "type", "normalized_value"),
        CheckConstraint(one_of("type", "upc", "gtin", "mpn"), name="type"),
        Index(None, "type", "normalized_value"),
    )

    id: Mapped[BigId]
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"))
    type: Mapped[str]
    original_value: Mapped[str]
    normalized_value: Mapped[str]
    is_valid: Mapped[bool]


class ProductHistory(Base):
    __tablename__ = "product_history"
    __table_args__ = (
        Index(None, "product_id"),
        Index(None, "variant_id", "changed_at"),
        Index(None, "field", "changed_at"),
    )

    id: Mapped[BigId]
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("sync_runs.id"))
    field: Mapped[str]
    old_value: Mapped[str | None]
    new_value: Mapped[str | None]
    changed_at: Mapped[CreatedAt]


class DuplicateCandidate(Base):
    __tablename__ = "duplicate_candidates"
    __table_args__ = (
        UniqueConstraint("variant_a_id", "variant_b_id", "rule"),
        CheckConstraint("variant_a_id < variant_b_id", name="ordered_pair"),
        CheckConstraint(one_of("status", "pending", "confirmed", "rejected"), name="status"),
        Index(None, "variant_b_id"),
        Index(None, "status"),
    )

    id: Mapped[BigId]
    variant_a_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"))
    variant_b_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"))
    rule: Mapped[str]
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    status: Mapped[str] = mapped_column(server_default="pending")
    created_at: Mapped[CreatedAt]


class DuplicateReview(Base):
    __tablename__ = "duplicate_reviews"
    __table_args__ = (
        CheckConstraint(one_of("decision", "confirmed", "rejected"), name="decision"),
        Index(None, "candidate_id"),
    )

    id: Mapped[BigId]
    candidate_id: Mapped[int] = mapped_column(ForeignKey("duplicate_candidates.id"))
    decision: Mapped[str]
    reviewer: Mapped[str]
    note: Mapped[str | None]
    reviewed_at: Mapped[CreatedAt]
