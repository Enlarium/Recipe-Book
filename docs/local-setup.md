# Running the recipe database and frontend locally

This guide takes you from a fresh checkout to a running database with recipes in it, the API, and the web interface in your browser.

Right now the "frontend" is the test interface (`src/recipes/api/static/`). The FastAPI backend serves it at `/`, so one process runs both the API and the page. The planned Cloudflare Worker frontend doesn't exist yet.

```
browser ──HTTP──▶ uvicorn (FastAPI) ──SQL──▶ PostgreSQL 17 (Docker)
                   ├─ /api/*   JSON API
                   └─ /        static test page
                   assets/     original files (stand-in for object storage)
```

## 1. Prerequisites

| Tool | Why | Check |
|:--|:--|:--|
| [uv](https://docs.astral.sh/uv/) | Installs Python ≥ 3.12 and the project's dependencies | `uv --version` |
| Docker with Compose | Runs PostgreSQL | `docker compose version` |
| `ant` CLI or an Anthropic API key | *Only* for importing PDFs and photos | `ant --version` |

You don't need to install Python yourself. `uv` downloads the right version and builds `.venv/` the first time you run `uv run`.

## 2. Configure the environment

```bash
cd recipes
cp .env.example .env        # optional: a record of the defaults below
export DATABASE_URL=postgresql+psycopg://recipes:recipes@localhost:5432/recipes
```

Nothing loads `.env` automatically. Export the variables in each shell, or source the file with `set -a; . ./.env; set +a`.

| Variable | Default | Used by |
|:--|:--|:--|
| `DATABASE_URL` | *(required)* | API, migrations, importer `load`, seed script |
| `ASSET_DIR` | `assets` | Where originals are copied (object-storage stand-in) |
| `IMPORT_DIR` | `import` | Importer state: manifest, extractions, drafts |
| `IMPORT_RULES` | `import_rules.toml` | Folder rules and ingredient aliases |
| `IMPORT_MODEL` | `claude-opus-5-5` | Claude model for PDF and photo extraction |
| `ANTHROPIC_API_KEY` | — | Alternative to `ant auth login` |
| `TEST_DATABASE_URL` | `DATABASE_URL` | Tests create and drop `<dbname>_test` next to it |

Relative paths resolve against the current directory, so run every command from the repository root.

## 3. Start PostgreSQL

```bash
docker compose up -d
docker compose ps           # wait for "db" to be running
```

This starts `postgres:17` on `localhost:5432` with user, password and database all set to `recipes`. Data is kept in the `pgdata` Docker volume, so it survives restarts.

If something else is already using port 5432, change the left side of the mapping in `docker-compose.yml` (for example `"5433:5432"`) and use the same port in `DATABASE_URL`.

## 4. Build the schema

```bash
uv run alembic upgrade head
uv run alembic current      # should print: 0003 (head)
```

The migrations create every table, constraint and index, and add the reference data: units and tag categories. You can run the command again at any time. It only applies migrations the database doesn't have yet. See [schema.md](schema.md) for the design.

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
uv run python -m recipes.importer run recipes/Recipes.zip --no-llm

# PDFs and photos go to Claude. Log in first, then extract them
ant auth login              # or: export ANTHROPIC_API_KEY=...
uv run python -m recipes.importer extract --limit 5      # cheap first live check
uv run python -m recipes.importer extract                # the rest; failed files are retried

uv run python -m recipes.importer status                 # counts, Claude cost, failures
uv run python -m recipes.importer review list --status review
uv run python -m recipes.importer review show <group>
uv run python -m recipes.importer review approve <group> # or edit import/drafts/<group>.json first
uv run python -m recipes.importer load                   # writes 'ready' + 'approved' drafts to the DB
```

The importer remembers every file by its SHA-256, so running it again on a new batch only processes files it hasn't seen. See the README's *Importing recipes* section for how files are routed and the spreadsheet conventions.

> **Current state of this checkout:** 233 drafts are already loaded. The 118 PDF and photo files (`llm` and `agent` routes) failed because no Claude credentials were set. After you log in, running `extract`, then reviewing the drafts, then `load` will pick them up.

## 6. Run the API and frontend

```bash
uv run uvicorn recipes.api.app:app --reload --port 8000
```

| URL | What |
|:--|:--|
| http://localhost:8000 | Web interface: search by name, filter by tags, view a recipe |
| http://localhost:8000/docs | Interactive API docs (Swagger UI) |
| http://localhost:8000/api/recipes?q=chili | Raw JSON search |
| http://localhost:8000/api/tags | Tags grouped by category |

`--reload` restarts the server when Python files change. Edits to `static/index.html` and `static/app.js` show up on a browser refresh. To reach the server from other devices on your network, add `--host 0.0.0.0`.

Quick check from the terminal:

```bash
curl -s 'localhost:8000/api/recipes?limit=1'
```

## 7. Run the tests (optional)

```bash
uv run pytest         # uv installs the dev dependencies (pytest) automatically
```

The tests drop and recreate `recipes_test` in the same PostgreSQL instance. Your `recipes` database isn't touched.

## Day-to-day

```bash
docker compose up -d                          # start the DB
export DATABASE_URL=postgresql+psycopg://recipes:recipes@localhost:5432/recipes
uv run alembic upgrade head                   # after pulling new migrations
uv run uvicorn recipes.api.app:app --reload --port 8000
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
uv run python -m recipes.backup create                  # writes recipes-backup-<UTC time>.zip
uv run python -m recipes.backup create ~/backups/r.zip  # or name the file
uv run python -m recipes.backup info r.zip --verify     # contents; checks every checksum
uv run python -m recipes.backup restore r.zip           # into an empty database (no schema yet)
uv run python -m recipes.backup restore r.zip --replace # overwrite a database that has data
```

`create` reads all tables in one consistent snapshot and copies every file that `recipe_asset` references from `$ASSET_DIR`. If a referenced file is missing, it stops; `--allow-missing-files` backs up without it. The archive is a plain zip: `manifest.json`, `data/<table>.jsonl` and `files/<object key>`. It doesn't need `pg_dump` and works across PostgreSQL versions.

`restore` writes into `$DATABASE_URL` and `$ASSET_DIR`. It runs in one transaction, so a failed restore leaves the database unchanged. It migrates the database to the backup's schema revision, loads the rows, then upgrades to head, so a backup made with older code restores into newer code. `--replace` deletes every row already in the database. Files already in `$ASSET_DIR` are kept.

To move the data to another machine, copy the zip there, set `DATABASE_URL` and `ASSET_DIR`, and run `restore`. A newly created database needs no `alembic upgrade` first. The importer workspace (`import/`) isn't included. The database already records which files were loaded, so new batches import correctly without it.

## Troubleshooting

| Symptom | Fix |
|:--|:--|
| `DATABASE_URL is not set` | Export it in this shell (step 2) |
| `connection refused` on 5432 | `docker compose up -d`; check `docker compose logs db` |
| `relation "recipe" does not exist` | Run `uv run alembic upgrade head` |
| Port 5432 or 8000 already in use | Change the port in `docker-compose.yml` and `DATABASE_URL`, or pass `--port` to uvicorn |
| Page loads but shows no recipes | The database is empty: run step 5 |
| Importer: `Could not resolve authentication method` | Run `ant auth login` or set `ANTHROPIC_API_KEY`, then `extract` again |
