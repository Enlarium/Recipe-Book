"""Importer: normalization, spreadsheet and document parsing (no database, no network)."""

from decimal import Decimal
from pathlib import Path

import pytest

from recipes.importer.extract.docx import extract_docx, parse_duration
from recipes.importer.extract.xlsx import analyze_workbook, extract_xlsx
from recipes.importer.normalize import (
    IngredientResolver,
    canonical_unit,
    ingredient_key,
    parse_ingredient_line,
    parse_quantity,
    split_inline_substitution,
)

FIX = Path(__file__).parent / "fixtures" / "importer"


# --- normalize ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,unit",
    [("T", "tbsp"), ("t", "tsp"), ("tsp ", "tsp"), ("Tbsp.", "tbsp"), ("c", "c"), ("cups", "c"),
     ("ea", "pc"), ("lbs", "lb"), ("fl oz", "fl oz"), ("cloves", "clove"), ("lg", None), ("xyz", None)],
)
def test_canonical_unit(text, unit):
    assert canonical_unit(text) == unit


@pytest.mark.parametrize(
    "text,value,range_text",
    [("1 3/4 tsp salt", Decimal("1.75"), None), ("½ cup", Decimal("0.5"), None),
     ("1½ teaspoon", Decimal("1.5"), None), ("1/2 to 1 teaspoon", Decimal("0.5"), "1/2 to 1"),
     ("3-4 tbsp", Decimal("3"), "3-4"), ("10 oz", Decimal("10"), None), ("salt", None, None)],
)
def test_parse_quantity(text, value, range_text):
    q = parse_quantity(text)
    assert q.value == value
    assert q.range_text == range_text
    assert str(q.value) != "1E+1"


def test_parse_ingredient_line_full():
    p = parse_ingredient_line("2 cups grated sharp white cheddar cheese (8 oz), divided")
    assert (p.quantity, p.unit, p.name) == (Decimal("2"), "c", "sharp white cheddar cheese")
    assert p.preparation == "grated"
    assert "8 oz" in p.notes and "divided" in p.notes


@pytest.mark.parametrize(
    "line,qty,unit,name",
    [
        ("1 15-oz can garbanzo beans, rinsed and drained", "1", "can", "garbanzo beans"),
        ("▢1 tbsp / 15g\xa0butter", "1", "tbsp", "butter"),
        ("6 garlic cloves, minced", "6", "clove", "garlic"),
        ("1.5kg/3lb 5oz braising steak, diced", "1.5", "kg", "braising steak"),
        ("28 oz can diced tomatoes", "28", "oz", "tomatoes"),
        ("Pinch of salt & pepper", None, "pinch", "salt & pepper"),
        ("1 cup sliced, skinless chicken breast, cooked without salt", "1", "c", "skinless chicken breast"),
        ("8 oz ham—you can find chunks of ham in the deli section", "8", "oz", "ham"),
    ],
)
def test_parse_ingredient_line(line, qty, unit, name):
    p = parse_ingredient_line(line)
    assert p.quantity == (Decimal(qty) if qty else None)
    assert p.unit == unit
    assert p.name == name


def test_substitutions():
    p = parse_ingredient_line("1/4 cup (60g) ghee or unsalted butter, melted (Note 6)")
    assert p.name == "ghee" and p.alternatives == ["unsalted butter"]
    assert split_inline_substitution("dried apricots or cranberries(about 3/4 cup)") == (
        "dried apricots", ["cranberries"], ["about 3/4 cup"])
    assert split_inline_substitution("kidney beans-15 oz") == ("kidney beans", [], ["15 oz"])


def test_ingredient_key_folds_spelling():
    assert ingredient_key("Red-pepper flakes") == ingredient_key("red pepper flakes")
    assert ingredient_key("Jalapeño") == ingredient_key("jalapeno")
    assert ingredient_key("Tomatoes") == ingredient_key("tomato")


def test_resolver_is_stable():
    r = IngredientResolver({"Onion": "Onion", "Horseradish mustard": "Horseradish mustard"}, {"mayo": "Mayonnaise"})
    assert r.resolve("onions").match == "existing"
    assert r.resolve("Mayo").name == "Mayonnaise"
    assert r.resolve("horseradish mustartd").name == "Horseradish mustard"  # typo merged
    assert r.resolve("red onion").name == "Red onion"  # an extra word is a different ingredient
    assert r.resolve("Bread crumbs").match == "new"
    assert r.resolve("breadcrumbs").name == "Bread crumbs"  # spacing only
    first = r.resolve("chili powder")
    r.resolve("chile powder")
    assert r.resolve("chili powder") == first or r.resolve("chili powder").name == first.name


# --- spreadsheets ----------------------------------------------------------------------


def _extract(name):
    return extract_xlsx(FIX / name, "sha")


def test_chili_rightmost_block_is_default():
    ex = _extract("Chili.xlsx")
    (r,) = ex.recipes
    assert [c.name for c in r.configurations] == ["10 servings", "20 servings"]
    default = next(c for c in r.configurations if c.is_default)
    assert default.servings == 20 and default.origin.startswith("Sheet1!K2")
    # quantity 0 rows are left out of that version
    assert "Butternut" not in {p.options[0].ingredient.capitalize() for p in default.positions}
    assert default.description == "large ladles"


def test_tuscan_soup_versions_and_original():
    (r,) = _extract("Tuscan Soup.xlsx").recipes
    assert [c.name for c in r.configurations] == ["Original", "22 servings", "10 servings", "24 servings"]
    default = next(c for c in r.configurations if c.is_default)
    assert default.origin.startswith("Sheet1!J3")
    assert len(r.instructions) == 3


def test_chicken_salad_holds_two_recipes():
    ex = _extract("Chicken Salad with Dried Fruit.xlsx")
    assert len(ex.recipes) == 2
    assert any(p.startswith("review: second recipe") for p in ex.problems)
    salad = ex.recipes[0]
    block = next(c for c in salad.configurations if c.is_default)
    dijon = next(p for p in block.positions if p.options[0].ingredient == "Dijon")
    assert dijon.notes.startswith("or 4 T Dijon")  # side note on the same row
    apricots = next(p for p in block.positions if p.options[0].ingredient == "dried apricots")
    assert [o.ingredient for o in apricots.options] == ["dried apricots", "cranberries"]


def test_unit_in_name_cell_moves_to_unit():
    (r,) = _extract("Bacon and Spinach Mac and Cheese.xlsx").recipes
    block = next(c for c in r.configurations if c.is_default)
    bacon = next(p.options[0] for p in block.positions if p.options[0].ingredient == "bacon")
    assert bacon.unit == "slice"
    assert block.description == "2 x 3L dishes"


def test_component_table_joins_its_version():
    (r,) = _extract("Adobo Steak with Corn Relish.xlsx").recipes
    default = next(c for c in r.configurations if c.is_default)
    assert "+" in default.origin  # steak table + relish table
    assert default.name == "Makes 16 oz" and default.servings is None
    assert {p.notes for p in default.positions} == {"Steak", "Relish"}


def test_multi_sheet_features():
    f = analyze_workbook(FIX / "Quiche.xlsx").features()
    assert f["sheets"] == 5


# --- documents -----------------------------------------------------------------------


def test_docx_list_and_steps():
    (r,) = extract_docx(FIX / "Dry-Brined Turkey.docx", "sha").recipes
    c = r.configurations[0]
    assert c.servings == 12 and c.is_default
    assert [p.options[0].ingredient for p in c.positions] == ["turkey", "Kosher salt", "black pepper", "thyme"]
    assert r.instructions[0].startswith("Two days before serving")
    assert r.notes and r.notes.startswith("Tip")


def test_docx_quantity_on_its_own_line():
    (r,) = extract_docx(FIX / "Gormeh Sabzi.docx", "sha").recipes
    first = r.configurations[0].positions[0].options[0]
    assert (first.quantity, first.unit) == (Decimal("1.5"), "lb")
    assert len(r.instructions) == 6


def test_docx_not_a_recipe():
    ex = extract_docx(FIX / "Don't Forget!.docx", "sha")
    assert not ex.is_recipe


def test_parse_duration():
    assert parse_duration("1 hr 20 mins") == 4800
    assert parse_duration("10 minutes") == 600
    assert parse_duration("soon") is None
