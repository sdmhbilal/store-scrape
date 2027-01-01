"""Selling price = wholesale price x category multiplier, never below a known MAP."""

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import Connection, select, text, update
from sqlalchemy.orm import Session

from app.models import Category, PricingRule

MULTIPLIER_FILE = Path(__file__).parents[3] / "data" / "price-multipliers.csv"

APPLY = """
WITH RECURSIVE active AS (SELECT category_id, multiplier FROM pricing_rules WHERE is_active),
tree AS (
    SELECT c.id, a.multiplier FROM categories c LEFT JOIN active a ON a.category_id = c.id
    WHERE c.parent_id IS NULL
    UNION ALL
    SELECT c.id, coalesce(a.multiplier, t.multiplier)
    FROM tree t JOIN categories c ON c.parent_id = t.id
    LEFT JOIN active a ON a.category_id = c.id
),
priced AS (
    SELECT v.id, t.multiplier, CASE WHEN t.multiplier IS NOT NULL THEN round(greatest(
               v.wholesale_price * t.multiplier,
               CASE WHEN v.map_status = 'applies' THEN v.map_price END), 2) END AS selling_price
    FROM product_variants v JOIN products p ON p.id = v.product_id
    LEFT JOIN tree t ON t.id = p.category_id
)
UPDATE product_variants v
SET multiplier = n.multiplier, selling_price = n.selling_price, updated_at = now(),
    priced_at = CASE WHEN n.multiplier IS NOT NULL THEN now() END
FROM priced n
WHERE v.id = n.id
  AND (v.multiplier, v.selling_price) IS DISTINCT FROM (n.multiplier, n.selling_price)
"""


class PricingError(Exception):
    pass


def apply_prices(connection: Connection) -> int:
    """Recalculate where needed. A category without its own rule uses its parent's."""
    return connection.execute(text(APPLY)).rowcount


def read_multipliers(path: Path) -> dict[str, Decimal]:
    """Read category paths and multipliers. A blank multiplier means no rule yet."""
    rules: dict[str, Decimal] = {}
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["category", "multiplier"]:
            raise PricingError(f"{path.name} must have the columns category,multiplier")
        for line, row in enumerate(reader, start=2):
            category, value = (row["category"] or "").strip(), (row["multiplier"] or "").strip()
            if not value:
                continue
            try:
                multiplier = Decimal(value)
            except InvalidOperation as error:
                raise PricingError(f"Line {line}: {value!r} is not a number") from error
            if not multiplier.is_finite() or not 1 <= multiplier <= 100:
                raise PricingError(f"Line {line}: a multiplier must be from 1 to 100")
            if category in rules:
                raise PricingError(f"Line {line}: {category!r} appears twice")
            rules[category] = multiplier
    return rules


def replace_rules(session: Session, rules: dict[str, Decimal]) -> int:
    """Make these the active rules. Old rules are kept, but switched off."""
    categories = {
        path: id_ for id_, path in session.execute(select(Category.id, Category.path)).all()
    }
    if unknown := [path for path in rules if path not in categories]:
        raise PricingError(f"Unknown categories: {', '.join(unknown)}")
    wanted = {categories[path]: multiplier for path, multiplier in rules.items()}
    current = {
        rule.category_id: rule
        for rule in session.scalars(select(PricingRule).where(PricingRule.is_active))
    }
    stale = [r.id for c, r in current.items() if wanted.get(c) != r.multiplier]
    session.execute(update(PricingRule).where(PricingRule.id.in_(stale)).values(is_active=False))
    session.add_all(
        PricingRule(category_id=category_id, multiplier=multiplier)
        for category_id, multiplier in wanted.items()
        if category_id not in current or current[category_id].multiplier != multiplier
    )
    session.flush()
    return apply_prices(session.connection())
