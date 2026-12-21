# Backups

`recipes backup` saves the database and every stored file it references into a zip, and restores one. The same archive works for backups and for moving the data to another machine. Every option is listed in [Commands](../commands.md#recipes-backup).

```bash
recipes backup create                  # writes recipes-backup-<UTC time>.zip
recipes backup create ~/backups/r.zip  # or name the file
recipes backup info r.zip --verify     # contents; checks every checksum
recipes backup restore r.zip           # into an empty database (no schema yet)
recipes backup restore r.zip --replace # overwrite a database that has data
recipes backup rotate                  # into backup.dir; keeps the newest backup.keep
```

## What a backup holds

`create` reads all tables in one consistent snapshot and copies every file that `recipe_asset` references from `storage.asset_dir`. If a referenced file is missing, it stops; `--allow-missing-files` backs up without it.

The archive is a plain zip: `manifest.json`, `data/<table>.jsonl` and `files/<object key>`. It doesn't need `pg_dump` and works across PostgreSQL versions. Photos and other already-compressed files are stored as they are, not compressed again (on 145 MB of sample data, that cut the compression work about 20× and made the archive about 0.1% bigger).

The importer workspace (`import/`) isn't included.

## Restoring

`restore` writes into `database.url` and `storage.asset_dir` in one transaction, so a failed restore leaves the database unchanged. It migrates the database to the backup's schema revision, loads the rows, then upgrades to the newest revision, so a backup made with older code restores into newer code. A newly created database needs no `recipes migrate` first.

`--replace` deletes every row already in the database. Files already in `storage.asset_dir` are kept.

Thumbnails aren't in the backup: run `recipes thumbnails` after a restore.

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

[`packaging/recipes-backup.timer`](../../packaging/recipes-backup.timer) runs [`recipes-backup.service`](../../packaging/recipes-backup.service), which runs `recipes backup rotate`, at 00:00 and 12:00. A run missed while the machine was off happens soon after it starts again. The service runs at the lowest CPU and disk priority, capped at `MemoryMax=256M`. Setup is in the service file's header and in [Small machines](../deployment/small-machines.md#setting-up-the-machine).

Backups on the same disk as the database guard against mistakes and bad migrations, not against losing the machine. Copy the whole `backups/` folder elsewhere too, for example with `rclone sync` to R2 or OCI Object Storage: only new zips and new files change, so each sync sends about a megabyte.

## Moving data to another machine

1. `recipes backup create` on the old machine (one self-contained zip).
2. Copy the zip to the new machine and point its `recipes.toml` at the database and asset directory.
3. `recipes backup restore <zip>`, then `recipes thumbnails`.
