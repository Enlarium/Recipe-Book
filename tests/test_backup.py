"""Backup archives: create, verify and restore into a separate database."""

import json
import zipfile
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import MetaData, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from recipes import backup
from recipes.storage import files, repository as repo
from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, RecipeSpec


@pytest.fixture
def make_db(database_url):
    """Create empty databases next to the test database; drop them afterwards."""
    base = make_url(database_url)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    engines = []

    def make(suffix, revision=None):
        name = f"{base.database}_{suffix}"
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        eng = create_engine(base.set(database=name))
        engines.append((name, eng))
        if revision:
            with eng.begin() as conn:
                command.upgrade(backup.alembic_config(conn), revision)
        return eng

    yield make
    for name, eng in engines:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def _store(tmp_path, name, content):
    src = tmp_path / name
    src.write_bytes(content)
    return files.put(src)


def _populate(eng, assets, tmp_path):
    with Session(eng) as s:
        meat = repo.create_ingredient(s, "Meat")
        beef = repo.create_ingredient(s, "Ground beef", parent_id=meat.id, aliases=["minced beef"])
        onion = repo.create_ingredient(s, "Onion")
        cup = repo.get_unit(s, "cup")
        season = repo.get_tag_category(s, "Season")
        fall = repo.create_tag(s, "Fall", season.id)
        thanksgiving = repo.create_tag(s, "Thanksgiving", season.id, parent_id=fall.id)
        obj = _store(tmp_path, "Chili.xlsx", b"spreadsheet bytes")
        source = repo.register_asset(s, obj.key, original_filename="Chili.xlsx", checksum=obj.sha256,
                                     file_size_bytes=obj.size, source_type="original")
        spare = _store(tmp_path, "page.jpg", b"photo bytes")
        repo.register_asset(s, spare.key, original_filename="page.jpg")  # unattached
        recipe = repo.create_recipe(s, RecipeSpec(
            name="Chili", rating=4, source_id=source.id, cooking_time_seconds=3600,
            configurations=[
                ConfigurationSpec("Original", servings=4, positions=[
                    PositionSpec([OptionSpec(beef.id, "1.5", cup.id), OptionSpec(meat.id, 2)]),
                    PositionSpec([OptionSpec(onion.id, 1)], notes="diced"),
                ]),
                ConfigurationSpec("Double", servings=8, positions=[PositionSpec([OptionSpec(beef.id, 3, cup.id)])]),
            ],
            default_configuration=1,
            instructions=["Brown the beef.", "Simmer."],
            tag_ids=[thanksgiving.id],
        ))
        s.commit()
        # A distinctive timestamp shows the restore keeps updated_at as it was.
        s.execute(text("ALTER TABLE recipe DISABLE TRIGGER recipe_set_updated_at"))
        s.execute(text("UPDATE recipe SET updated_at = '2020-01-02T03:04:05Z' WHERE id = :id"), {"id": recipe.id})
        s.execute(text("ALTER TABLE recipe ENABLE TRIGGER recipe_set_updated_at"))
        s.commit()
        return recipe.id


def _dump(eng):
    """Every row of every table, as comparable sets."""
    out = {}
    with eng.connect() as conn:
        md = MetaData()
        md.reflect(conn)
        for t in md.tables.values():
            if t.name != "alembic_version":
                out[t.name] = {tuple(sorted(r.items())) for r in conn.execute(select(t)).mappings()}
    return out


@pytest.fixture
def assets(tmp_path, monkeypatch):
    root = tmp_path / "assets"
    monkeypatch.setenv("ASSET_DIR", str(root))
    return root


def test_round_trip(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    recipe_id = _populate(src, assets, tmp_path)
    archive = tmp_path / "backup.zip"

    manifest = backup.create_backup(src, archive)
    assert manifest["schema_revision"] == "0003"
    assert manifest["tables"]["recipe"]["rows"] == 1
    assert len(manifest["files"]) == 2
    assert backup.verify_backup(archive) == manifest

    restored_assets = tmp_path / "restored-assets"
    dst = make_db("backup_dst")  # no schema at all
    result = backup.restore_backup(dst, archive, asset_root=restored_assets)
    assert result["upgraded_to"] == "0003"
    assert result["files_written"] == 2

    assert _dump(dst) == _dump(src)
    for key in manifest["files"]:
        assert (restored_assets / key).read_bytes() == (assets / key).read_bytes()
    with Session(dst) as s:
        recipe = repo.get_recipe(s, recipe_id)
        assert recipe.default_configuration.name == "Double"
        assert recipe.source.original_filename == "Chili.xlsx"
        assert recipe.updated_at == datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        assert [t.name for t in recipe.tags] == ["Thanksgiving"]


def test_restore_needs_replace_for_an_existing_database(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    archive = tmp_path / "backup.zip"
    backup.create_backup(src, archive)

    dst = make_db("backup_dst", "head")
    with Session(dst) as s:
        repo.create_ingredient(s, "Something else")
        s.commit()
    with pytest.raises(backup.BackupError, match="--replace"):
        backup.restore_backup(dst, archive)

    backup.restore_backup(dst, archive, replace=True)
    assert _dump(dst) == _dump(src)
    # Restoring again over the same data is fine and doesn't rewrite unchanged files.
    assert backup.restore_backup(dst, archive, replace=True)["files_written"] == 0
    assert _dump(dst) == _dump(src)


def test_restore_upgrades_an_older_backup(make_db, assets, tmp_path):
    src = make_db("backup_src", "0002")
    with Session(src) as s:
        repo.create_recipe(s, RecipeSpec(name="Toast", instructions=["Toast the bread."]))
        s.commit()
    archive = tmp_path / "backup.zip"
    assert backup.create_backup(src, archive)["schema_revision"] == "0002"

    dst = make_db("backup_dst", "head")
    result = backup.restore_backup(dst, archive, replace=True)
    assert (result["schema_revision"], result["upgraded_to"]) == ("0002", "0003")
    with dst.connect() as conn:
        assert conn.scalar(text("SELECT name FROM recipe")) == "Toast"
        assert conn.scalar(text("SELECT count(*) FROM unit WHERE name = 'jar'")) == 1  # added by 0003


def test_a_failed_restore_changes_nothing(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    archive = tmp_path / "backup.zip"
    backup.create_backup(src, archive)
    broken = tmp_path / "broken.zip"
    with zipfile.ZipFile(archive) as zin, zipfile.ZipFile(broken, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item)
            if item.filename.startswith("files/"):
                data = b"tampered"
            zout.writestr(item, data)

    with pytest.raises(backup.BackupError, match="damaged"):
        backup.verify_backup(broken)
    dst = make_db("backup_dst", "head")
    before = _dump(dst)
    with pytest.raises(backup.BackupError, match="damaged"):
        backup.restore_backup(dst, broken, asset_root=tmp_path / "other", replace=True)
    assert _dump(dst) == before


def test_missing_files_fail_the_backup_unless_allowed(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    victim = next((assets / "originals").iterdir())
    victim.unlink()
    with pytest.raises(backup.BackupError, match="missing"):
        backup.create_backup(src, tmp_path / "backup.zip")
    assert not (tmp_path / "backup.zip").exists()
    manifest = backup.create_backup(src, tmp_path / "backup.zip", allow_missing_files=True)
    assert manifest["missing_files"] == [f"originals/{victim.name}"]


def test_unsafe_object_keys_are_rejected(tmp_path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": "recipes-backup", "format_version": 1, "schema_revision": "0003",
            "tables": {}, "files": {"../../etc/x": {"sha256": "0", "size": 1}},
        }))
    with zipfile.ZipFile(archive) as zf, pytest.raises(backup.BackupError, match="Unsafe"):
        backup.read_manifest(zf)
