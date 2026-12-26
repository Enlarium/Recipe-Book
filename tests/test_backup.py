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
        page = repo.register_asset(s, spare.key, original_filename="page.jpg")  # only the display image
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
        repo.update_recipe(s, recipe.id, image_id=page.id)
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
def assets(tmp_path, set_config):
    root = tmp_path / "assets"
    set_config(storage={"asset_dir": root})
    return root


def test_round_trip(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    recipe_id = _populate(src, assets, tmp_path)
    archive = tmp_path / "backup.zip"

    manifest = backup.create_backup(src, archive)
    assert manifest["schema_revision"] == "0006"
    assert manifest["tables"]["recipe"]["rows"] == 1
    assert len(manifest["files"]) == 2
    assert backup.verify_backup(archive) == manifest

    restored_assets = tmp_path / "restored-assets"
    dst = make_db("backup_dst")  # no schema at all
    result = backup.restore_backup(dst, archive, asset_root=restored_assets)
    assert result["upgraded_to"] == "0006"
    assert result["files_written"] == 2

    assert _dump(dst) == _dump(src)
    for key in manifest["files"]:
        assert (restored_assets / key).read_bytes() == (assets / key).read_bytes()
    with Session(dst) as s:
        recipe = repo.get_recipe(s, recipe_id)
        assert recipe.default_configuration.name == "Double"
        assert recipe.source.original_filename == "Chili.xlsx"
        assert recipe.image.original_filename == "page.jpg"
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
    with src.begin() as conn:  # plain SQL: the models describe the newest schema
        conn.execute(text("INSERT INTO recipe (name) VALUES ('Toast')"))
    archive = tmp_path / "backup.zip"
    assert backup.create_backup(src, archive)["schema_revision"] == "0002"

    dst = make_db("backup_dst", "head")
    result = backup.restore_backup(dst, archive, replace=True)
    assert (result["schema_revision"], result["upgraded_to"]) == ("0002", "0006")
    with dst.connect() as conn:
        assert conn.scalar(text("SELECT name FROM recipe")) == "Toast"
        assert conn.scalar(text("SELECT count(*) FROM unit WHERE name = 'jar'")) == 1  # added by 0003


def test_restore_a_full_backup_from_before_display_images(make_db, assets, tmp_path):
    from recipes.storage.migrate import alembic_config

    src = make_db("backup_src", "head")
    recipe_id = _populate(src, assets, tmp_path)
    with src.begin() as conn:
        command.downgrade(alembic_config(conn), "0005")
    archive = tmp_path / "backup.zip"
    backup.create_backup(src, archive)
    dst = make_db("backup_dst")
    result = backup.restore_backup(dst, archive)
    assert (result["schema_revision"], result["upgraded_to"]) == ("0005", "0006")
    with Session(dst) as s:
        recipe = repo.get_recipe(s, recipe_id)
        assert (recipe.source.original_filename, recipe.image_id) == ("Chili.xlsx", None)
        assert recipe.default_configuration.name == "Double"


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


def test_photos_are_stored_not_deflated(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    archive = tmp_path / "backup.zip"
    backup.create_backup(src, archive)
    with zipfile.ZipFile(archive) as zf:
        kinds = {i.filename.rsplit(".", 1)[-1]: i.compress_type for i in zf.infolist() if i.filename.startswith("files/")}
    assert kinds == {"jpg": zipfile.ZIP_STORED, "xlsx": zipfile.ZIP_DEFLATED}
    backup.verify_backup(archive)


def test_rotate_keeps_the_newest(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine")  # not a backup: never removed
    (folder / "recipes-backup-old.zip").write_text("odd name: never removed")
    (folder / "recipes-backup-20200101-000000.zip.part").write_text("from a killed run")

    times = [datetime(2026, 1, d, 12, tzinfo=timezone.utc) for d in range(1, 6)]
    for i, t in enumerate(times):
        r = backup.rotate(src, folder, keep=3, now=t)
        assert r.path.name == backup.default_name(t)
        assert len(r.removed) == (1 if i >= 3 else 0)  # one surplus each run once full
    left = sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))
    assert left == sorted([backup.default_name(t) for t in times[2:]] + ["files", "notes.txt", "recipes-backup-old.zip"])
    backup.verify_backup(folder / backup.default_name(times[-1]))


def test_failed_rotate_removes_nothing(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    first = backup.rotate(src, folder, keep=1, now=datetime(2026, 1, 1, tzinfo=timezone.utc)).path
    next((assets / "originals").iterdir()).unlink()  # the next backup fails
    with pytest.raises(backup.BackupError, match="missing"):
        backup.rotate(src, folder, keep=1, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert [p.name for p in folder.glob("recipes-backup-*")] == [first.name]


def test_rotate_refuses_to_overlap(make_db, assets, tmp_path):
    import fcntl

    src = make_db("backup_src", "head")
    folder = tmp_path / "backups"
    folder.mkdir()
    with open(folder / ".rotate.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(backup.BackupError, match="already running"):
            backup.rotate(src, folder, keep=5)
    assert not list(folder.glob("*.zip"))


def test_rotate_copies_each_file_once(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    recipe_id = _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    first = backup.rotate(src, folder, keep=5, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert first.copied == 2
    second = backup.rotate(src, folder, keep=5, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert second.copied == 0  # nothing new
    assert second.manifest["files"] == first.manifest["files"]  # checksums without re-reading
    with zipfile.ZipFile(second.path) as zf:
        assert not [n for n in zf.namelist() if n.startswith("files/")]
        assert backup.read_manifest(zf)["format_version"] == 2
    store = folder / backup.FILE_STORE
    assert sorted(p.relative_to(store).as_posix() for p in store.rglob("*") if p.is_file()) == sorted(first.manifest["files"])
    assert backup.verify_backup(second.path)["files"] == first.manifest["files"]

    # A new file is the only one copied.
    with Session(src) as s:
        obj = _store(tmp_path, "new.png", b"new photo")
        repo.register_asset(s, obj.key, original_filename="new.png", checksum=obj.sha256, file_size_bytes=obj.size)
        s.commit()
    assert backup.rotate(src, folder, keep=5, now=datetime(2026, 1, 3, tzinfo=timezone.utc)).copied == 1

    # Restores from the folder, the shared files included.
    dst = make_db("backup_dst")
    restored = tmp_path / "restored-assets"
    result = backup.restore_backup(dst, second.path, asset_root=restored)
    assert result["files_written"] == 2
    assert _dump(dst)["recipe"] == _dump(src)["recipe"]
    for key in second.manifest["files"]:
        assert (restored / key).read_bytes() == (assets / key).read_bytes()


def test_rotate_deletes_files_no_backup_needs(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    store = folder / backup.FILE_STORE
    with Session(src) as s:
        obj = _store(tmp_path, "gone.png", b"soon deleted")
        asset = repo.register_asset(s, obj.key, original_filename="gone.png")
        s.commit()
        asset_id, key = asset.id, obj.key
    backup.rotate(src, folder, keep=2, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    with src.begin() as conn:
        conn.execute(text("DELETE FROM recipe_asset WHERE id = :id"), {"id": asset_id})
    r = backup.rotate(src, folder, keep=2, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert r.swept == 0 and (store / key).exists()  # the first backup still needs it
    r = backup.rotate(src, folder, keep=2, now=datetime(2026, 1, 3, tzinfo=timezone.utc))
    assert len(r.removed) == 1 and r.swept == 1
    assert not (store / key).exists()
    for archive in folder.glob("recipes-backup-*.zip"):
        backup.verify_backup(archive)


def test_unreadable_backup_stops_the_sweep(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    first = backup.rotate(src, folder, keep=5, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    stray = folder / backup.FILE_STORE / "originals" / ("0" * 64 + ".jpg")
    stray.write_bytes(b"not listed anywhere")
    first.path.write_bytes(b"damaged")
    r = backup.rotate(src, folder, keep=5, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert r.swept == 0 and stray.exists()


def test_restore_without_the_file_store_fails_cleanly(make_db, assets, tmp_path):
    import shutil

    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    r = backup.rotate(src, folder, keep=5)
    lone = tmp_path / "elsewhere"
    lone.mkdir()
    shutil.copy(r.path, lone)
    dst = make_db("backup_dst")
    with pytest.raises(backup.BackupError, match="copy that folder"):
        backup.restore_backup(dst, lone / r.path.name, asset_root=tmp_path / "x")
    with dst.connect() as conn:  # nothing was touched
        assert conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")) == 0


def test_create_still_writes_one_self_contained_zip(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    manifest = backup.create_backup(src, tmp_path / "b.zip")
    assert manifest["format_version"] == 1 and "file_store" not in manifest
    with zipfile.ZipFile(tmp_path / "b.zip") as zf:
        assert len([n for n in zf.namelist() if n.startswith("files/")]) == 2


def test_database_only_round_trip(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    kept = tmp_path / "kept-assets"
    assets.rename(kept)  # the asset folder isn't needed
    archive = tmp_path / "db.zip"
    manifest = backup.create_backup(src, archive, database_only=True)
    assert manifest["database_only"] is True and manifest["files"] == {}
    assert manifest["tables"]["recipe_asset"]["rows"] == 2
    with zipfile.ZipFile(archive) as zf:
        assert not [n for n in zf.namelist() if n.startswith("files/")]
    assert backup.verify_backup(archive) == manifest
    assert "stored files not included" in backup._summary(manifest)

    dst = make_db("backup_dst")
    result = backup.restore_backup(dst, archive, asset_root=tmp_path / "empty")
    assert (result["files_written"], result["files_missing"]) == (0, 2)
    assert _dump(dst) == _dump(src)

    # Over existing data, next to the files: they stay and none are missing.
    before = {p: p.read_bytes() for p in kept.rglob("*") if p.is_file()}
    result = backup.restore_backup(dst, archive, asset_root=kept, replace=True)
    assert (result["files_written"], result["files_missing"]) == (0, 0)
    assert {p: p.read_bytes() for p in kept.rglob("*") if p.is_file()} == before
    assert _dump(dst) == _dump(src)


def test_database_only_rejects_file_options(tmp_path):
    for options in ({"file_store": tmp_path / "files"}, {"allow_missing_files": True}):
        with pytest.raises(backup.BackupError, match="database-only"):
            backup.create_backup(None, tmp_path / "db.zip", database_only=True, **options)


def test_rotate_ignores_database_only_backups(make_db, assets, tmp_path):
    src = make_db("backup_src", "head")
    _populate(src, assets, tmp_path)
    folder = tmp_path / "backups"
    folder.mkdir()
    times = [datetime(2026, 1, d, tzinfo=timezone.utc) for d in range(1, 4)]
    db_only = folder / backup.default_name(times[0], database_only=True)
    assert db_only.name == "recipes-db-20260101-000000.zip"
    backup.create_backup(src, db_only, database_only=True)
    removed = [backup.rotate(src, folder, keep=2, now=t).removed for t in times]
    assert [len(r) for r in removed] == [0, 0, 1]
    assert db_only.exists()
