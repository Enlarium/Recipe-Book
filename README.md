# Recipe Organizer

A household recipe collection, turned from a folder of spreadsheets, Word documents, PDFs and photos into one consistent, searchable database.

- **Import** the original files. Spreadsheets and Word documents are parsed directly; PDFs and photos are read by Claude. Every recipe keeps a link to its original.
- **Search** by name (typos and accents forgiven), and filter by season, category, equipment, ingredients (required, rejected or optional), total time and units. Results come in a random order, so a search doubles as "pick something for me".
- **Edit** recipes in place: ingredients with substitutions, separate configurations for different batch sizes, steps, tags, rating and times. Manage the ingredients, tags and units on their own tabs.
- **Attach** files to recipes: upload documents and photos, mark the one a recipe came from, choose its display image, and clean up files nothing uses.
- **Back up** the database and every stored file to a zip, on a schedule.

## How it fits together

```
browser ──https──> Cloudflare Worker ──tunnel──> recipes-server ──> PostgreSQL
                   (the web page)                (JSON API)    └──> stored files
```

| Part | Directory | Technology |
|:--|:--|:--|
| Web interface | `frontend/` | Plain TypeScript, bundled by esbuild |
| Worker | `worker/` | Cloudflare Worker: serves the page, forwards `/api/*` |
| Server and admin tool | `src/recipes/` | Python, FastAPI, SQLAlchemy, Alembic |
| Database | `src/recipes/migrations/` | PostgreSQL 17 |
| Packaging | `packaging/` | PyInstaller executables `recipes` and `recipes-server` (Alpine, amd64), OpenRC service |

The household shares one password. Optionally, [anyone can look around without it](docs/interface.md#looking-without-the-password) and only editing asks for it. All settings live in one TOML file. Production runs on a 1 GB Oracle Cloud VM.

## Quick start

Needs [uv](https://docs.astral.sh/uv/), Docker and Node.js ≥ 20.

```bash
docker compose up -d                                   # PostgreSQL on localhost:5432
uv run recipes config init --insecure-cookie           # writes ./recipes.toml; asks for a password
uv run recipes migrate
uv run python scripts/seed_sample.py                   # a few sample recipes
(cd frontend && npm install && npm run build)
uv run recipes-server                                  # http://localhost:8000
```

The full walkthrough is in [Local setup](docs/local-setup.md).

## Documentation

**Design**

- [Requirements](docs/design/requirements.md): what the project is for
- [Architecture](docs/design/architecture.md): components and constraints
- [Roadmap](docs/design/roadmap.md): stages and their status

**Using it**

- [Local setup](docs/local-setup.md): from checkout to a running system
- [Web interface](docs/interface.md): everything the interface does and how to use it
- [Importing recipes](docs/guides/importing.md): porting the original files
- [Backups](docs/guides/backups.md): creating, rotating and restoring
- [Troubleshooting](docs/troubleshooting.md)

**Reference**

- [Commands](docs/commands.md): every command of every subproject
- [Configuration](docs/configuration.md): the `recipes.toml` file
- [HTTP API](docs/api.md): endpoints and search rules
- [Database](docs/database.md): tables, constraints, indexes, reference data

**Building and deploying**

- [Build instructions](docs/build-instructions.md): each subproject, and the standalone executables
- [Platform](docs/platform.md): where each part runs
- [Server installation](docs/deployment/server.md): executables and OpenRC on Alpine
- [Small machines](docs/deployment/small-machines.md): fitting in 512 MB
- [Cloudflare deployment](docs/deployment/cloudflare.md): the Worker and the tunnel

**Development**

- [Storage layer](docs/development/storage-layer.md): data-access functions, changing the schema
- [Testing](docs/development/testing.md)
