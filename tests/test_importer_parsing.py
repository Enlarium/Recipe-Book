"""Importer: normalization, spreadsheet and document parsing (no database, no network)."""

from decimal import Decimal
from pathlib import Path

import docx
import openpyxl
import pytest

from recipes.importer.extract.docx import extract_docx, parse_duration
from recipes.importer.extract.options import line_position
from recipes.importer.extract.xlsx import analyze_workbook, extract_xlsx
from recipes.importer.normalize import (
    IngredientResolver,
    canonical_unit,
    ingredient_key,
    is_commentary,
    parse_ingredient_line,
    parse_quantity,
    split_alternatives,
    split_inline_substitution,
)
from recipes.importer.validate import suspicious_name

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


# --- lines that used to be misread -----------------------------------------------------


@pytest.mark.parametrize(
    "line,qty,unit,name,prep,notes",
    [
        # Adjectives before a comma are not the name.
        ("4 (6-ounce) skinless, boneless chicken breast halves", "4", None,
         "skinless boneless chicken breast halves", None, ["6-ounce"]),
        ("1/2 cup fat-free, lower-sodium chicken broth", "0.5", "c", "fat-free lower-sodium chicken broth", None, []),
        ("1 cup carrots, peeled", "1", "c", "carrots", "peeled", []),
        # Mixed numbers.
        ("1-1/2 pounds red potatoes", "1.5", "lb", "red potatoes", None, []),
        ("1 and 1/4 cups granulated sugar", "1.25", "c", "granulated sugar", None, []),
        ("1\xa01⁄2\xa0lb. tomatillos, rinsed", "1.5", "lb", "tomatillos", "rinsed", []),
        ("3-4 tbsp oil", "3", "tbsp", "oil", None, ["quantity: 3-4"]),
        # Half-and-half in its many spellings.
        ("2 cups 1/2 and 1/2", "2", "c", "half-and-half", None, []),
        ("1 c half & half", "1", "c", "half-and-half", None, []),
        # Two amounts.
        ("1 tablespoon plus 1 teaspoon olive oil, divided", "4", "tsp", "olive oil", None,
         ["1 tbsp plus 1 teaspoon", "divided"]),
        ("2 large or 4 medium carrots", "2", "pc", "carrots", None, ["large", "or 4 medium"]),
        # Containers that are no unit.
        ("1 (8-ounce) carton low-fat sour cream", "1", None, "low-fat sour cream", None, ["8-ounce", "carton"]),
        ("1 can (12 fl. oz.) NESTLÉ® Evaporated Milk", "1", "can", "NESTLÉ Evaporated Milk", None, ["12 fl. oz."]),
        ("1-inch piece fresh ginger", "1", "pc", "fresh ginger", None, ["1-inch piece"]),
        # Remarks and markers.
        ("1/2 cup butter--I use 1/4 cup", "0.5", "c", "butter", None, ["I use 1/4 cup"]),
        ("1 pound peeled and deveined medium shrimp $", "1", "lb", "medium shrimp", "peeled and deveined", []),
        ("Parmesan to garnish", None, None, "Parmesan", None, ["to garnish"]),
        # Numbers and dashes that belong to the name.
        ("1/3 cup 1/3-less-fat cream cheese", "0.3333", "c", "1/3-less-fat cream cheese", None, []),
        ("14 oz V-8", "14", "oz", "V-8", None, []),
        ("2 cups 2% reduced-fat milk", "2", "c", "2% reduced-fat milk", None, []),
    ],
)
def test_lines_once_misread(line, qty, unit, name, prep, notes):
    p = parse_ingredient_line(line)
    assert (p.quantity, p.unit, p.name, p.preparation) == (Decimal(qty) if qty else None, unit, name, prep)
    assert p.notes == notes


@pytest.mark.parametrize(
    "text,name,alternatives,prep",
    [
        ("cherry or grape tomatoes", "cherry tomatoes", ["grape tomatoes"], None),
        ("fresh or frozen English peas", "fresh English peas", ["frozen English peas"], None),
        ("homemade or store-bought chicken stock", "homemade chicken stock", ["store-bought chicken stock"], None),
        ("lemon or fresh lime juice", "lemon juice", ["fresh lime juice"], None),
        ("fresh or 2 teaspoons dried oregano", "fresh oregano", ["2 teaspoons dried oregano"], None),
        ("tamarind paste or concentrate", "tamarind paste", ["tamarind concentrate"], None),
        ("orzo or other pasta", "orzo", ["pasta"], None),
        ("grilled or warmed corn tortillas", "corn tortillas", [], "grilled or warmed"),
        ("beef or pork", "beef", ["pork"], None),
    ],
)
def test_split_alternatives(text, name, alternatives, prep):
    assert split_alternatives(text) == (name, alternatives, prep)


def test_substitution_keeps_its_own_amount():
    position = line_position(parse_ingredient_line("1 tsp minced fresh or 1/2 tsp dried tarragon"), None)
    assert [(o.quantity, o.unit, o.ingredient) for o in position.options] == [
        (Decimal("1"), "tsp", "fresh tarragon"), (Decimal("0.5"), "tsp", "dried tarragon")]


def test_commentary():
    for text in ("Use large stock pot", "can add nuts", "Makes 2 small loaves", "may want to cut down on topping"):
        assert is_commentary(text), text
    for text in ("canned tomatoes", "1 can beans", "user-friendly flour", "Add'l salt", "tryptophan"):
        assert not is_commentary(text), text


def test_suspicious_names_are_flagged():
    for name in ("Skinless", "Fat-free", "And half", "Plus 1 teaspoon oil", "8 cups spinach", "Butter--I use less", "(12 fl"):
        assert suspicious_name(name), name
    for name in ("Half-and-half", "1/3-less-fat cream cheese", "2% milk", "Skinless chicken thighs", "V-8", "Orange"):
        assert suspicious_name(name) is None, name


def test_resolver_matches_reordered_names():
    r = IngredientResolver({"Full-fat cream cheese": "Full-fat cream cheese", "Milk chocolate": "Milk chocolate"})
    assert r.resolve("cream cheese-full fat").name == "Full-fat cream cheese"
    assert r.resolve("Chocolate milk").name == "Chocolate milk"


def _workbook(tmp_path, rows, name="Test Recipe.xlsx"):
    """``rows``: {row: {column letter: value}}"""
    wb = openpyxl.Workbook()
    for r, cells in rows.items():
        for col, value in cells.items():
            wb.active[f"{col}{r}"] = value
    path = tmp_path / name
    wb.save(path)
    return extract_xlsx(path, "sha")


def test_table_names_with_packages_and_remarks(tmp_path):
    ex = _workbook(tmp_path, {
        1: {"A": "Test Recipe"},
        3: {"C": 1, "D": "ea", "E": "28-oz cans diced tomatoes"},
        4: {"C": 2, "D": "c", "E": "1/2 and 1/2"},
        5: {"C": 0.33, "D": "c", "E": "ketchup to top"},
        6: {"C": 1, "D": "ea", "E": "12-ounce Fat Tire"},
        7: {"E": "can add nuts"},
        8: {"C": 2, "D": "ea", "E": "12-oz boxes"},
    })
    (r,) = ex.recipes
    got = [(o.quantity, o.unit, o.ingredient, o.preparation, o.notes)
           for p in r.configurations[0].positions for o in p.options]
    assert got[:4] == [
        (Decimal("1"), "can", "tomatoes", "diced", "28-oz"),
        (Decimal("2"), "c", "half-and-half", None, None),
        (Decimal("0.33"), "c", "ketchup", None, "to top"),
        (Decimal("1"), "pc", "Fat Tire", None, "12-ounce"),
    ]
    assert "can add nuts" in r.notes
    assert any(p.startswith("review:") and "12-oz boxes" in p for p in ex.problems)


def test_first_row_ingredients_are_not_the_title(tmp_path):
    (r,) = _workbook(tmp_path, {
        1: {"A": "1.5 lb chicken cutlets", "C": 1, "D": "T", "E": "oil"},
        2: {"A": "1/3 cup cream", "C": 2, "D": "c", "E": "onion"},
        3: {"A": "1 zucchini", "C": 24, "D": "oz", "E": "pasta"},
    }, "Pesto Chicken Pasta.xlsx").recipes
    assert r.name == "Pesto Chicken Pasta"
    original = next(c for c in r.configurations if c.name == "Original")
    assert original.positions[0].options[0].ingredient == "chicken cutlets"


def test_title_remark_and_mismatch(tmp_path):
    table = {3: {"C": 1, "D": "T", "E": "oil"}, 4: {"C": 2, "D": "c", "E": "onion"}}
    (r,) = _workbook(tmp_path, {1: {"A": "Meatloaf Be sure to grease the foil!"}, **table}, "Meatloaf.xlsx").recipes
    assert r.name == "Meatloaf" and r.notes == "Be sure to grease the foil!"
    ex = _workbook(tmp_path, {1: {"A": "Brussels Sprouts"}, **table}, "Punishment Soup.xlsx")
    assert any("doesn't match the file name" in p for p in ex.problems)


def test_wrapped_steps_are_joined_and_notes_kept_apart(tmp_path):
    (r,) = _workbook(tmp_path, dict(enumerate([
        {"A": "Test Recipe"}, {"A": "2 cups rice"}, {"A": "1 cup water"}, {"A": "Instructions"},
        {"A": "1. Add rice, bring back up to the boil then cook for 4 minutes, until it is still a"},
        {"A": "bit firm in the middle."},
        {"A": "2. Drain."},
        {"A": "Notes"},
        {"A": "1. Can be substituted with jasmine rice."},
    ], 1))).recipes
    assert r.instructions == [
        "Add rice, bring back up to the boil then cook for 4 minutes, until it is still a bit firm in the middle.",
        "Drain."]
    assert r.notes == "Can be substituted with jasmine rice."
    assert len(r.configurations[0].positions) == 2


def test_joining_stops_at_ingredients(tmp_path):
    long = "Panko breadcrumbs, half a cup for the shortcut method or one cup for the dredging method"
    (r,) = _workbook(tmp_path, dict(enumerate([
        {"A": "Test Recipe"}, {"A": long}, {"A": "2 small chicken breasts"}, {"A": "4 slices ham"}, {"A": "1 egg"},
    ], 1))).recipes
    assert [p.options[0].ingredient for p in r.configurations[0].positions] == ["chicken breasts", "ham", "egg"]


def test_docx_long_remark_does_not_end_the_ingredients(tmp_path):
    doc = docx.Document()
    for text in ("Curry", "2 T oil",
                 "1 lb chicken breast, cut into bite-size pieces (Be sure to use a separate cutting board for your veggies and meat!)",
                 "1 T minced garlic", "1 T sugar", "Add the chicken and cook for about 5 minutes, or until it is done; flip and stir often."):
        doc.add_paragraph(text)
    doc.save(tmp_path / "Curry.docx")
    (r,) = extract_docx(tmp_path / "Curry.docx", "sha").recipes
    assert [p.options[0].ingredient for p in r.configurations[0].positions] == ["oil", "chicken breast", "garlic", "sugar"]
    assert len(r.instructions) == 1
