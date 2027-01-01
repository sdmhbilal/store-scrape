import tomllib
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCOPE_FILE = Path(__file__).parents[2] / "config" / "topdawg_scope.toml"


class Slice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    field: Literal["department", "section", "category", "brand"]
    value: str
    partial: bool = False


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_records: int = Field(gt=0)
    slices: list[Slice] = Field(min_length=1)

    @model_validator(mode="after")
    def names_are_unique(self) -> Self:
        if len({s.name for s in self.slices}) != len(self.slices):
            raise ValueError("slice names must be unique")
        return self

    def select(self, names: list[str]) -> "Scope":
        """Limit the scope to the named slices, for example for a pilot."""
        unknown = set(names) - {s.name for s in self.slices}
        if unknown:
            raise ValueError(f"unknown slices: {', '.join(sorted(unknown))}")
        return Scope(
            target_records=self.target_records,
            slices=[s for s in self.slices if s.name in names],
        )


def load_scope(path: Path = SCOPE_FILE) -> Scope:
    return Scope.model_validate(tomllib.loads(path.read_text()))
