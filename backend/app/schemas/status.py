from typing import Literal

from pydantic import BaseModel


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    database: bool
    typesense: bool


class CatalogStats(BaseModel):
    products: int
    variants: int
    brands: int
    categories: int
    failed_records: int
