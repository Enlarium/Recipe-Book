# Local setup

From a fresh checkout to a running database with recipes in it, the API, and the web interface in your browser. Locally, one process (`recipes-server`) serves both the API and the page:

```
browser ──HTTP──▶ recipes-server (FastAPI) ──SQL──▶ PostgreSQL 17 (Docker)
                   ├─ /api/*   JSON API (login required)
                   └─ /        static web interface
                   assets/     stored original files
```

If something goes wrong, see [Troubleshooting](troubleshooting.md).

## 1. Prerequisites

| Tool | Why | Check |
|:--|:--|:--|
| [uv](https://docs.astral.sh/uv/) | Installs Python ≥ 3.12 and the project's dependencies | `uv --version` |
| Docker with Compose | Runs PostgreSQL | `docker compose version` |
| Node.js ≥ 20 with npm | Builds the web interface | `node --version` |
| `ant` CLI or an Anthropic API key | *Only* for importing PDFs and photos | `ant --version` |

You don't need to install Python yourself: `uv` downloads the right version and builds `.venv/` the first time you run `uv run`.

## 2. Write the config file

```bash
uv run recipes config init --insecure-cookie
```

This asks twice for the household login password and writes `./recipes.toml`, readable only by you, with the password's hash and a fresh session secret. `--insecure-cookie` sets `auth.cookie_secure = false`, which plain `http://localhost` needs. Every key is described in [Configuration](configuration.md).

## 3. Start PostgreSQL

```bash
docker compose up -d
docker compose ps           # wait for "db" to be running
```

This starts `postgres:17` on `localhost:5432`, with user, password and database all `recipes`, matching the default `database.url`. Data is kept in the `pgdata` Docker volume, so it survives restarts.

## 4. Build the schema

```bash
uv run recipes migrate
uv run recipes migrate --current   # should print: 0004
```

This creates every table, constraint and index, and the reference data (units and tag categories). It only applies migrations the database doesn't have yet, so you can run it again at any time. `recipes-server` also runs it on every start. What it builds: [Database](database.md).

## 5. Fill the database

Pick one or both.

**Sample data (fastest):**

```bash
uv run python scripts/seed_sample.py
```

This adds a few recipes, ingredients and tags. It's safe to repeat: it skips anything that already exists by name.

**The real recipe collection:**

```bash
uv run recipes import run recipes/Recipes.zip --no-llm   # spreadsheets and Word files: free
ant auth login                                           # then PDFs and photos, with Claude
uv run recipes import extract
uv run recipes import review list --status review
uv run recipes import load
```

The whole process is in [Importing recipes](guides/importing.md).

> **Current state of this checkout:** 233 drafts are already loaded. The 118 PDF and photo files (`llm` and `agent` routes) failed because no Claude credentials were set. After you log in, running `extract`, then reviewing the drafts, then `load` will pick them up.

## 6. Build the web interface

```bash
cd frontend
npm install
npm run build               # → ../src/recipes/api/static/build/
cd ..
```

While working on the interface, run `npm run watch` instead: it rebuilds on every save. More: [Build instructions](build-instructions.md#web-interface).

## 7. Start the server

```bash
uv run recipes-server
```

Open http://localhost:8000 and log in with the password from step 2. Using the interface: [Web interface](guides/web-interface.md).

To reach the server from other devices on your network, set `server.host = "0.0.0.0"`. Over anything but localhost, put it behind HTTPS and keep `auth.cookie_secure = true`. While working on the Python code, `uv run uvicorn recipes.api.app:app --reload` restarts on every change (it doesn't run migrations).

Quick check from the terminal:

```bash
curl -s -c /tmp/cookies -H 'Content-Type: application/json' \
     -d '{"password": "…"}' localhost:8000/api/login     # 204 and a cookie
curl -s -b /tmp/cookies 'localhost:8000/api/recipes?limit=1'
```

## 8. Run the tests (optional)

```bash
uv run pytest
```

They use a separate `recipes_test` database; yours isn't touched. More: [Testing](development/testing.md).

## Day to day

```bash
docker compose up -d                # start the database
uv run recipes-server               # applies new migrations, then serves
uv run recipes backup create        # a backup of the database and stored files
```

Stopping and resetting:

```bash
docker compose stop                 # stop the database, keep the data
docker compose down -v              # delete the database and all its data
rm -rf import/ assets/              # also clear importer state and stored originals (back up first!)
```

If you reset only the database, also delete `import/` and `assets/` before you import again, or the importer will think those files are already loaded.

SQL shell: `docker compose exec db psql -U recipes recipes`. Backups: [Backups](guides/backups.md). Every other command: [Commands](commands.md).
