"""Cleaning, history, discontinuation, duplicates and pricing, using test doubles."""

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session

from app.models import (
    Brand,
    Category,
    DuplicateCandidate,
    DuplicateReview,
    PricingRule,
    Product,
    ProductHistory,
    ProductVariant,
    SourceCategory,
)
from app.pipeline import normalize
from app.pipeline.duplicates import find_candidates, review
from app.pipeline.importer import import_crawl
from app.pipeline.normalize import brand_key, clean_category, clean_description, clean_line
from app.pipeline.pricing import MULTIPLIER_FILE, PricingError, read_multipliers, replace_rules
from tests.test_import import crawl, item, rows

PETS = {
    "target_records": 1000,
    "slices": [{"name": "pets", "field": "department", "value": "Pets"}],
}

# Cleaning


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("DÃ©cor", "Décor"),
        ("DÃƒÂ©cor", "Décor"),
        ("360Â° Rotation", "360° Rotation"),
        ("Cookies &amp; Cream", "Cookies & Cream"),
        ("  two   spaces\n", "two spaces"),
        ("Men\\'s 5\\\" Shorts", "Men's 5\" Shorts"),
        ("Café ½ €5 – ok", "Café ½ €5 – ok"),  # Correct text is not touched.
        ("6.5â€ lift", "6.5â€ lift"),  # Too damaged to repair with certainty.
        (" ", None),
        (None, None),
    ],
)
def test_clean_line(source: str | None, expected: str | None) -> None:
    assert clean_line(source) == expected


def test_clean_description() -> None:
    source = (
        'Cap: 75<br>A<ul><li class="x">B</li></ul>5 < 6<script>bad()</script> <b>bo</b>ld <a hr'
    )
    assert clean_description(source) == "Cap: 75\nA\nB\n5 < 6 bold"
    assert clean_description("<p></p>") is None


def test_brand_key() -> None:
    assert brand_key("Bondi Band") == brand_key("bondi-band") == brand_key("Bondiband")
    assert brand_key("A&B") != brand_key("AC")
    assert brand_key("Éclat") != brand_key("Clat")
    assert brand_key("!!!") == "!!!"


def test_category_aliases_do_not_chain() -> None:
    assert clean_category("Neckalces ") == "Necklaces"
    assert not set(normalize.ALIASES.values()) & set(normalize.ALIASES)


def test_misspelled_categories_share_one_category(db: Engine) -> None:
    import_crawl(
        db,
        crawl(
            db,
            item(1, department="Pets", section="Pets Beds", category="Dogs"),
            item(2, department="Pets", section="Pet Beds", category="Dogs"),
        ),
    )
    assert [c.path for c in rows(db, Category)] == [
        "Pets",
        "Pets > Pet Beds",
        "Pets > Pet Beds > Dogs",
    ]
    sections = [c for c in rows(db, SourceCategory) if c.level == "section"]
    assert {c.name for c in sections} == {"Pets Beds", "Pet Beds"}
    assert len({c.category_id for c in sections}) == 1


def test_new_cleaning_rules_update_the_catalog_without_history(
    db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = crawl(
        db, item(1, section="Old Name", title="DÃ©cor", brand="A B"), item(2, brand="AB")
    )
    monkeypatch.setattr("app.pipeline.importer.clean_category", clean_line)
    monkeypatch.setattr("app.pipeline.importer.clean_line", lambda value: value)
    monkeypatch.setattr("app.pipeline.importer.brand_key", lambda value: value)
    import_crawl(db, run_id)
    assert len(rows(db, Brand)) == 2
    monkeypatch.undo()
    monkeypatch.setitem(normalize.ALIASES, "Old Name", "New Name")
    normalize.clean_category.cache_clear()
    import_crawl(db, run_id)
    normalize.clean_category.cache_clear()
    assert rows(db, Product)[0].title == "Décor"
    assert len(rows(db, Brand)) == 1
    assert not [c for c in rows(db, Category) if "Old Name" in c.path]
    assert rows(db, ProductHistory) == []


# History


def test_source_changes_are_recorded(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1), item(2)))
    changed = item(1, price=2, quantity=False, description="New")
    second = import_crawl(db, crawl(db, changed, item(2)))
    history = {(h.field, h.old_value, h.new_value) for h in rows(db, ProductHistory)}
    assert history == {
        ("wholesale_price", "1.5000", "2.0000"),
        ("is_available", "true", "false"),
        ("description", None, "New"),
    }
    assert second["changes_recorded"] == 3
    assert {h.run_id for h in rows(db, ProductHistory)} == {second["run_id"]}
    third = import_crawl(db, crawl(db, changed, item(2)))
    assert third["changes_recorded"] == 0


# Discontinued products


def many(*skip: int) -> list[dict]:
    return [item(n, group=n // 2) for n in range(40) if n not in skip]


def test_missing_products_are_discontinued_and_can_return(db: Engine) -> None:
    import_crawl(db, crawl(db, *many(), scope=PETS, reported={"pets": 40}))
    result = import_crawl(db, crawl(db, *many(0, 1, 2), scope=PETS, reported={"pets": 37}))
    assert result["variants_discontinued"] == 3
    status = {v.source_product_id: v.status for v in rows(db, ProductVariant)}
    assert [k for k, v in status.items() if v == "discontinued"] == ["0", "1", "2"]
    products = {p.source_group_id: p.status for p in rows(db, Product)}
    assert (products["0"], products["1"]) == ("discontinued", "active")
    history = rows(db, ProductHistory)
    assert [h.new_value for h in history if h.field == "status"] == ["discontinued"] * 3
    # Product 1 lost its lead variant, so it now takes its title from the other one.
    assert [h.new_value for h in history if h.field == "title"] == ["Test double 3"]

    import_crawl(db, crawl(db, *many(), scope=PETS, reported={"pets": 40}))
    assert {v.status for v in rows(db, ProductVariant)} == {"active"}
    assert {p.status for p in rows(db, Product)} == {"active"}
    assert len([h for h in rows(db, ProductHistory) if h.new_value == "active"]) == 3


@pytest.mark.parametrize("case", ["incomplete", "other slice", "partial slice", "large drop"])
def test_discontinuation_is_held_back(db: Engine, case: str) -> None:
    import_crawl(db, crawl(db, *many(), scope=PETS, reported={"pets": 40}))
    scope = PETS
    if case == "other slice":
        scope = PETS | {"slices": [PETS["slices"][0] | {"value": "Toys"}]}
    if case == "partial slice":
        scope = PETS | {"slices": [PETS["slices"][0] | {"partial": True}]}
    skip = range(10) if case == "large drop" else [0]
    documents = many(*skip)
    result = import_crawl(
        db,
        crawl(
            db,
            *documents,
            scope=scope,
            complete=case != "incomplete",
            reported={"pets": len(documents)},
        ),
    )
    assert result["variants_discontinued"] == 0
    assert result["slices_held_back"] == (case == "large drop")
    assert {v.status for v in rows(db, ProductVariant)} == {"active"}


# Duplicates


def find(db: Engine) -> dict[str, int]:
    with Session(db) as session, session.begin():
        return find_candidates(session)


def test_duplicate_rules(db: Engine) -> None:
    upc = "036000291452"
    import_crawl(
        db,
        crawl(
            db,
            item(1, title="Mug", upc=upc),
            item(2, title="Cup", upc=upc, price=9),
            item(3, title="Red Oak Garden Bench", sku="x-1"),
            item(4, title="Red Oak Garden Bench.", sku="X-1", brand="B"),
            item(5, title="Blue Pine Table 10 in", color="Tan"),
            item(6, title="Blue Pine Table, 10 in", color="tan"),
            item(7, title="Blue Pine Table 12 in", color="Tan"),  # Another size.
            item(8, title="Blue Pine Table 10 in", color="Tan", price=7),  # Another price.
            item(9, title="Bad code A", upc="036000291453"),
            item(10, title="Other B", upc="036000291453"),  # An invalid code proves nothing.
        ),
    )
    assert find(db) == {"gtin": 1, "brand_mpn": 0, "sku": 1, "title": 1}
    ids = {v.id: v.source_product_id for v in rows(db, ProductVariant)}
    found = {
        (c.rule, frozenset((ids[c.variant_a_id], ids[c.variant_b_id])))
        for c in rows(db, DuplicateCandidate)
    }
    assert found == {
        ("gtin", frozenset("12")),
        ("sku", frozenset("34")),
        ("title", frozenset("56")),
    }
    assert len(rows(db, Product)) == 10  # Nothing was merged.


def test_one_title_on_many_products_is_not_flagged(db: Engine) -> None:
    import_crawl(db, crawl(db, *[item(n, title="Genuine Leather Earrings") for n in range(7)]))
    assert find(db)["title"] == 0


def test_different_upcs_rule_out_a_title_match(db: Engine) -> None:
    title = "Red Oak Garden Bench"
    documents = [
        item(1, title=title, upc="036000291452"),
        item(2, title=title, upc="4006381333931"),
    ]
    import_crawl(db, crawl(db, *documents))
    assert find(db)["title"] == 0
    documents[1]["upc"] = ""  # Without a second code the pair needs a person's review.
    import_crawl(db, crawl(db, *documents))
    assert find(db)["title"] == 1


def test_reviews_are_kept_and_stale_candidates_removed(db: Engine) -> None:
    pair = {"title": "Red Oak Garden Bench"}
    other = {"title": "Tall Steel Lamp"}
    documents = [item(1, **pair), item(2, **pair), item(3, **other), item(4, **other)]
    import_crawl(db, crawl(db, *documents))
    assert find(db)["title"] == 2
    first = rows(db, DuplicateCandidate)[0]
    with Session(db) as session, session.begin():
        review(session, first.id, "rejected", "tester", "different finish")
    assert find(db)["title"] == 1
    documents[3]["title"] = "Completely Different"
    import_crawl(db, crawl(db, *documents))
    assert find(db)["title"] == 0
    assert [(c.id, c.status) for c in rows(db, DuplicateCandidate)] == [(first.id, "rejected")]
    assert rows(db, DuplicateReview)[0].note == "different finish"


# Pricing


def price(db: Engine, **rules: str) -> int:
    with Session(db) as session, session.begin():
        return replace_rules(session, {k.replace("_", " > "): Decimal(v) for k, v in rules.items()})


def prices(db: Engine) -> dict[str, tuple]:
    return {v.source_product_id: (v.multiplier, v.selling_price) for v in rows(db, ProductVariant)}


def test_no_rule_means_no_selling_price(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1)))
    assert prices(db) == {"1": (None, None)}


def test_nearest_category_rule_applies(db: Engine) -> None:
    documents = [
        item(1, department="Pets", section="Beds", price=10),
        item(2, department="Pets", section="Toys", price=3.33),
        item(3, department="Garden", price=10),
    ]
    import_crawl(db, crawl(db, *documents))
    assert price(db, Pets="1.5", Pets_Beds="2") == 2
    assert prices(db) == {
        "1": (Decimal("2.0000"), Decimal("20.0000")),
        "2": (Decimal("1.5000"), Decimal("5.0000")),
        "3": (None, None),
    }
    assert price(db, Pets="1.5", Pets_Beds="2") == 0  # Repeating it changes nothing.
    assert len(rows(db, PricingRule)) == 2

    assert price(db, Pets="1.6") == 2
    assert prices(db)["1"] == (Decimal("1.6000"), Decimal("16.0000"))
    assert [r.is_active for r in rows(db, PricingRule)] == [False, False, True]

    documents[0]["price"] = 20
    assert import_crawl(db, crawl(db, *documents))["prices_calculated"] == 1
    variant = rows(db, ProductVariant)[0]
    assert (variant.wholesale_price, variant.selling_price) == (20, 32)


def test_selling_price_is_never_below_map(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1, price=10), item(2, price=10), item(3, price=10)))
    with db.begin() as connection:
        for source_id, map_price in (("1", 25), ("2", 12)):
            connection.execute(
                update(ProductVariant)
                .where(ProductVariant.source_product_id == source_id)
                .values(map_status="applies", map_price=map_price)
            )
    price(db, Pets="1.5")
    assert {k: int(v[1]) for k, v in prices(db).items()} == {"1": 25, "2": 15, "3": 15}


def test_unknown_category_is_refused(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1)))
    with pytest.raises(PricingError, match="Unknown categories: Nope"):
        price(db, Nope="2")
    with Session(db) as session:
        assert session.scalars(select(PricingRule)).all() == []


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("Pets,abc", "not a number"),
        ("Pets,0.5", "from 1 to 100"),
        ("Pets,NaN", "from 1 to 100"),
        ("Pets,2\nPets,3", "twice"),
    ],
)
def test_bad_multiplier_files_are_refused(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "m.csv"
    path.write_text(f"category,multiplier\n{body}\n")
    with pytest.raises(PricingError, match=message):
        read_multipliers(path)


def test_blank_multipliers_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "m.csv"
    path.write_text('category,multiplier\nPets,\n"Kids, Babies & Toys",1.5\n')
    assert read_multipliers(path) == {"Kids, Babies & Toys": Decimal("1.5")}
    read_multipliers(MULTIPLIER_FILE)  # The project's own file must stay readable.


def test_import_does_not_touch_map_fields(db: Engine) -> None:
    import_crawl(db, crawl(db, item(1)))
    with db.begin() as connection:
        connection.execute(text("UPDATE product_variants SET map_status='applies', map_price=9"))
    import_crawl(db, crawl(db, item(1, price=4)))
    assert rows(db, ProductVariant)[0].map_price == 9
