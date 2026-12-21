"""Importer: triage, grouping, the Claude tier (with a fake client), the pipeline and loading."""

import shutil
import zipfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from recipes.importer.draft import GroupDraft, TagRef
from recipes.importer.extract.llm import (
    ClaudeExtractor,
    LLMConfiguration,
    LLMOption,
    LLMPosition,
    LLMRecipe,
    LLMResult,
    LLMTag,
    SourceFile,
    to_extraction,
)
from recipes.importer.group import assign_groups, title_key
from recipes.importer.load import Loader
from recipes.importer.pipeline import assemble, extract_all, make_resolver, triage_all
from recipes.importer.rules import FolderRule, Rules, load_rules
from recipes.importer.scan import scan
from recipes.importer.triage import decide
from recipes.importer.workspace import ManifestEntry, Workspace
from recipes.storage.models import Recipe, RecipeAsset

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures" / "importer"


def entry(name, ext, features, **kw):
    return ManifestEntry(sha256=name.ljust(64, "0"), batch="t", path="/x", source_path=name, ext=ext,
                         size=1, features=features, **kw)


# --- triage --------------------------------------------------------------------------


def test_rules_file_encodes_folder_decisions():
    rules = load_rules(ROOT / "import_rules.toml")
    assert rules.folder_rule(["Recipes", "Info"]).skip
    assert rules.folder_rule(["Recipes", "Reitired"]).archived
    assert rules.folder_rule(["Recipes", "Desserts"]).category == "Dessert"
    assert rules.folder_rule(["Recipes", "Hungarian Cookbook"]).route == "manual"
    assert rules.ingredient_aliases["mayo"] == "Mayonnaise"


@pytest.mark.parametrize(
    "ext,features,route",
    [
        ("xlsx", {"kind": "spreadsheet", "sheets": 1, "blocks": 1, "block_refs": ["S!C3:G9"], "colA_ingredient_lines": 8,
                  "segments": 1, "versions_per_segment": 1}, "xlsx"),
        ("xlsx", {"kind": "spreadsheet", "sheets": 5, "sheet_names": list("abcde"), "blocks": 5,
                  "colA_ingredient_lines": 8, "segments": 5}, "agent"),
        ("xlsx", {"kind": "spreadsheet", "sheets": 1, "blocks": 0, "colA_ingredient_lines": 0, "segments": 1}, "agent"),
        ("xlsx", {"kind": "spreadsheet", "sheets": 1, "blocks": 6, "block_refs": [], "colA_ingredient_lines": 0,
                  "segments": 1, "versions_per_segment": 6}, "agent"),
        ("docx", {"kind": "document", "ingredient_like_lines": 10, "list_lines": 0, "paragraphs": 15, "images": 1}, "docx"),
        ("docx", {"kind": "document", "ingredient_like_lines": 0, "list_lines": 0, "paragraphs": 2, "images": 2}, "agent"),
        ("pdf", {"kind": "pdf", "pages": 2, "text_layer": False, "text_chars": 0}, "llm"),
        ("pdf", {"kind": "pdf", "pages": 33, "text_layer": True, "text_chars": 9000}, "agent"),
        ("jpg", {"kind": "image", "width": 100, "height": 100}, "llm"),
        ("xls", {"kind": "unsupported"}, "manual"),
        ("txt", {"kind": "text", "chars": 80, "link_only": True}, "manual"),
    ],
)
def test_triage_routes(ext, features, route):
    assert decide(entry(f"x.{ext}", ext, features), Rules()).route == route


def test_folder_rules_win():
    rules = Rules(folders={"Info": FolderRule(skip=True), "Cookbook": FolderRule(route="manual")})
    f = {"kind": "image"}
    assert decide(entry("Info/a.jpg", "jpg", f), rules).route == "skip"
    assert decide(entry("Cookbook/a.jpg", "jpg", f), rules).route == "manual"


# --- grouping ------------------------------------------------------------------------


def test_title_key():
    assert title_key("Lemon Meringue Pie - Sally_s Baking Addiction.pdf") == "lemon meringue pie"
    assert title_key("Zuppa Toscana.xlsb.xlsx") == "zuppa toscana"
    assert title_key("Macaroons p.2.jpg", strip_page=True) == "macaroons"
    assert title_key("Banana Pudding II.pdf") == "banana pudding ii"


def test_groups_merge_same_recipe_and_respect_locked():
    es = [
        entry("Peach Cobbler.pdf", "pdf", {}, route="llm"),
        entry("Desserts/Peach Cobbler.xlsx", "xlsx", {}, route="xlsx"),
        entry("Xander/Chicken Broccoli Rice Caserole.docx", "docx", {}, route="docx"),
        entry("Chicken Broccoli and Rice Casserole.xlsx", "xlsx", {}, route="xlsx"),
        entry("Macaroons 1.jpg", "jpg", {}, route="llm"),
        entry("Macaroons 2.jpg", "jpg", {}, route="llm"),
        entry("Banana Pudding.pdf", "pdf", {}, route="llm"),
        entry("Banana Pudding II.pdf", "pdf", {}, route="llm"),
    ]
    groups = assign_groups(es)
    sizes = sorted(len(v) for v in groups.values())
    assert sizes == [1, 1, 2, 2, 2]
    # A new file never joins an already-loaded group.
    late = entry("Peach Cobbler.docx", "docx", {}, route="docx")
    groups = assign_groups(es + [late], locked={es[0].group})
    assert late.group != es[0].group
    assert any("similar to already imported" in r for r in late.reasons)


# --- Claude tier (fake client) ------------------------------------------------------------


def _result(**kw):
    recipe = LLMRecipe(
        name="Fajita Seasoning", description=None, notes=None, prep_minutes=5, cook_minutes=None,
        rest_minutes=None, instructions=["Mix."],
        tags=[LLMTag(category="Recipe category", name="Spice blend")],
        configurations=[LLMConfiguration(
            name="Original", servings=None, servings_text="about 1/4 cup", is_default=True,
            positions=[
                LLMPosition(group=None, notes=None, options=[LLMOption(ingredient="chili powder", quantity=1, unit="tbsp", preparation=None, notes=None)]),
                LLMPosition(group=None, notes=None, options=[LLMOption(ingredient="kosher salt", quantity=0.5, unit="teaspoons", preparation=None, notes="to taste")]),
                LLMPosition(group=None, notes=None, options=[LLMOption(ingredient="sugar", quantity=1, unit="sachet", preparation=None, notes=None)]),
            ])],
    )
    base = dict(is_recipe=True, recipes=[recipe], confidence=0.9, problems=[], needs_human=False)
    base.update(kw)
    return LLMResult(**base)


class FakeMessages:
    def __init__(self, result, stop_reason="end_turn"):
        self.calls = []
        self.result, self.stop_reason = result, stop_reason

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        final = SimpleNamespace(parsed_output=self.result, stop_reason=self.stop_reason, usage=usage, model="claude-opus-5-5")
        return FakeStream(final)


class FakeStream:
    def __init__(self, final):
        self.final = final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.final


def fake_client(result, stop_reason="end_turn"):
    msgs = FakeMessages(result, stop_reason)
    return SimpleNamespace(beta=SimpleNamespace(messages=msgs)), msgs


def test_to_extraction_maps_units_and_times():
    ex = to_extraction(_result(), ["sha"], "llm")
    (r,) = ex.recipes
    opts = [p.options[0] for p in r.configurations[0].positions]
    assert opts[0].unit == "tbsp" and opts[0].quantity == Decimal("1")
    assert opts[1].unit == "tsp"  # "teaspoons" mapped
    assert opts[2].unit is None and "unit: sachet" in opts[2].notes
    assert r.preparation_time_seconds == 300
    assert r.configurations[0].description == "about 1/4 cup"
    assert r.tags == [TagRef(category="Recipe category", name="Spice blend")]


def test_claude_extractor_request_and_cache(tmp_path):
    ws = Workspace(tmp_path)
    client, msgs = fake_client(_result())
    claude = ClaudeExtractor(ws.cache_get, ws.cache_put, client=client)
    src = [SourceFile(ROOT / "recipes" / "Fajita Seasoning.jpg", "jpg", "Fajita Seasoning.jpg")]
    ex, usage = claude.extract(src, ["sha1"], tier="llm", existing_tags=["Recipe category: Soup"])
    assert ex.recipes[0].name == "Fajita Seasoning" and usage["input_tokens"] == 1000
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"] == {"effort": "medium"}
    assert call["output_format"] is LLMResult
    assert call["fallbacks"] == "default"
    blocks = call["messages"][0]["content"]
    assert any(b["type"] == "image" and b["source"]["media_type"] == "image/jpeg" for b in blocks)
    assert "Recipe category: Soup" in blocks[-1]["text"]
    # The same request again is answered from the cache.
    ex2, usage2 = claude.extract(src, ["sha1"], tier="llm", existing_tags=["Recipe category: Soup"])
    assert len(msgs.calls) == 1 and usage2 == {} and ex2.recipes[0].name == ex.recipes[0].name
    # The agent tier uses high effort.
    claude.extract(src, ["sha1"], tier="agent")
    assert msgs.calls[-1]["output_config"] == {"effort": "high"}


def test_claude_refusal_goes_to_a_person(tmp_path):
    ws = Workspace(tmp_path)
    client, _ = fake_client(None, stop_reason="refusal")
    claude = ClaudeExtractor(ws.cache_get, ws.cache_put, client=client)
    src = [SourceFile(ROOT / "recipes" / "Fajita Seasoning.jpg", "jpg", "f.jpg")]
    ex, _ = claude.extract(src, ["sha"], tier="llm")
    assert ex.needs_human and not ex.recipes


# --- pipeline end to end ----------------------------------------------------------------------


@pytest.fixture
def batch(tmp_path):
    """A small inbox shaped like the real collection, zipped."""
    src = tmp_path / "src" / "Recipes"
    (src / "Desserts").mkdir(parents=True)
    (src / "Xander").mkdir()
    (src / "Info").mkdir()
    (src / "Reitired").mkdir()
    shutil.copy(FIX / "Chili.xlsx", src / "Chili.xlsx")
    shutil.copy(FIX / "Chili.xlsx", src / "Desserts" / "Chili copy.xlsx")  # identical bytes
    shutil.copy(FIX / "Tuscan Soup.xlsx", src / "Reitired" / "Tuscan Soup.xlsx")
    shutil.copy(FIX / "Dry-Brined Turkey.docx", src / "Xander" / "Chili.docx")  # same title as Chili.xlsx
    shutil.copy(FIX / "Quiche.xlsx", src / "Quiche.xlsx")
    shutil.copy(FIX / "Bacon and Spinach Mac and Cheese.xlsx", src / "Info" / "Calories.xlsx")
    shutil.copy(ROOT / "recipes" / "Fajita Seasoning.jpg", src / "Desserts" / "Fajita Seasoning.jpg")
    (src / ".~lock.Chili.xlsx#").write_text("lock")
    archive = tmp_path / "Recipes.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for p in sorted(src.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(src.parent))
    return archive


def test_pipeline_without_claude(tmp_path, batch):
    ws = Workspace(tmp_path / "import")
    rules = load_rules(ROOT / "import_rules.toml")
    r = scan(batch, ws, rules)
    assert len(r.added) == 6 and r.duplicates == 1 and r.ignored == 1
    triage_all(ws, rules)
    routes = {e.source_path: e.route for e in ws.entries.values()}
    assert routes["Recipes/Quiche.xlsx"] == "agent"
    assert routes["Recipes/Info/Calories.xlsx"] == "skip"
    assert routes["Recipes/Desserts/Fajita Seasoning.jpg"] == "llm"

    results = extract_all(ws, rules, claude=None, progress=lambda *_: None)
    assert sum(1 for x in results if x.pending) == 2  # Quiche + the photo wait for Claude
    drafts = {d.group: d for d in assemble(ws, rules, make_resolver(ws, rules))}
    chili = drafts["chili"]
    assert chili.status == "review"  # two files merged into one recipe
    assert len(chili.files) == 2 and len(chili.recipes) == 1
    assert sum(c.is_default for c in chili.recipes[0].configurations) == 1
    soup = drafts["tuscan-soup"]
    assert soup.recipes[0].archived

    # Re-scanning the same archive adds nothing.
    assert scan(batch, ws, rules).added == []


def test_pipeline_with_fake_claude(tmp_path, batch):
    ws = Workspace(tmp_path / "import")
    rules = load_rules(ROOT / "import_rules.toml")
    scan(batch, ws, rules)
    triage_all(ws, rules)
    client, msgs = fake_client(_result())
    claude = ClaudeExtractor(ws.cache_get, ws.cache_put, client=client)
    extract_all(ws, rules, claude=claude, progress=lambda *_: None)
    drafts = {d.group: d for d in assemble(ws, rules, make_resolver(ws, rules))}
    fajita = drafts["fajita-seasoning"]
    assert fajita.status == "ready"
    assert TagRef(category="Recipe category", name="Dessert") in fajita.recipes[0].tags  # folder rule
    # The Quiche workbook went to the agent tier with the parser's attempt attached.
    agent_calls = [c for c in msgs.calls if c["output_config"]["effort"] == "high"]
    assert agent_calls and "automatic parser already tried" in agent_calls[0]["messages"][0]["content"][-1]["text"]


# --- loading ----------------------------------------------------------------------------------


def test_loader_is_idempotent(session, tmp_path, batch, monkeypatch):
    monkeypatch.setenv("ASSET_DIR", str(tmp_path / "assets"))
    ws = Workspace(tmp_path / "import")
    rules = load_rules(ROOT / "import_rules.toml")
    scan(batch, ws, rules)
    triage_all(ws, rules)
    extract_all(ws, rules, claude=None, progress=lambda *_: None)
    drafts = {d.group: d for d in assemble(ws, rules, make_resolver(ws, rules))}

    loader = Loader(session, ws)
    ids = loader.load_group(drafts["chili"])
    assert len(ids) == 1
    recipe = session.get(Recipe, ids[0])
    assert recipe.default_configuration.servings == 20
    assert len(recipe.configurations) == 3  # two tables + the docx
    assets = session.scalars(select(RecipeAsset).where(RecipeAsset.recipe_id == recipe.id)).all()
    assert len(assets) == 2 and all(a.checksum for a in assets)
    assert (tmp_path / "assets" / assets[0].object_key).exists()

    soup_ids = loader.load_group(drafts["tuscan-soup"])
    soup = session.get(Recipe, soup_ids[0])
    assert soup.is_archived

    # Loading the same draft again creates nothing new.
    before = session.scalar(select(func.count()).select_from(Recipe))
    assert Loader(session, ws).load_group(drafts["chili"]) == []
    assert session.scalar(select(func.count()).select_from(Recipe)) == before
