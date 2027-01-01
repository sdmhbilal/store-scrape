"""Finds possible duplicates for a person to review. It never merges anything."""

from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import DuplicateCandidate, DuplicateReview

SIMILARITY = 0.9
# One title shared by many products is a range of designs, not a set of duplicates.
MAX_TITLE_MATCHES = 5

RULES = {
    "gtin": """
        SELECT a.variant_id AS a, b.variant_id AS b, 1.0 AS score
        FROM product_identifiers a JOIN product_identifiers b
             ON b.normalized_value = a.normalized_value AND a.variant_id < b.variant_id
        WHERE a.type IN ('upc', 'gtin') AND b.type IN ('upc', 'gtin')
          AND a.is_valid AND b.is_valid""",
    "brand_mpn": """
        SELECT a.variant_id, b.variant_id, 1.0
        FROM product_identifiers a JOIN product_identifiers b
             ON b.type = 'mpn' AND b.normalized_value = a.normalized_value
             AND a.variant_id < b.variant_id
        JOIN product_variants va ON va.id = a.variant_id JOIN products pa ON pa.id = va.product_id
        JOIN product_variants vb ON vb.id = b.variant_id JOIN products pb ON pb.id = vb.product_id
        WHERE a.type = 'mpn' AND pa.brand_id = pb.brand_id""",
    "sku": """
        SELECT a.id, b.id, 1.0 FROM product_variants a JOIN product_variants b
             ON b.source_id = a.source_id AND upper(b.sku) = upper(a.sku) AND a.id < b.id""",
    # Titles are compared only between products that agree on brand, price, color and
    # every number in the title. Otherwise different sizes would match each other. Two
    # different valid UPCs show that the products are different.
    "title": f"""
        WITH matches AS MATERIALIZED (
            SELECT a.id AS a, b.id AS b, similarity(a.title, b.title) AS score
            FROM title_keys a JOIN title_keys b
                 ON b.brand_id = a.brand_id AND b.price = a.price AND b.color = a.color
                 AND b.numbers = a.numbers AND a.id < b.id
            WHERE similarity(a.title, b.title) >= {SIMILARITY}
              AND (a.gtin = b.gtin) IS NOT FALSE
        ),
        crowded AS (
            SELECT id FROM (SELECT a AS id FROM matches UNION ALL SELECT b FROM matches) ends
            GROUP BY id HAVING count(*) > {MAX_TITLE_MATCHES}
        )
        SELECT a, b, score FROM matches
        WHERE a NOT IN (SELECT id FROM crowded) AND b NOT IN (SELECT id FROM crowded)""",
}

TITLE_KEYS = r"""
CREATE TEMP TABLE title_keys ON COMMIT DROP AS
SELECT DISTINCT ON (p.id) v.id, p.brand_id, p.title, v.wholesale_price AS price,
       lower(coalesce(v.color, '')) AS color,
       ARRAY(SELECT m[1] FROM regexp_matches(p.title, '\d+(?:\.\d+)?', 'g') m) AS numbers,
       (SELECT min(i.normalized_value) FROM product_identifiers i
        WHERE i.variant_id = v.id AND i.is_valid AND i.type IN ('upc', 'gtin')) AS gtin
FROM products p JOIN product_variants v ON v.product_id = p.id
WHERE p.status = 'active' AND p.brand_id IS NOT NULL
ORDER BY p.id, v.id
"""


def find_candidates(session: Session) -> dict[str, int]:
    """Refresh the review list. Pairs that were already reviewed are kept."""
    session.execute(text(TITLE_KEYS))
    session.execute(text("ANALYZE title_keys"))
    session.execute(
        text(
            "CREATE TEMP TABLE pairs (a bigint, b bigint, rule text, score numeric(5,4))"
            " ON COMMIT DROP"
        )
    )
    for rule, query in RULES.items():
        # A pair is listed once, under the strongest rule that found it.
        session.execute(
            text(f"""INSERT INTO pairs SELECT q.a, q.b, :rule, q.score FROM ({query}) q(a, b, score)
                     WHERE NOT EXISTS (SELECT FROM pairs p WHERE p.a = q.a AND p.b = q.b)"""),
            {"rule": rule},
        )
    session.execute(
        text("""DELETE FROM duplicate_candidates c WHERE status = 'pending' AND NOT EXISTS (
                SELECT FROM pairs p
                WHERE (p.a, p.b, p.rule) = (c.variant_a_id, c.variant_b_id, c.rule))""")
    )
    session.execute(
        text("""INSERT INTO duplicate_candidates (variant_a_id, variant_b_id, rule, score)
                SELECT a, b, rule, score FROM pairs p
                WHERE NOT EXISTS (SELECT FROM duplicate_candidates c
                                  WHERE c.variant_a_id = p.a AND c.variant_b_id = p.b)
                ORDER BY rule, a, b ON CONFLICT DO NOTHING""")
    )
    rows = session.execute(
        text("SELECT rule, count(*) FROM duplicate_candidates WHERE status = 'pending' GROUP BY 1")
    )
    return dict.fromkeys(RULES, 0) | {rule: count for rule, count in rows}


def review(
    session: Session,
    candidate_id: int,
    decision: Literal["confirmed", "rejected"],
    reviewer: str,
    note: str | None = None,
) -> None:
    """Record a person's decision. Both products stay as they are."""
    candidate = session.get(DuplicateCandidate, candidate_id, with_for_update=True)
    if candidate is None:
        raise ValueError(f"Candidate {candidate_id} does not exist")
    candidate.status = decision
    session.add(
        DuplicateReview(candidate_id=candidate_id, decision=decision, reviewer=reviewer, note=note)
    )
