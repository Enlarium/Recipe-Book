# Recipe Organizer

Our goal is to take a collection of recipes and build a more consistent, searchable database out of them.

These recipes may be in Excel, Word, PDF, or image formats to start out with. We want to port all information in these recipes into the new format, but also keep an optional reference to the original data in the new data.

We want to build a tagging system that tags each recipe by the:
- ingredients
- season
- preparation/cook time,
- category
- required tools (i.e. crockpot)
- user rating (1-5 stars)

The user should be able to search for recipes, filter those search results by tags, and get a random selection of recipes that fulfill a set of tags. Tags can be required, rejected, or optional, and the user should be able to declare how many optional tags the recipe must fulfill to be a candidate.

Ingredients may have substitutions. Ingredients may also be required for the recipe in differing amounts (for instance, making 6 vs 12 servings) which may not necessarily be proportionally scaled.

The implementation goal here is simplicity.

A search for a parent ingredient will also return all of its children.

## Architectural Overview

This application will be impemented using a conventional client-server architecture.

The frontend server will be written using HTML, CSS, and Typescript, to be displayed as a hosted website. This portion will be responsible for recipe browsing, searching, filtering, and editing.

The frontend will communicate with the backend server via an HTTPS / REST + JSON API. The backend server will be responsible for defining the API, business logic search , and random selection. The frontend will be deployed as a Cloudflare Worker.

The backend will communicate with a PostgreSQL database containing the data for each recipe. The backend will also communicate with file storage to access the original documents for each recipe, as well as images and attachments referenced by the database. The backend will be deployed in a VM.

- The frontend must remain stateless and communicate with the backend over HTTPS.
- Use PostgreSQL as the authoritative source of structured recipe data.
- Use object storage for original files and recipe attachments.
- Store references to files in PostgreSQL, not the files themselves.
- Keep all database access behind the backend API.
- Use database migrations to manage schema changes.
- Avoid making the frontend aware of the underlying database structure.

## Data

Favor archiving over deleting recipes, ingredients, and tags.

### Recipe Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| name | TEXT | Yes | Recipe name |
| description | TEXT | No | Short description |
| notes | TEXT | No | Additional notes |
| preparation_time_seconds | INTEGER | No | Active preparation time |
| cooking_time_seconds | INTEGER | No | Cooking time |
| resting_time_seconds | INTEGER | No | Resting time |
| default_configuration_id | UUID | No | Default serving configuration |
| source_id | UUID | No | Original recipe source |
| created_at | TIMESTAMPTZ | Yes | Creation timestamp |
| updated_at | TIMESTAMPTZ | Yes | Last modification timestamp |
| is_archived | BOOLEAN | Yes | Whether the recipe is archived |
| rating | SMALLINT | NO | User rating of the recipe |

### Ingredients Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| name | TEXT | Yes | Canonical ingredient name |
| description | TEXT | No | Short description |
| parent_id | UUID | No | Parent ingredient |
| is_archived | BOOLEAN | Yes | Whether the recipe is archived |

Each recipe ingredient should reference a canonical ingredient ID.

### Ingredient Aliases

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| ingredient_id | UUID | Yes | Canonical ingredient |
| alias | TEXT | Yes | Alternative name |

### Units Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| name | TEXT | Yes | Unit name |
| abbreviation | TEXT | Yes | Unit abbreviation |
| unit_type | ENUM | Yes | Mass, volume, count, etc. |

Each recipe unit should reference a canonical unit ID.

### Recipe Configuration Table

A specific configuration of a recipe.

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| recipe_id | UUID | Yes | Parent recipe |
| name | TEXT | Yes | Configuration name |
| description | TEXT | No | Description |
| servings | NUMERIC | No | Number of servings |

### Configuration Ingredient Position Table

Represents the ingredient position within a configuration.

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| configuration_id | UUID | Yes | Configuration |
| sort_order | INTEGER | Yes | Display order |
| notes | TEXT | No | Additional information |

### Configuration Ingredient Option Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| position_id | UUID | Yes | Configuration ingredient position |
| ingredient_id | UUID | Yes | Canonical ingredient |
| preparation | TEXT | No | Minced, diced, softened, etc. |
| quantity | NUMERIC | No | Amount |
| unit_id | UUID | No | Measurement unit |
| is_default | BOOLEAN | Yes | Whether this is the default option |
| notes | TEXT | No | Additional information |

The first/default ingredient is identified using is_default = TRUE. The remaining records represent substitutions.

### Recipe Instructions Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| recipe_id | UUID | Yes | Parent recipe |
| sort_order | INTEGER | Yes | Instruction order |
| instruction | TEXT | Yes | Instruction text |
| notes | TEXT | No | Additional information |

Associate instructions with the recipe rather than individual configurations.

Recipe instructions sometimes include temperatures, timers, or ingredient references. Plain text is sufficient here.

### Tag Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| name | TEXT | Yes | Tag name |
| category | TEXT | Yes | Tag category |
| description | TEXT | No | Description |
| parent_id | UUID | No | Parent tag |
| is_archived | BOOLEAN | Yes | Whether the recipe is archived |

Possible categories:
- Ingredient
- Season
- Preparation time
- Cooking time
- Equipment
- Rating
- Recipe category

### Tag Category Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| name | TEXT | Yes | Category name |
| description | TEXT | No | Description |

### Recipe Tag Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| recipe_id | UUID | Yes | Recipe |
| tag_id | UUID | Yes | Tag |

### Recipe Asset Table

| Field | Type | Required | Description |
|:--|:--|:--|:--|
| id | UUID | Yes | Primary key |
| recipe_id | UUID | No | Associated recipe |
| object_key | TEXT | Yes | Object storage key |
| original_filename | TEXT | No | Original filename |
| content_type | TEXT | No | MIME type |
| file_size_bytes | BIGINT | No | File size |
| checksum | TEXT | No | File integrity hash |
| source_type | TEXT | No | Original document, photograph, attachment, etc. |
| description | TEXT | No | Human-readable description |
| created_at | TIMESTAMPTZ | Yes | Upload timestamp |

The recipe_id should be nullable because we may want to upload original documents before we've successfully extracted and associated their contents with a recipe.

### Constraints

| Table | Constraint |
|:--|:--|
| Recipe | Name cannot be empty |
| Recipe | Preparation, cooking, and resting times cannot be negative |
| Recipe | Default configuration must belong to the same recipe |
| Ingredient | Parent cannot reference itself |
| Unit | Name and abbreviation should be unique |
| Configuration | Recipe must exist |
| Configuration | Servings must be positive when specified |
| Configuration Ingredient | Sort order must be valid |
| Ingredient Option | Quantity cannot be negative |
| Ingredient Option | Exactly one default option per ingredient position |
| Tags | Parent cannot reference itself |
| Recipe Tags | Unique recipe/tag combination |
| Recipe Sources | Object key must be unique |
| Recipe | is_archived | Exclude archived recipes |
| Recipe | LOWER(name) | Case-insensitive name lookup |
| Ingredient Alias | LOWER(alias) | Ingredient normalization |
| Ingredient Option | ingredient_id | Find recipes using an ingredient |
| Recipe Tag | (recipe_id, tag_id) | Recipe/tag lookup |
| Recipe File | recipe_id | Find associated files |

### Indexing

| Table | Index | Purpose |
|:--|:--|:--|
| Recipe | name | Recipe name lookup |
| Recipe | default_configuration_id | Configuration lookup |
| Configuration | recipe_id | Find configurations for recipe |
| Configuration Ingredient | configuration_id | Find recipe ingredients |
| Ingredient Option | recipe_ingredient_id | Find substitutions |
| Ingredient Option | ingredient_id | Find recipes using an ingredient |
| Recipe Tags | tag_id | Find recipes by tag |
| Recipe Tags | recipe_id | Find tags assigned to a recipe |
| Tags | parent_id | Find child tags |
| Recipe Sources | recipe_id | Find original documents |

## UUIDs

Use PostgreSQL-generated UUIDs through gen_random_uuid().

## File Storage

- Upload files to object storage first.
- Store their metadata in PostgreSQL.
- Allow files to exist without an associated recipe.
- Never automatically delete files when a recipe is archived.
- Handle orphaned uploads through an administrative cleanup process.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Docker. For a full walkthrough (database, import, API and frontend), see [docs/local-setup.md](docs/local-setup.md).

```bash
docker compose up -d                       # PostgreSQL 17 on localhost:5432
uv run recipes config init --insecure-cookie   # writes ./recipes.toml; asks for the login password
uv run recipes migrate                     # apply migrations
uv run pytest                              # tests use a separate <db>_test database
```

### Configuration

All settings live in one TOML file, `recipes.toml`. [`recipes.example.toml`](recipes.example.toml) lists every key. The programs don't read environment variables. They look for the file in this order: `--config PATH`, `./recipes.toml`, `~/.config/recipes/recipes.toml`, `/etc/recipes/recipes.toml`. Relative paths in the file resolve against the file's own directory. The file holds the password hash, the session secret and optionally an Anthropic API key, so keep it `chmod 600`. `recipes config init` writes it that way, and the programs warn if it's readable by others. `recipes config check` prints the settings in use, with secrets hidden, and tests the database connection.

| Section | Keys |
|:--|:--|
| `[database]` | `url` (required) |
| `[storage]` | `asset_dir` (`assets`) |
| `[server]` | `host` (`127.0.0.1`), `port` (`8000`), `migrate_on_start` (`true`), `proxy_secret` (empty: no check) |
| `[auth]` | `password_hash`, `session_secret`, `cookie_secure` (`true`) |
| `[importer]` | `workspace_dir` (`import`), `rules` (`import_rules.toml`), `model` (`claude-opus-5-5`) |
| `[anthropic]` | `api_key` (empty: use `ant auth login`) |

### Executables

The project builds two standalone executables. Neither needs Python on the host:

| Executable | What it does |
|:--|:--|
| `recipes-server` | The web interface and JSON API. It applies migrations on start, then serves on `server.host:server.port` |
| `recipes` | The admin tool: `config init\|check`, `migrate`, `import …`, `backup …`, `auth hash-password\|new-secret` |

In a checkout, `uv run recipes …` and `uv run recipes-server` run the same code.

### Web interface

```bash
uv run python scripts/seed_sample.py       # optional: a few sample recipes and tags (idempotent)
cd frontend && npm install && npm run build && cd ..   # TypeScript → src/recipes/api/static/build/
uv run recipes-server                      # http://localhost:8000 (server.host/port in recipes.toml)
```

Open http://localhost:8000 and log in with the shared password. The interface (`frontend/`, plain TypeScript bundled by esbuild) has two landscape pages: a search page with a filter sidebar, and a recipe page with ingredients, instructions, source files and a configuration selector. Spreadsheets, Word files and text files open in an inline viewer; the browser reads them itself (`frontend/src/preview/`), so the server only sends the file. Search results come back in a random order: each new search reshuffles, and scrolling down loads more in the same order.

Existing recipes are edited on the recipe page. **Right-click** a section to edit it in place: the name and description, a step, an ingredient line (with its substitutions), the notes, the tags, the rating-and-times pill in the top bar, or the configuration button (or a configuration in its menu). **Click the empty space** at the end of a list (ingredients, instructions, the configuration menu) to add an entry. Enter or Ctrl+Enter saves, Escape cancels, and Shift+right-click still opens the browser's own menu. An ingredient name that doesn't exist yet is created when the line is saved. Creating new recipes is not supported yet.

Every data route requires the session cookie that `POST /api/login` sets (HttpOnly, SameSite=Strict, signed with `auth.session_secret`, valid 90 days). Changing the secret logs everyone out. Without `auth.password_hash` and `auth.session_secret`, the API answers 503. The page uses only the JSON API:

| Endpoint | Description |
|:--|:--|
| `POST /api/login` `{"password": …}` · `POST /api/logout` · `GET /api/session` | Session cookie; 5 failed logins per 15 min per client → 429 |
| `GET /api/recipes?q=&tag=&ingredient=&exclude_ingredient=&optional_ingredient=&min_optional=&max_minutes=&seed=&limit=&offset=` | Search → `{total, items}` (see below) |
| `GET /api/recipes/{id}` | Full recipe: configurations, ingredients with substitutions, instructions, source files |
| `GET /api/tags` | Tags grouped by category |
| `GET /api/ingredients?q=` / `?id=<id>&id=…` | Ingredient autocomplete by name or alias / lookup by id |
| `GET /api/assets/{id}` | A stored file (images and PDFs inline, other types as downloads) |
| `GET /api/assets/{id}/thumbnail` | A photo's small WebP copy (`recipes thumbnails` makes them), or the photo itself if there is none |
| `GET /api/units` | Units of measure |
| `PATCH /api/recipes/{id}` | Change name, description, notes, rating, times, default configuration and/or tags (`tag_ids` replaces them); fields left out stay |
| `PUT /api/recipes/{id}/instructions` `{"instructions": […]}` | Replace the steps, in order |
| `PUT /api/recipes/{id}/configurations/{cid}` | Change a configuration's name, description and servings; with `ingredients`, replace its lines. An option names an `ingredient_id`, or an `ingredient_name` that is created if unknown |
| `POST /api/recipes/{id}/configurations` | Add a configuration, optionally copying the lines of another (`copy_from`) |
| `DELETE /api/recipes/{id}/configurations/{cid}` | Delete a configuration (409 for the last one; the default moves to another) |

Every edit answers with the whole recipe as it now stands, like `GET /api/recipes/{id}`.

Search filters, all combined with AND:

- `q`: words that must all appear in the name, in any order, ignoring case and accents ("gulyas" finds "Gulyás"). Each word matches as a substring, or, from four letters on, as a whole name word with a typo (one edit under eight letters, two from eight on), so `thai bique` finds "Thai Shrimp Bisque".
- `tag`: OR within a tag category, AND across categories ("Winter or Fall" and "Crockpot"). A parent tag matches its children.
- `ingredient` (required): used as any option, default or substitution, in any configuration. A parent ingredient matches its children.
- `exclude_ingredient` (rejected): not used as a *default* option in any configuration. A recipe that only lists it as a substitution still matches.
- `optional_ingredient` + `min_optional` (default 1): uses at least that many of them.
- `max_minutes`: preparation + cooking + resting time is at most this. Recipes with no times recorded are left out.
- `seed`: random order, stable for the seed so pages don't overlap. Without it, results sort by name.

The schema design is described in [docs/schema.md](docs/schema.md).

### Backups

```bash
recipes backup create backup.zip          # database rows + stored originals
recipes backup restore backup.zip         # into an empty DB; --replace to overwrite
```

One zip holds every table (as JSON lines) and every file in `storage.asset_dir` that the database references, so it works for backups and for moving the data elsewhere. A restore migrates to the backup's schema revision, loads the rows, and upgrades to head. See [docs/local-setup.md](docs/local-setup.md#day-to-day).

### Importing recipes

`recipes import` ports recipe files (xlsx, docx, PDF, photos) into the database. It is meant to be re-run whenever new recipes arrive: files are tracked by SHA-256, so a new batch only processes files it has never seen.

```bash
ant auth login                      # or set anthropic.api_key; only needed for PDFs/photos
recipes import run recipes/Recipes.zip   # scan + triage + extract + draft
recipes import status                    # counts, Claude cost, failures
recipes import review list --status review
recipes import review show chili         # read one draft
recipes import review approve chili      # or edit import/drafts/chili.json first
recipes import load                      # loads 'ready' and 'approved' drafts
```

How a file is handled is decided per file by `triage` (`triage --explain` prints the reasons):

| Route | Used for | Cost |
|:--|:--|:--|
| `xlsx` | Spreadsheets with ingredient tables (`qty \| unit \| ingredient \| cal \| total`) and/or the original recipe in column A | free |
| `docx` | Word documents with ingredient lines and steps | free |
| `llm` | PDFs (text or scanned) and photos: one Claude call | ~cents per file |
| `agent` | Layouts the parsers can't trust (several sheets, >3 versions, long PDFs, pictures in documents): a higher-effort Claude call that sees the parser's attempt | more |
| `manual` | Unsupported formats and folders marked `route = "manual"`; originals are stored as unattached assets | person |
| `skip` | Folders marked `skip = true` | – |

Every draft is validated. A deterministic or `llm` draft that fails validation is escalated once to the `agent` tier; if it still fails, or Claude asks for a person, it goes to the `manual` queue. Drafts that pass but need a human look (files merged by name, two recipes in one sheet, an ambiguous default) are `review`; the rest are `ready`.

Spreadsheet conventions: each ingredient table is a configuration and **the rightmost table is the default**. Column A's original recipe becomes an "Original" configuration. A table stacked below another with different ingredients (a sauce, a side) is merged into that version; quantity 0 drops the ingredient from that version. Calorie columns are ignored.

Collection-specific knowledge lives in [`import_rules.toml`](import_rules.toml): folder meanings (category tag, archive, skip, manual) and ingredient aliases. `review ingredients` lists new ingredient names and near-duplicates; add an alias, run `assemble`, and every draft picks it up.

State lives in `importer.workspace_dir` (default `import/`): `manifest.jsonl`, unpacked archives, per-file extractions, drafts, and a cache of Claude responses. Originals are copied to `storage.asset_dir` (default `assets/`), the stand-in for object storage (`recipes.storage.files`).

### Deploying

```bash
packaging/build.sh amd64                  # or arm64, or all → dist/<arch>/recipes, dist/<arch>/recipes-server/
```

The build runs in Docker (`packaging/Dockerfile`). It bundles the TypeScript interface and the migrations with PyInstaller. The executables need glibc 2.35 or newer: Debian 12+, Ubuntu 22.04+, or Raspberry Pi OS bookworm+. A foreign architecture builds under QEMU. To set up a host, copy `recipes` and the `recipes-server/` folder, and write `/etc/recipes/recipes.toml` with `recipes config init`. [`packaging/recipes-server.service`](packaging/recipes-server.service) is an example systemd unit, and its header lists the setup commands. PostgreSQL runs separately on the host. For a machine with 1 GB of RAM or less (such as an OCI E2.1.Micro), see [docs/small-machines.md](docs/small-machines.md).

On the public internet, the web interface runs as a Cloudflare Worker (`worker/`). The Worker serves the page and forwards `/api/*` to recipes-server through a Cloudflare Tunnel, so the VM opens no inbound ports. `server.proxy_secret` makes the server answer only the Worker. Setup: [docs/cloudflare.md](docs/cloudflare.md).

## Stages

## Stage 1: Storage

1. Design the storage schema
2. Implement the storage schema in Python

## Stage 2: Interface Testing

3. Design a minimal web interface for viewing the stored data
4. Implement the web interface

## Stage 3: Porting

5. Implement tools to port a large, varied body of existing recipes to the unified storage

## Stage 4: Interface Finalization

6. Design an extended web interface, with the ability to search, filter, and randomly select recipes fulfilling certain criteria
7. Implement the extended interface