# Backups

`recipes backup` saves the database and every stored file it references into a zip, and restores one. The same archive works for backups and for moving the data to another machine. Every option is listed in [Commands](../commands.md#recipes-backup).

```bash
recipes backup create                  # writes recipes-backup-<UTC time>.zip
recipes backup create ~/backups/r.zip  # or name the file
recipes backup create --database-only  # rows only: recipes-db-<UTC time>.zip
recipes backup info r.zip --verify     # contents; checks every checksum
recipes backup restore r.zip           # into an empty database (no schema yet)
recipes backup restore r.zip --replace # overwrite a database that has data
recipes backup apply edited --base r.zip  # list hand-made edits; --write applies them
recipes backup rotate                  # into backup.dir; keeps the newest backup.keep
```

## What a backup holds

`create` reads all tables in one consistent snapshot and copies every file that `recipe_asset` references from `storage.asset_dir`. If a referenced file is missing, it stops; `--allow-missing-files` backs up without it.

The archive is a plain zip: `manifest.json`, `data/<table>.jsonl` and `files/<object key>`. It doesn't need `pg_dump` and works across PostgreSQL versions. Photos and other already-compressed files are stored as they are, not compressed again (on 145 MB of sample data, that cut the compression work about 20× and made the archive about 0.1% bigger).

The importer workspace (`import/`) isn't included.

## Database only

`create --database-only` writes every table's rows and leaves out the stored files (originals and photos). Use it for a quick, small copy before a risky edit or a migration, or to move the rows to a machine that already has the files. It never reads `storage.asset_dir`, so missing files don't stop it.

It keeps the records of the stored files, so recipes find their originals and photos again wherever those files are in `storage.asset_dir`. **It can't bring back a lost file**: keep full or rotated backups as well.

Restore it like any other backup. Files already in `storage.asset_dir` stay, and `restore` warns if any the database refers to are missing there. `rotate` never counts or deletes these backups, because their default name differs (`recipes-db-…`).

## Restoring

`restore` writes into `database.url` and `storage.asset_dir` in one transaction, so a failed restore leaves the database unchanged. It migrates the database to the backup's schema revision, loads the rows, then upgrades to the newest revision, so a backup made with older code restores into newer code. A newly created database needs no `recipes migrate` first.

`--replace` deletes every row already in the database. Files already in `storage.asset_dir` are kept.

Thumbnails aren't in the backup: run `recipes thumbnails` after a restore.

## Editing a backup and applying the changes

For bulk fixes that are tedious in the web interface (typos across hundreds of ingredients, merging duplicates), edit the JSON of a database-only backup and write the changes back:

```bash
recipes backup create --database-only original.zip
unzip original.zip -d edited                       # then edit edited/data/*.jsonl
recipes backup apply edited --base original.zip          # lists the changes; writes nothing
recipes backup apply edited --base original.zip --write  # applies them
recipes backup apply original.zip --base edited --write  # undoes them
```

**Keep the unedited zip**: `apply` compares the two to find out what you changed, and writes only that. `restore --replace` would instead throw away everything done in the database since the backup.

| Since the backup, the database… | `apply` |
|:--|:--|
| still has the original value | writes your edit |
| already has your value | skips it, so running `apply` twice is safe |
| changed something you didn't touch, even in the same row | keeps the database's change |
| changed or deleted the same thing you changed | reports a conflict and writes nothing at all |

To settle a conflict, put the database's value in your copy (or change it in the web interface), then run it again.

Rules for editing:

- One JSON object per line, with every column present. The order of lines and columns doesn't matter, and `manifest.json` needs no changes. Mistakes are reported with their file and line.
- To add a row, give it a new UUID as `id` (`uuidgen`).
- To delete a row, delete its line, and the lines of everything that belongs to it. For a recipe: its configurations, their positions and options, instructions and tags. `apply` stops if a delete would take rows you left in.
- To merge two ingredients, replace the unwanted one's id with the other's in `configuration_ingredient_option.jsonl` (and in `ingredient_alias.jsonl` and `parent_id`, if it's used there), then delete its line from `ingredient.jsonl`.
- Files can't be added, removed or replaced this way, because the backup doesn't hold them. Use the web interface.
- Don't edit `recipe.updated_at`: the database maintains it, and `apply` ignores it.

The database must be at the backup's schema revision. If it was migrated since, take a new backup and edit that.

`--write` runs in one transaction and blocks other changes (not reading) while it runs, about a second. Before committing it reads the database again and checks that nothing but the listed changes happened. The code is in `src/recipes/backup_apply.py`.

## Rotating backups

`rotate` is the scheduled form:

- It writes `recipes-backup-<UTC time>.zip` into `backup.dir` (default `backups/`, next to the config file), then deletes all but the newest `backup.keep` (default 50).
- It deletes only files with that exact name pattern, and only after the new backup is complete, so a failed run removes nothing.
- Two runs can't overlap: the second stops with an error.

**A shared file store.** Stored files are named by their checksum and never change, so rotated backups don't each carry a copy. They share one copy of each file in `backup.dir/files/`, and a run copies only the files that aren't there yet: on the sample data, the first run copies 141 MB and later runs copy nothing. Each zip then holds the rows and the list of files it needs (format 2, `"file_store": "files"` in its manifest), about 0.8 MB.

- When a backup is removed, the files that no remaining backup lists are removed with it. If any backup in the folder can't be read, no files are removed.
- `info --verify` and `restore` read the files from `files/` next to the zip, so **copy the zip and that folder together**. Restoring a lone zip stops with an error before it changes anything.
- Files in the store are read-only, and one copy serves every backup that needs it, so damage to one affects all of them. Run `recipes backup info <newest zip> --verify` now and then.

`create` still writes one self-contained zip (format 1).

## Scheduling on a server

[`packaging/openrc/recipes-backup.crontab`](../../packaging/openrc/recipes-backup.crontab), the `recipes` user's crontab for busybox `crond`, runs `recipes backup rotate` at 00:00 and 12:00, at the lowest CPU and disk priority (`nice -n 19 ionice -c 3`), and logs to syslog as `recipes-backup`. A run missed while the machine was off is skipped, not made up later. Setup is in the file's header and in [Server installation](../deployment/server.md#scheduled-backups).

Backups on the same disk as the database guard against mistakes and bad migrations, not against losing the machine. Copy the whole `backups/` folder elsewhere too, for example with `rclone sync` to R2 or OCI Object Storage: only new zips and new files change, so each sync sends about a megabyte.

## Moving data to another machine

1. `recipes backup create` on the old machine (one self-contained zip).
2. Copy the zip to the new machine and point its `recipes.toml` at the database and asset directory.
3. `recipes backup restore <zip>`, then `recipes thumbnails`.
