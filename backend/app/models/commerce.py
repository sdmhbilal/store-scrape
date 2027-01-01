from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigId, CreatedAt, one_of


class PricingRule(Base):
    __tablename__ = "pricing_rules"
    __table_args__ = (
        CheckConstraint("multiplier > 0", name="multiplier"),
        Index(
            "uq_pricing_rules_active_category",
            "category_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[BigId]
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    multiplier: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    is_active: Mapped[bool] = mapped_column(server_default="true")
    valid_from: Mapped[CreatedAt]


class BigCommerceProductMapping(Base):
    __tablename__ = "bigcommerce_product_mappings"
    __table_args__ = (
        UniqueConstraint(
            "store_hash", "product_id", "variant_id", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(one_of("status", "pending", "synced", "failed"), name="status"),
        Index(None, "status"),
    )

    id: Mapped[BigId]
    store_hash: Mapped[str]
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"))
    bc_product_id: Mapped[int | None]
    bc_variant_id: Mapped[int | None]
    synced_hash: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="pending")
    last_error: Mapped[str | None]
    synced_at: Mapped[datetime | None]
