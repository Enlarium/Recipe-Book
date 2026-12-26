"""Applying edits of a database-only backup to the live database."""

import json
import shutil
import zipfile

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from recipes import backup
from recipes.backup import BackupError
from recipes.backup_apply import apply_backup, report
from recipes.storage import repository as repo
from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, RecipeSpec


class Copy:
    """An unpacked backup that a test edits."""

    def __init__(self, path):
        self.path = path

    def rows(self, table):
        return [json.loads(l) for l in (self.path / "data" / f"{table}.jsonl").read_text("utf-8").splitlines()]

    def write(self, table, rows):
        body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        (self.path / "data" / f"{table}.jsonl").write_text(body, "utf-8")

    def edit(self, table, match, **values):
        rows = self.rows(table)
        hit = [r for r in rows if all(r[k] == v for k, v in match.items())]
        assert hit, (table, match)
        for r in hit:
            r.update(values)
        self.write(table, rows)

    def delete(self, table, **match):
        rows = self.rows(table)
        kept = [r for r in rows if not all(r[k] == v for k, v in match.items())]
        assert len(kept) < len(rows)
        self.write(table, kept)

    def one(self, table, **match):
        (row,) = [r for r in self.rows(table) if all(r[k] == v for k, v in match.items())]
        return row


@pytest.fixture
def db(make_db):
    eng = make_db("apply", "head")
    with Session(eng) as s:
        good, typo = (repo.create_ingredient(s, n) for n in ("Mozzarella", "Mozzerella"))
        fresh = repo.create_ingredient(s, "Fresh")
        cup, ounce = repo.get_unit(s, "cup"), repo.get_unit(s, "ounce")
        for name, ing in (("Pizza", typo), ("Lasagne", good)):
            repo.create_recipe(s, RecipeSpec(
                name=name, instructions=["Bake.", "Serve."],
                configurations=[ConfigurationSpec("Original", positions=[
                    PositionSpec([OptionSpec(ing.id, "1.50", cup.id), OptionSpec(fresh.id, 2, ounce.id)]),
                    PositionSpec([OptionSpec(fresh.id, 1)]),
                ])],
            ))
        s.commit()
    return eng


@pytest.fixture
def original(db, tmp_path):
    path = tmp_path / "backup.zip"
    backup.create_backup(db, path, database_only=True)
    return path


@pytest.fixture
def copy(original, tmp_path):
    with zipfile.ZipFile(original) as zf:
        zf.extractall(tmp_path / "edited")
    return Copy(tmp_path / "edited")


def _sql(db, statement, **params):
    with db.begin() as conn:
        result = conn.execute(text(statement), params)
        return result.fetchall() if result.returns_rows else None


def _contents(db, tmp_path):
    path = tmp_path / "now.zip"
    backup.create_backup(db, path, database_only=True)
    with zipfile.ZipFile(path) as zf:
        out = {n: sorted(zf.read(n).decode().splitlines()) for n in zf.namelist() if n.startswith("data/")}
    recipes = [json.loads(l) for l in out["data/recipe.jsonl"]]
    out["data/recipe.jsonl"] = [{k: v for k, v in r.items() if k != "updated_at"} for r in recipes]
    return out


def test_unedited_copy_changes_nothing(db, original, copy, tmp_path):
    before = _contents(db, tmp_path)
    plan = apply_backup(db, copy.path, original, write=True)
    assert not plan.changes and not plan.conflicts
    assert list(report(plan)) == ["nothing to apply"]
    assert _contents(db, tmp_path) == before


def test_preview_writes_nothing_then_write_applies(db, original, copy, tmp_path):
    before = _contents(db, tmp_path)
    copy.edit("ingredient", {"name": "Fresh"}, name="Fresh oregano")
    plan = apply_backup(db, copy.path, original)
    assert "  ~ ingredient Fresh oregano: name: 'Fresh' -> 'Fresh oregano'" in list(report(plan))
    assert _contents(db, tmp_path) == before

    apply_backup(db, copy.path, original, write=True)
    assert _sql(db, "SELECT name FROM ingredient ORDER BY name") == [("Fresh oregano",), ("Mozzarella",), ("Mozzerella",)]
    # Again: the database already has it.
    again = apply_backup(db, copy.path, original, write=True)
    assert not again.changes and again.already == 1
    # Swapping the arguments undoes it.
    apply_backup(db, original, copy.path, write=True)
    assert _contents(db, tmp_path) == before


def test_live_changes_since_the_backup_survive(db, original, copy):
    copy.edit("recipe", {"name": "Pizza"}, name="Pizza Margherita")
    _sql(db, "UPDATE recipe SET rating = 5 WHERE name = 'Pizza'")  # same row, another column
    _sql(db, "INSERT INTO ingredient (name) VALUES ('Basil')")
    assert not apply_backup(db, copy.path, original, write=True).conflicts
    assert _sql(db, "SELECT name, rating FROM recipe WHERE rating = 5") == [("Pizza Margherita", 5)]
    assert _sql(db, "SELECT count(*) FROM ingredient WHERE name = 'Basil'") == [(1,)]


def test_conflicts_stop_everything(db, original, copy, tmp_path):
    copy.edit("recipe", {"name": "Pizza"}, name="Pizza Margherita")
    copy.edit("ingredient", {"name": "Fresh"}, name="Fresh oregano")
    _sql(db, "UPDATE recipe SET name = 'Pizza Bianca' WHERE name = 'Pizza'")
    before = _contents(db, tmp_path)
    plan = apply_backup(db, copy.path, original, write=True)
    (conflict,) = plan.conflicts
    assert "'Pizza Margherita' here but 'Pizza Bianca' in the database" in conflict
    assert _contents(db, tmp_path) == before


def test_rows_deleted_or_changed_in_the_database_conflict(db, original, copy):
    copy.edit("recipe_instruction", {"sort_order": 0}, instruction="Bake well.")
    _sql(db, "DELETE FROM recipe WHERE name = 'Pizza'")
    assert any("deleted from the database" in c for c in apply_backup(db, copy.path, original).conflicts)


def test_merging_a_misspelled_ingredient(db, original, copy):
    good, typo = (copy.one("ingredient", name=n)["id"] for n in ("Mozzarella", "Mozzerella"))
    copy.edit("configuration_ingredient_option", {"ingredient_id": typo}, ingredient_id=good)
    copy.delete("ingredient", id=typo)
    apply_backup(db, copy.path, original, write=True)
    assert _sql(db, "SELECT count(*) FROM configuration_ingredient_option WHERE ingredient_id = :i", i=good) == [(2,)]
    assert _sql(db, "SELECT count(*) FROM ingredient WHERE name = 'Mozzerella'") == [(0,)]


def test_renaming_to_the_name_of_a_deleted_row(db, original, copy):
    """The rename must wait for the delete, whichever comes first in the files."""
    good, typo = (copy.one("ingredient", name=n)["id"] for n in ("Mozzarella", "Mozzerella"))
    copy.edit("configuration_ingredient_option", {"ingredient_id": good}, ingredient_id=typo)
    copy.delete("ingredient", id=good)
    copy.edit("ingredient", {"id": typo}, name="Mozzarella")
    apply_backup(db, copy.path, original, write=True)
    assert _sql(db, "SELECT id::text FROM ingredient WHERE name = 'Mozzarella'") == [(typo,)]


def test_moving_the_default_to_another_option(db, original, copy):
    fresh = copy.one("ingredient", name="Fresh")["id"]
    position = copy.one("configuration_ingredient_option", ingredient_id=copy.one("ingredient", name="Mozzarella")["id"])["position_id"]
    for ing_is_fresh in (True, False):
        rows = copy.rows("configuration_ingredient_option")
        for r in rows:
            if r["position_id"] == position and (r["ingredient_id"] == fresh) is ing_is_fresh:
                r["is_default"] = ing_is_fresh
        copy.write("configuration_ingredient_option", rows)
    apply_backup(db, copy.path, original, write=True)
    assert _sql(db, "SELECT ingredient_id::text FROM configuration_ingredient_option WHERE is_default AND position_id = :p",
                p=position) == [(fresh,)]


def test_adding_a_recipe(db, original, copy):
    ids = {k: f"00000000-0000-4000-8000-00000000000{n}" for n, k in enumerate(("recipe", "config", "position", "option"))}
    copy.write("recipe", copy.rows("recipe") + [
        copy.one("recipe", name="Pizza") | {"id": ids["recipe"], "name": "Soup", "default_configuration_id": ids["config"]}])
    template = copy.rows("recipe_configuration")[0]
    copy.write("recipe_configuration", copy.rows("recipe_configuration") + [
        template | {"id": ids["config"], "recipe_id": ids["recipe"]}])
    copy.write("configuration_ingredient_position", copy.rows("configuration_ingredient_position") + [
        {"id": ids["position"], "configuration_id": ids["config"], "sort_order": 0, "notes": None}])
    option = copy.rows("configuration_ingredient_option")[0]
    copy.write("configuration_ingredient_option", copy.rows("configuration_ingredient_option") + [
        option | {"id": ids["option"], "position_id": ids["position"], "quantity": 0.5, "is_default": True}])
    apply_backup(db, copy.path, original, write=True)
    with Session(db) as s:
        recipe = repo.get_recipe(s, _sql(db, "SELECT id FROM recipe WHERE name = 'Soup'")[0][0])
        assert str(recipe.default_configuration.positions[0].options[0].quantity) == "0.5"


def test_deleting_a_recipe_needs_its_parts_deleted_too(db, original, copy, tmp_path):
    before = _contents(db, tmp_path)
    recipe = copy.one("recipe", name="Pizza")["id"]
    copy.delete("recipe", id=recipe)
    with pytest.raises(BackupError, match="weren't edited"):
        apply_backup(db, copy.path, original, write=True)
    assert _contents(db, tmp_path) == before

    config = copy.one("recipe_configuration", recipe_id=recipe)["id"]
    for p in [p for p in copy.rows("configuration_ingredient_position") if p["configuration_id"] == config]:
        copy.delete("configuration_ingredient_option", position_id=p["id"])
        copy.delete("configuration_ingredient_position", id=p["id"])
    copy.delete("recipe_configuration", id=config)
    copy.delete("recipe_instruction", recipe_id=recipe)
    apply_backup(db, copy.path, original, write=True)
    assert _sql(db, "SELECT name FROM recipe") == [("Lasagne",)]


def test_refused_by_a_constraint(db, original, copy, tmp_path):
    before = _contents(db, tmp_path)
    copy.edit("ingredient", {"name": "Mozzerella"}, name="mozzarella")  # exists, ignoring case
    with pytest.raises(BackupError, match="refuses 1 change"):
        apply_backup(db, copy.path, original, write=True)
    copy.edit("ingredient", {"name": "mozzarella"}, name="Mozzerella")
    copy.edit("configuration_ingredient_option", {"is_default": True}, is_default=False)
    with pytest.raises(BackupError, match="inconsistent"):  # only checked at commit
        apply_backup(db, copy.path, original, write=True)
    assert _contents(db, tmp_path) == before


def test_equal_numbers_and_field_order_are_not_changes(db, original, copy):
    rows = [dict(reversed(r.items())) for r in copy.rows("configuration_ingredient_option")]
    for r in rows:
        r["quantity"] = float(r["quantity"])
    copy.write("configuration_ingredient_option", rows)
    assert not apply_backup(db, copy.path, original).changes


@pytest.mark.parametrize(
    "line,message",
    [
        ('{"id": ', r"ingredient.jsonl line 4: "),
        ('{"id": "x"}', "missing .*'name'"),
        ('{"id": "x", "name": "A", "description": null, "parent_id": null, "is_archived": false}', "id is not a valid UUID"),
        ('{"id": "00000000-0000-4000-8000-000000000000", "name": null, "description": null, "parent_id": null, '
         '"is_archived": "no"}', "name can't be null(.|\n)*is_archived must be true or false"),
    ],
)
def test_broken_files_are_reported_by_line(db, original, copy, line, message):
    with open(copy.path / "data" / "ingredient.jsonl", "a") as f:
        f.write(line + "\n")
    with pytest.raises(BackupError, match=message):
        apply_backup(db, copy.path, original)


def test_files_and_other_schemas_are_refused(db, original, copy):
    copy.write("recipe_asset", [{
        "id": "00000000-0000-4000-8000-000000000000", "recipe_id": None, "object_key": "originals/x", "original_filename": "x",
        "content_type": None, "file_size_bytes": 1, "checksum": None, "source_type": None, "description": None,
        "created_at": "2026-01-01T00:00:00+00:00"}])
    assert "use the web interface" in apply_backup(db, copy.path, original).conflicts[0]
    manifest = json.loads((copy.path / "manifest.json").read_text())
    (copy.path / "manifest.json").write_text(json.dumps(manifest | {"schema_revision": "0005"}))
    with pytest.raises(BackupError, match="schema revision 0005"):
        apply_backup(db, copy.path, original)


def test_command(db, original, copy, tmp_path, capsys):
    from recipes.cli import main

    # main() loads a config file: without -c that would be ./recipes.toml and the real database.
    config = tmp_path / "recipes.toml"
    config.write_text(f'[database]\nurl = "{db.url.render_as_string(hide_password=False)}"\n')
    copy.edit("ingredient", {"name": "Fresh"}, name="Fresh oregano")
    args = ["-c", str(config), "backup", "apply", str(copy.path), "--base", str(original)]
    assert main(args) == 0
    assert "add --write" in capsys.readouterr().out
    assert main([*args, "--write"]) == 0
    assert "wrote 1 change(s)" in capsys.readouterr().out
    _sql(db, "UPDATE ingredient SET name = 'Fresh thyme' WHERE name = 'Fresh oregano'")
    assert main([*args, "--write"]) == 1
    assert "nothing was written" in capsys.readouterr().err
    shutil.rmtree(copy.path)
    assert main(args) == 1
