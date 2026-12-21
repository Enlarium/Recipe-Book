# Running on a small machine

The target is an Oracle Cloud **VM.Standard.E2.1.Micro** ([Platform](../platform.md)): PostgreSQL and `recipes-server` share about 512 MB of its 1 GB of RAM, and the OS gets the rest. The same setup suits any machine of that size.

The machine needs no Python: copy the executables built by `packaging/build.sh amd64` ([Build instructions](../build-instructions.md#standalone-executables)), and install them as in [Server installation](server.md).

## What was measured

Measured on 2026-12-21 in Docker with `--memory=512m --cpus=0.125`, on a copy of the real collection (235 recipes, 275 stored files, an 11 MB database). The load was a login, 5 search pages, 5 text searches, all 250 recipe pages, 40 file downloads and the list endpoints, repeated 6 times.

| | Memory |
|:--|:--|
| `recipes-server` at start | 92 MB resident |
| `recipes-server` after the load | 115 MB resident (peak 131 MB); Docker counts 90 MiB |
| PostgreSQL with `postgresql-lowmem.conf` | 28 MiB (Docker's count, all processes) |
| **Both together** | **about 150 MB of the 512 MB** |

At 1/8 of a CPU a recipe page takes about 90 ms and a login about 350 ms. A burst of requests queues: the slowest page in the run took 0.6 s, the slowest search 0.9 s. The server starts serving 9 seconds after launch, including migrations. File downloads and the web page itself take 1–3 ms, because nothing is computed for them.

These are one run's numbers, not guarantees: more recipes, bigger search pages or many people at once will raise them. Check on the real machine with `systemctl status recipes-server` (it shows memory) and `free -m`.

## What makes it fit

**One request at a time.** `server.threads = 1` (the default) runs every request handler and file read on one worker thread. On a fraction of a core, more threads don't make anything faster; they only cost memory. A household rarely sends two requests at once, and a queued one waits a few tens of milliseconds.

**A small connection pool.** `database.pool_size = 2` and `max_overflow = 1`: with one thread the server uses one connection at a time. Each PostgreSQL connection is a process of its own, so fewer connections means less memory on the database side.

**Memory goes back to the system.** At startup the server sets a fixed glibc mmap threshold (`recipes.server.tune_malloc`). Otherwise glibc keeps a large freed block, such as the 16 MB a login's scrypt hash needs, inside the process for good. In the measurements this took the settled size from 145 MB down to 111 MB.

**Migrations run in a child process.** Alembic and the migration scripts load in a forked child that exits when done, so they don't stay in the server's memory (about 12 MB).

**The browser does the heavy work.** Spreadsheet and Word previews are made in the browser (`frontend/src/preview/`). The server only sends the file. Before, it opened each workbook twice with openpyxl and accepted files that unpack to 200 MB, so one big spreadsheet could take more memory than the whole budget.

**Nothing is computed per request that could be computed once.**

- The web page's files have content hashes in their names. Browsers keep them for a year and never ask again; only `index.html` is checked on each visit.
- The build writes Brotli and gzip copies of every text file. The server sends the right one and never compresses anything itself (the app script goes out as 21 KB instead of 74 KB).
- Stored files carry their checksum as an `ETag`, so a file the browser already has costs one database lookup and an empty `304` reply.
- Search results show small WebP thumbnails (about 10 KB each) instead of the original photos (up to 4 MB each). The importer makes them as it stores a photo, on whatever machine runs the import. For photos already stored, or after restoring a backup, run `recipes thumbnails`.

**No interactive API docs.** `/docs` and `/openapi.json` are off unless `server.api_docs = true`. Building the schema costs memory and CPU the first time someone opens it.

**Folder builds.** `recipes-server` and `recipes` are folders (`dist/amd64/recipes-server/`, `dist/amd64/recipes/`), not one-file executables. A one-file executable unpacks itself into a temporary directory on every start (about 105 MB for `recipes`), which is slow on this CPU and disk, and costs RAM where `/tmp` is a tmpfs. Measured on amd64, `recipes auth new-secret` took 0.85 s as one file and 0.24 s as a folder. The server's folder also leaves out the importer's libraries (openpyxl, python-docx, Pillow, the Claude SDK).

**The admin tool loads only what a command uses.** `recipes` builds its whole argument parser for every command, so the modules that define arguments (`recipes.passwords`, `recipes.backup`, `recipes.importer.arguments`) import nothing beyond the standard library at the top. `recipes.storage` loads its submodules on first use. So `recipes auth new-secret` loads no database or web library, and `recipes backup rotate` loads SQLAlchemy and psycopg but not Alembic, FastAPI or the importer. Measured in a checkout on a fast machine: `--help` and `auth new-secret` went from about 1.5 s to 0.1 s, and `backup rotate` from 2.0 s and 118 MB to 1.1 s and 69 MB. With the built amd64 executable, `auth new-secret` went from 2.2 s to 0.85 s, and to 0.24 s once `recipes` was a folder build as well. `tests/test_cli.py` fails if a heavy import comes back.

## Setting up the machine

1. **Swap as a safety net.** Oracle's images come without swap. A 1 GB swapfile means a spike gets slow instead of killed:

   ```bash
   sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
   sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/90-swappiness.conf
   ```

2. **PostgreSQL with the low-memory settings.** Install PostgreSQL 17 from the distribution, then:

   ```bash
   sudo cp packaging/postgresql-lowmem.conf /etc/postgresql/17/main/conf.d/
   sudo systemctl restart postgresql
   sudo -u postgres createuser --pwprompt recipes
   sudo -u postgres createdb --owner recipes recipes
   ```

   The file turns off PostgreSQL's TCP listener, because the server connects over the local Unix socket. In `recipes.toml`:

   ```toml
   [database]
   url = "postgresql+psycopg://recipes:PASSWORD@/recipes?host=/var/run/postgresql"
   ```

   To try the settings locally first: `docker compose -f docker-compose.yml -f docker-compose.lowmem.yml up -d` (add `-p recipes-lowmem` for a fresh, empty database instead of yours).

3. **The server under systemd.** Follow [Server installation](server.md#run-the-server-under-systemd). The unit caps the server at `MemoryHigh=200M` / `MemoryMax=256M`, so a fault in it can't starve PostgreSQL.

4. **Backups every 12 hours.** Set `backup.dir = "/var/lib/recipes/backups"` in `/etc/recipes/recipes.toml`, then enable `recipes-backup.timer` ([Server installation](server.md#scheduled-backups), [Backups](../guides/backups.md#rotating-backups)). A run takes a few seconds at the lowest CPU and disk priority and peaked at about 80 MB, capped at `MemoryMax=256M`. Disk: the backups share one copy of each stored file, so 50 backups of the sample data take about 145 MB of files plus 50 × 0.8 MB of rows, about 185 MB in all. That grows only as photos are added. These copies sit on the same disk as the database, so they guard against mistakes and bad migrations, not against losing the VM. Copy them off the machine as well. Sync the whole `backups/` folder (for example `rclone sync` to R2 or OCI Object Storage): only new zips and new files change, so each sync sends about a megabyte.

5. **Load the data.** Either run `recipes backup restore` with a backup made on another machine, followed by `recipes thumbnails`, or run the importer on the small machine with `recipes import … --workers 1`. Importing (Claude calls, opening Office files, making thumbnails) takes far more memory and CPU than serving, so a bigger machine is the better place for a large batch.

## Settings worth knowing

| Key | Default | On a small machine |
|:--|:--|:--|
| `server.threads` | `1` | Keep `1`. Raise it only for many simultaneous users, and only with CPU to spare |
| `database.pool_size` / `max_overflow` | `2` / `1` | Keep. Their sum must stay below PostgreSQL's `max_connections` (10 in the low-memory file) |
| `server.migrate_on_start` | `true` | Fine: migrations run in a child process. `false` plus `recipes migrate` after an upgrade also works |
| `server.api_docs` | `false` | Keep off |

## Why not rewrite it in C, Rust or Go

PostgreSQL takes a share of the budget that no server rewrite changes, and the Python server now sits at roughly 115 MB of the 512 MB. A compiled server might save 50–100 MB of that, but it would mean rewriting the API, database layer, migrations, auth, backups and importer. With the measures above, the budget has room to spare.
