# Running the recipe database and frontend locally

This guide takes you from a fresh checkout to a running database with recipes in it, the API, and the web interface in your browser.

The web interface is written in TypeScript (`frontend/`) and bundled into `src/recipes/api/static/build/`. The FastAPI backend serves it at `/`, so one process (`recipes-server`) runs both the API and the page. Every setting comes from one config file, `recipes.toml`. To run the same programs as standalone executables on another machine, see [Building executables](#building-executables). For the public deployment (the page on a Cloudflare Worker, the API on the VM), see [cloudflare.md](cloudflare.md).

```
browser ──HTTP──▶ recipes-server (FastAPI) ──SQL──▶ PostgreSQL 17 (Docker)
                   ├─ /api/*   JSON API (login required)
                   └─ /        static web interface
                   assets/     original files (stand-in for object storage)
```

## 1. Prerequisites

| Tool | Why | Check |
|:--|:--|:--|
| [uv](https://docs.astral.sh/uv/) | Installs Python ≥ 3.12 and the project's dependencies | `uv --version` |
| Docker with Compose | Runs PostgreSQL | `docker compose version` |
| Node.js ≥ 20 with npm | Builds the web interface | `node --version` |
| `ant` CLI or an Anthropic API key | *Only* for importing PDFs and photos | `ant --version` |

You don't need to install Python yourself. `uv` downloads the right version and builds `.venv/` the first time you run `uv run`.

## 2. Write the config file

```bash
cd recipes
uv run recipes config init --insecure-cookie
```

This prompts twice for the household login password and writes `./recipes.toml`, readable only by you. The file holds the password's hash and a fresh random session secret. `--insecure-cookie` sets `auth.cookie_secure = false`, which is needed for plain `http://localhost`. Leave the flag off for a server behind HTTPS. To write the file by hand instead, `cp recipes.example.toml recipes.toml` and fill in the `[auth]` keys (step 6b).

The programs don't read environment variables. They look for the config file in this order: `--config PATH`, `./recipes.toml`, `~/.config/recipes/recipes.toml`, `/etc/recipes/recipes.toml`. Relative paths in the file resolve against the file's own directory, not the current directory.

| Key | Default | Used by |
|:--|:--|:--|
| `database.url` | *(required)* | Everything that touches the database |
| `database.pool_size` / `database.max_overflow` | `2` / `1` | Connections kept open, and extra ones allowed at a busy moment |
| `storage.asset_dir` | `assets` | Where originals are copied (object-storage stand-in) |
| `server.host` / `server.port` | `127.0.0.1` / `8000` | `recipes-server`. Use `0.0.0.0` to accept other devices |
| `server.migrate_on_start` | `true` | `recipes-server` applies migrations before serving (in a short-lived child process) |
| `server.threads` | `1` | Worker threads for requests and file reads. `1` handles one request at a time, which is right for a small machine |
| `server.api_docs` | `false` | Serve the interactive API docs at `/docs` and `/openapi.json` |
| `auth.password_hash` | *(required by the API)* | The shared login password, hashed (step 6b) |
| `auth.session_secret` | *(required by the API)* | Signs session cookies, ≥ 32 characters (step 6b) |
| `auth.cookie_secure` | `true` | `true`: the cookie only travels over HTTPS. `false` for `http://localhost` |
| `importer.workspace_dir` | `import` | Importer state: manifest, extractions, drafts |
| `importer.rules` | `import_rules.toml` | Folder rules and ingredient aliases |
| `importer.model` | `claude-opus-5-5` | Claude model for PDF and photo extraction |
| `anthropic.api_key` | — | Alternative to `ant auth login` |

`uv run recipes config check` shows the settings in use, with secrets hidden, and tests the database connection.

## 3. Start PostgreSQL

```bash
docker compose up -d
docker compose ps           # wait for "db" to be running
```

This starts `postgres:17` on `localhost:5432` with user, password and database all set to `recipes`. Data is kept in the `pgdata` Docker volume, so it survives restarts.

If something else is already using port 5432, change the left side of the mapping in `docker-compose.yml` (for example `"5433:5432"`) and use the same port in `database.url`.

## 4. Build the schema

```bash
uv run recipes migrate
uv run recipes migrate --current   # should print: 0004
```

The migrations create every table, constraint and index, and add the reference data: units and tag categories. You can run the command again at any time. It only applies migrations the database doesn't have yet. `recipes-server` also runs it on every start, unless `server.migrate_on_start = false`. See [schema.md](schema.md) for the design.

## 5. Fill the database

Pick one or both of the following.

### a. Sample data (fastest)

```bash
uv run python scripts/seed_sample.py
```

This adds a few recipes, ingredients and tags. It's safe to run repeatedly because it skips anything that already exists by name.

### b. Import the real recipe collection

```bash
# Spreadsheets and Word documents only: free, no credentials needed
uv run recipes import run recipes/Recipes.zip --no-llm

# PDFs and photos go to Claude. Log in first, then extract them
ant auth login              # or put a key in anthropic.api_key
uv run recipes import extract --limit 5      # cheap first live check
uv run recipes import extract                # the rest; failed files are retried

uv run recipes import status                 # counts, Claude cost, failures
uv run recipes import review list --status review
uv run recipes import review show <group>
uv run recipes import review approve <group> # or edit import/drafts/<group>.json first
uv run recipes import load                   # writes 'ready' + 'approved' drafts to the DB
```

The importer remembers every file by its SHA-256, so running it again on a new batch only processes files it hasn't seen. See the README's *Importing recipes* section for how files are routed and the spreadsheet conventions.

> **Current state of this checkout:** 233 drafts are already loaded. The 118 PDF and photo files (`llm` and `agent` routes) failed because no Claude credentials were set. After you log in, running `extract`, then reviewing the drafts, then `load` will pick them up.

## 6. Run the API and frontend

### a. Build the web interface

```bash
cd frontend
npm install                 # once: TypeScript and esbuild
npm run build               # writes ../src/recipes/api/static/build/ (index.html, app-<hash>.js, …)
npm run typecheck           # optional: tsc --noEmit
npm test                    # the file-preview tests (Node's test runner)
cd ..
```

While working on the interface, run `npm run watch` in `frontend/` instead. It rebuilds on every save, so a browser refresh shows the change.

### b. Set the password

Everyone in the household shares one password, and only its hash is stored. If you used `recipes config init` in step 2, this is already done. Otherwise:

```bash
uv run recipes auth hash-password   # prompts twice, prints scrypt$16384$8$1$…
uv run recipes auth new-secret      # prints a random session secret
```

Put both in the `[auth]` section of `recipes.toml`. Single-quote the hash, because it contains `$`:

```toml
[auth]
password_hash = 'scrypt$16384$8$1$…'
session_secret = '…'
cookie_secure = false   # only for plain http://localhost; keep true behind HTTPS
```

To change the password, put a new hash in place and restart. To log out every device, change the secret.

### c. Start the server

```bash
uv run recipes-server
```

| URL | What |
|:--|:--|
| http://localhost:8000 | Web interface: log in, then search, filter and open recipes. On a recipe, right-click a section to edit it; click the empty end of a list to add an entry |
| http://localhost:8000/docs | Interactive API docs (Swagger UI) |

It listens on `server.host:server.port`. To reach the server from other devices on your network, set `host = "0.0.0.0"`. Over anything but localhost, put it behind HTTPS and keep `auth.cookie_secure = true`. While working on the Python code, `uv run uvicorn recipes.api.app:app --reload` restarts on every change. It reads `./recipes.toml` too, but it doesn't run migrations.

Quick check from the terminal:

```bash
curl -s -c /tmp/cookies -H 'Content-Type: application/json' \
     -d '{"password": "…"}' localhost:8000/api/login     # 204 and a cookie
curl -s -b /tmp/cookies 'localhost:8000/api/recipes?limit=1'
```

## 7. Run the tests (optional)

```bash
uv run pytest         # uv installs the dev dependencies (pytest) automatically
```

The tests drop and recreate `recipes_test` next to the database in `./recipes.toml`'s `database.url`. Your `recipes` database isn't touched. The test-only `TEST_DATABASE_URL` variable overrides that URL.

## Day-to-day

```bash
docker compose up -d                          # start the DB
uv run recipes-server                         # applies new migrations, then serves
```

Stopping and resetting:

```bash
docker compose stop                 # stop the DB, keep the data
docker compose down -v              # delete the DB and all its data (the pgdata volume)
rm -rf import/ assets/              # also clear importer state and stored originals (back up first!)
```

If you reset only the database, also delete `import/` and `assets/` before you import again. Otherwise the importer thinks those files are already loaded.

Open a SQL shell:

```bash
docker compose exec db psql -U recipes recipes
```

Back up and restore (the database and every stored original, in one zip):

```bash
uv run recipes backup create                  # writes recipes-backup-<UTC time>.zip
uv run recipes backup create ~/backups/r.zip  # or name the file
uv run recipes backup info r.zip --verify     # contents; checks every checksum
uv run recipes backup restore r.zip           # into an empty database (no schema yet)
uv run recipes backup restore r.zip --replace # overwrite a database that has data
```

`create` reads all tables in one consistent snapshot and copies every file that `recipe_asset` references from `storage.asset_dir`. If a referenced file is missing, it stops; `--allow-missing-files` backs up without it. The archive is a plain zip: `manifest.json`, `data/<table>.jsonl` and `files/<object key>`. It doesn't need `pg_dump` and works across PostgreSQL versions.

`restore` writes into `database.url` and `storage.asset_dir`. It runs in one transaction, so a failed restore leaves the database unchanged. It migrates the database to the backup's schema revision, loads the rows, then upgrades to head, so a backup made with older code restores into newer code. `--replace` deletes every row already in the database. Files already in `storage.asset_dir` are kept.

To move the data to another machine, copy the zip there, point its `recipes.toml` at the database and asset directory, and run `recipes backup restore`. A newly created database needs no `recipes migrate` first. The importer workspace (`import/`) isn't included. The database already records which files were loaded, so new batches import correctly without it.

## Building executables

`recipes` and `recipes-server` can be built as standalone executables for Linux. The host then needs no Python, uv, Node or checkout, only PostgreSQL:

```bash
packaging/build.sh            # this machine's architecture → dist/<arch>/
packaging/build.sh arm64      # amd64, arm64, or all
```

The build runs entirely in Docker (`packaging/Dockerfile`). It compiles the web interface, then bundles the Python code, its dependencies, the interface and the migrations with PyInstaller (`packaging/recipes.spec`). `dist/<arch>/recipes` is one 57 MB file. `dist/<arch>/recipes-server/` is a folder (about 78 MB): the executable and its libraries, so it starts without unpacking anything and leaves out what only the importer uses. They need glibc 2.35 or newer: Debian 12+, Ubuntu 22.04+, or Raspberry Pi OS bookworm+. Debian 11 is too old. PyInstaller can't cross-compile, so building for the other architecture runs under QEMU (slow). If Docker can't run foreign containers yet, the script prints the one-time setup command. Building on a machine of the target architecture is faster.

On the host:

```bash
sudo install -m 755 recipes /usr/local/bin/
sudo cp -r recipes-server /opt/                           # keep the folder together
recipes --config /etc/recipes/recipes.toml config init    # then edit database.url, host, paths
recipes --config /etc/recipes/recipes.toml config check
/opt/recipes-server/recipes-server --config /etc/recipes/recipes.toml
```

[`packaging/recipes-server.service`](../packaging/recipes-server.service) is an example systemd unit, and its header lists the setup steps. Both executables accept `--config`. Without it they use the lookup order from step 2. `recipes` unpacks itself to a temporary directory on start, which takes about two seconds. For a machine with 1 GB of RAM or less, see [small-machines.md](small-machines.md).

## Troubleshooting

| Symptom | Fix |
|:--|:--|
| `No config file found` | Run `uv run recipes config init`, or pass `--config PATH` (step 2) |
| `database.url is not set` | Add `[database] url = "…"` to `recipes.toml` (step 2) |
| `unknown key …` / `must be …` | A typo or wrong type in `recipes.toml`. The message names the key. Compare with `recipes.example.toml` |
| `warning: … other users can read it` | `chmod 600 recipes.toml` |
| `connection refused` on 5432 | `docker compose up -d`; check `docker compose logs db` |
| `relation "recipe" does not exist` | Run `uv run recipes migrate` |
| Port 5432 or 8000 already in use | Change the port in `docker-compose.yml` and `database.url`, or `server.port` |
| Page loads but shows no recipes | The database is empty: run step 5 |
| Blank page, or 404 for `/` | Build the interface: `cd frontend && npm run build` |
| "Authentication is not configured" | Set `auth.password_hash` and `auth.session_secret` (step 6b) |
| Login succeeds but you're immediately asked again | Plain http with a secure cookie: set `auth.cookie_secure = false` locally |
| "Too many failed attempts" | 5 wrong passwords in 15 minutes from one address. Wait, or restart the server |
| Executable: ``GLIBC_2.35' not found`` | The host is older than Debian 12 / Ubuntu 22.04: upgrade it, or run from a checkout with `uv` |
| Importer: `Could not resolve authentication method` | Run `ant auth login` or set `anthropic.api_key`, then `extract` again |
