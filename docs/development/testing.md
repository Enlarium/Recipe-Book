# Testing

## Python

```bash
docker compose up -d     # the tests need PostgreSQL
uv run pytest            # uv installs the dev dependencies automatically
```

The tests drop and recreate a `<database>_test` database (`recipes_test` by default) next to the database in `./recipes.toml`'s `database.url`. The real database isn't touched. Two test-only environment variables override this: `TEST_RECIPES_CONFIG` (another config file) and `TEST_DATABASE_URL` (the URL itself).

| File | Covers |
|:--|:--|
| `test_migrations.py` | Migrations up and down; models match migrations (`alembic check`) |
| `test_constraints.py` | Each database constraint rejects invalid data |
| `test_repository.py`, `test_search.py`, `test_catalog.py` | The storage layer, search, and the list-tab functions |
| `test_files.py` | Uploading, linking, the display image and deleting files |
| `test_api.py`, `test_auth.py`, `test_proxy.py` | The HTTP API, login, and the Worker guard |
| `test_concurrency.py` | Many requests at once, on one thread and a small connection pool |
| `test_config.py`, `test_cli.py` | The config file and the `recipes` command. `test_cli.py` also fails if building the argument parser loads a heavy library |
| `test_backup.py` | Backup, restore and rotation |
| `test_backup_apply.py` | Applying edits of a backup: merging with live changes, conflicts, constraints, undo |
| `test_importer_parsing.py`, `test_importer_pipeline.py` | The importer. The Claude tiers are tested with mocks only |

## Web interface and Worker

```bash
cd frontend && npm test && npm run typecheck
cd worker && npm test && npm run typecheck
```

`frontend/` tests the in-browser file previews and the content of the printed recipe; `worker/` tests the Worker's rules.
