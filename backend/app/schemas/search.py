from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def no_backtick(value: str) -> str:
    """Typesense quotes values with backticks and cannot escape one inside a value."""
    if "`" in value:
        raise ValueError("backticks are not supported")
    return value


Value = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(no_backtick)]
Values = Annotated[list[Value], Field(max_length=50)]


class SearchQuery(BaseModel):
    """Several values for one filter mean "any of these". Different filters combine."""

    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=200, description="Words, SKU, UPC or MPN")
    in_descriptions: bool = Field(default=False, description="Also search descriptions")
    brand: Values = []
    department: Values = []
    section: Values = []
    category: Values = []
    color: Values = []
    size: Values = []
    gender: Values = []
    age_group: Values = []
    marketplace: Values = []
    sku: Value | None = None
    upc: Value | None = None
    mpn: Value | None = None
    in_stock: bool | None = None
    price: Literal["wholesale", "selling", "msrp"] = "wholesale"
    min_price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    sort: Literal["relevance", "price_asc", "price_desc", "newest"] = "relevance"
    page: int = Field(default=1, ge=1, le=10_000)
    per_page: int = Field(default=24, ge=1, le=100)

    @model_validator(mode="after")
    def price_range_is_ordered(self) -> "SearchQuery":
        if None not in (self.min_price, self.max_price) and self.min_price > self.max_price:
            raise ValueError("min_price is above max_price")
        return self


class ProductHit(BaseModel):
    """The best matching variant of one product."""

    product_id: int
    variant_id: int
    matching_variants: int
    title: str
    sku: str
    upc: str | None = None
    brand: str | None = None
    department: str | None = None
    section: str | None = None
    category: str | None = None
    color: str | None = None
    wholesale_price: float
    msrp: float | None = None
    selling_price: float | None = None
    in_stock: bool
    image_url: str | None = None
    source_url: str | None = None


class FacetValue(BaseModel):
    value: str
    products: int


class SearchResults(BaseModel):
    products_found: int
    variants_found: int
    page: int
    per_page: int
    results: list[ProductHit]
    facets: dict[str, list[FacetValue]]
