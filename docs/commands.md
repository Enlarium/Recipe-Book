# Commands

Every command the subprojects provide. In a checkout, prefix the Python commands with `uv run` (`uv run recipes …`, `uv run recipes-server`). The built executables take the same arguments. How to build each subproject is in [Build instructions](build-instructions.md).

## `recipes-server`

```
recipes-server [--config PATH]
```

The web server: the JSON API and, when run locally, the web page. It applies migrations first (unless `server.migrate_on_start = false`), then serves on `server.host:server.port`. Every setting comes from the [config file](configuration.md).

For development, `uv run uvicorn recipes.api.app:app --reload` restarts on every code change. It reads `./recipes.toml` too, but doesn't run migrations or serve the API docs.

## `recipes`

```
recipes [--config PATH] COMMAND …
```

The admin tool. `--config` (`-c`) goes before the command. `recipes COMMAND --help` lists each command's options.

### `recipes config`

| Command | What it does |
|:--|:--|
| `config init [PATH]` | Write a new config file (default: `--config`, or `./recipes.toml`) readable only by you, with a fresh session secret. Asks twice for the login password. Refuses to overwrite |
| `  --database-url URL` | Set `database.url` (default: the local Docker database) |
| `  --insecure-cookie` | Set `auth.cookie_secure = false`, for plain `http://localhost` |
| `  --no-password` | Leave `auth.password_hash` empty instead of asking |
| `config check` | Print the settings in use (secrets hidden), test the database connection and report the schema revision. Exits 1 if anything is wrong |

### `recipes migrate`

| Command | What it does |
|:--|:--|
| `migrate [REVISION]` | Upgrade the schema to `REVISION` (default `head`). Safe to repeat |
| `migrate --current` | Print the current revision only |
| `migrate --downgrade REVISION` | Downgrade to `REVISION` |

### `recipes import`

Ports recipe files into the database. How it works: [Importing recipes](guides/importing.md).

```
recipes import [--workspace DIR] [--rules FILE] COMMAND …
```

`--workspace` and `--rules` override `importer.workspace_dir` and `importer.rules`.

| Command | What it does |
|:--|:--|
| `scan PATH… [--batch NAME] [--no-db]` | Add files from directories or zip archives to the manifest |
| `triage [--explain] [--refresh]` | Choose a route for each file. `--explain` prints each route and its reasons; `--refresh` recomputes them all |
| `extract [--route R]… [--limit N] [--force] [--no-llm] [--workers N] [--no-db]` | Extract drafts: parsers first, then Claude. `--route` is `xlsx`, `docx`, `llm` or `agent`; `--no-llm` runs only the parsers; `--workers` sets parallel Claude requests (default 4) |
| `run PATH… [--batch NAME] [--no-llm] [--workers N] [--no-db]` | `scan` + `triage` + `extract` |
| `assemble [--group G]… [--no-db]` | Rebuild drafts, e.g. after editing ingredient aliases |
| `status` | Counts, Claude cost and failures |
| `review list [--status S]…` | List drafts, optionally only those with a status |
| `review show REF…` | Print a draft. `REF` is a draft group or part of a file name |
| `review approve REF… [--all-status S] [--force]` | Approve drafts. `--force` also approves `manual` and `not_recipe` drafts |
| `review reject REF… [--all-status S]` | Reject drafts |
| `review reroute FILE ROUTE` | Send a file down another route |
| `review ingredients` | New ingredient names and near-duplicates |
| `load [--approved-only] [--group G]… [--no-manual-assets]` | Load `ready` and `approved` drafts into the database. `--no-manual-assets` skips registering the originals of manual drafts as unattached assets |

`review` also takes `--verbose` (`-v`) and `--max-issues N` (default 3). `--no-db` means: don't consult the database.

### `recipes backup`

How backups work: [Backups](guides/backups.md).

| Command | What it does |
|:--|:--|
| `backup create [PATH] [--allow-missing-files]` | Write a self-contained zip (default `recipes-backup-<UTC time>.zip`) |
| `backup create [PATH] --database-only` | Write only the database rows, without the stored files (default `recipes-db-<UTC time>.zip`) |
| `backup info PATH [--verify]` | Show what an archive holds. `--verify` checks every checksum and row count |
| `backup restore PATH [--replace]` | Load an archive into `database.url` and `storage.asset_dir`. `--replace` deletes the rows already there |
| `backup apply EDITED --base ORIGINAL [--write] [--all]` | Write [edits made to an unpacked database-only backup](guides/backups.md#editing-a-backup-and-applying-the-changes) back to the database. Without `--write` it only lists them. `--all` lists every change, not just 20 per table |
| `backup rotate` | Write a backup into `backup.dir`, then keep only the newest `backup.keep` |

### `recipes thumbnails`

| Command | What it does |
|:--|:--|
| `thumbnails [--force]` | Make the small WebP copy of every stored photo that lacks one. The importer does this for new photos, and most browsers for the ones they upload; run it after restoring a backup. `--force` remakes existing ones |

### `recipes auth`

| Command | What it does |
|:--|:--|
| `auth hash-password` | Ask twice for the shared password and print the value for `auth.password_hash` |
| `auth new-secret` | Print a random value for `auth.session_secret` or `server.proxy_secret` |

## Web interface (`frontend/`)

Run from `frontend/` after `npm install`.

| Command | What it does |
|:--|:--|
| `npm run build` | Bundle the interface into `src/recipes/api/static/build/` |
| `npm run build:worker` | Bundle it for the Cloudflare Worker into `worker/public/`, with its `_headers` file |
| `npm run watch` | Rebuild on every save |
| `npm run typecheck` | `tsc --noEmit` |
| `npm test` | The file-preview tests (Node's test runner) |

## Worker (`worker/`)

Run from `worker/` after `npm install` (and `npm install` in `frontend/`).

| Command | What it does |
|:--|:--|
| `npm run build` | `npm run build:worker` in `frontend/` |
| `npm run dev` | Build, then run the Worker locally on http://localhost:8787 |
| `npm run deploy` | Build, then deploy with `wrangler deploy` |
| `npm run types` | Regenerate `worker-configuration.d.ts` from `wrangler.jsonc` |
| `npm run typecheck` | `types`, then `tsc --noEmit` |
| `npm test` | The Worker's unit tests |
| `npx wrangler secret put PROXY_SECRET` | Store the shared secret in Cloudflare |

## Repository scripts

| Command | What it does |
|:--|:--|
| `packaging/build.sh` | Build the standalone executables (Alpine, musl, amd64) in Docker into `dist/amd64/` |
| `uv run python scripts/seed_sample.py` | Add a few sample recipes, ingredients and tags. Skips anything that already exists by name |
| `uv run pytest` | The Python tests ([Testing](development/testing.md)) |

## Local database (Docker Compose)

| Command | What it does |
|:--|:--|
| `docker compose up -d` | Start PostgreSQL 17 on `localhost:5432` (user, password and database `recipes`) |
| `docker compose -f docker-compose.yml -f docker-compose.lowmem.yml up -d` | The same, with the small-machine settings and limits. Add `-p recipes-lowmem` for a fresh, empty database |
| `docker compose exec db psql -U recipes recipes` | SQL shell |
| `docker compose stop` | Stop the database, keep the data |
| `docker compose down -v` | Delete the database and all its data |
