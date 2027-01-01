"""Importing this package registers every table on Base.metadata."""

from app.models.base import Base
from app.models.catalog import (
    Brand,
    Category,
    DuplicateCandidate,
    DuplicateReview,
    Product,
    ProductHistory,
    ProductIdentifier,
    ProductVariant,
)
from app.models.commerce import BigCommerceProductMapping, PricingRule
from app.models.source import (
    CrawlError,
    CrawlQueueItem,
    FailedRecord,
    Source,
    SourceCategory,
    SourceProductRecord,
    SyncRun,
)

__all__ = [
    "Base",
    "BigCommerceProductMapping",
    "Brand",
    "Category",
    "CrawlError",
    "CrawlQueueItem",
    "DuplicateCandidate",
    "DuplicateReview",
    "FailedRecord",
    "PricingRule",
    "Product",
    "ProductHistory",
    "ProductIdentifier",
    "ProductVariant",
    "Source",
    "SourceCategory",
    "SourceProductRecord",
    "SyncRun",
]
