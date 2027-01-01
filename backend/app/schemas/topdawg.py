"""Validates one TopDawg listing record. It reads the record and never changes it."""

from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, HttpUrl, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def blank_to_none(value: Any) -> Any:
    """The source sends an empty string when it has no value."""
    return None if isinstance(value, str) and not value.strip() else value


Optional = BeforeValidator(blank_to_none)
Price = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]


class TopDawgListing(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Text
    group_id: Text
    title: Text
    sku: Text
    price: Price
    msrp: Annotated[Price | None, Optional]
    department: Text
    section: Annotated[Text | None, Optional]
    category: Annotated[Text | None, Optional]
    brand: Annotated[Text | None, Optional]
    tdid: Annotated[Text | None, Optional] = None
    upc: Annotated[Text | None, Optional] = None
    description: Annotated[Text | None, Optional] = None
    color: Annotated[Text | None, Optional] = None
    picture_url: Annotated[HttpUrl | None, Optional] = None
    quantity: bool | None = None
