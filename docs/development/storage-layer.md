# Storage layer

`src/recipes/storage/` is the only code that touches the database and the stored files. The tables themselves are described in [Database](../database.md).

| Module | Contents |
|:--|:--|
| `models.py` | SQLAlchemy models, mirroring the migrations |
| `repository.py` | Data-access functions (below) |
| `db.py` | Engine and session factory from `database.url` and the pool settings |
| `migrate.py` | Applying and inspecting migrations |
| `files.py` | Stored files under `storage.asset_dir` and their thumbnails: the stand-in for object storage |

`recipes.storage` loads its submodules on first use, so importing it is cheap ([Small machines](../deployment/small-machines.md#what-makes-it-fit)).

## Repository functions

`recipes.storage.repository` provides plain functions that take a SQLAlchemy `Session`. The caller owns the transaction.

**Recipes**

- `create_recipe(session, RecipeSpec(...))`, `get_recipe`, `list_recipes`, `update_recipe`, `archive_recipe`, `set_recipe_tags`.

**Search**

`search_recipes` and `count_recipes` take a `SearchCriteria`:

- The name query (`query`) splits into words that AND together. Case and accents are ignored on both sides. Each word matches as a substring of the name, or, from four letters on, a name word within one Levenshtein edit (two from eight letters). This uses the `fuzzystrmatch` and `unaccent` extensions.
- Tags (`tag_ids`) OR within a category and AND across categories.
- Required ingredients AND together. Rejected ingredients exclude a recipe only when used as a default option. Optional ingredients need at least `min_optional` matches.
- Total-time ranges (`time_ranges`) OR together; `max_total_minutes` is an upper bound.
- Units (`unit_ids`) OR together.
- A parent tag or ingredient matches its descendants (`tag_descendants`, `ingredient_descendants`).
- With a `seed`, the order is random but stable for that seed.

**Ingredients, tags and units**

- `resolve_ingredient` looks up a name or alias. `create_ingredient`, `update_ingredient`, `get_ingredients`, `list_ingredients`.
- `merge_ingredients(session, keep_id, merge_ids)` moves every recipe option, child and alias of the merged ingredients to the kept one, adds the merged names as its aliases, then deletes them. If a recipe line ends up offering the same ingredient twice, only the first (the default) is kept.
- `create_tag`, `update_tag`, `tag_recipe`, `list_tags`, `get_tag_category`.
- `create_unit`, `update_unit`, `list_units`.
- `ingredient_recipe_counts`, `tag_recipe_counts`, `unit_recipe_counts`: the number of active recipes using each item. A parent's count includes its children's recipes, the same rule search uses.
- An update may not make an item its own parent or the parent of one of its ancestors.

**Files**

- `register_asset`, `attach_asset`, `get_asset`, `list_orphan_assets`, `recipe_thumbnails`.

**Constraints**

- `check_constraints(session)` runs the deferred checks immediately instead of at commit.
- `NotFound` is raised for unknown ids.

## Changing the schema

1. Add a migration in `src/recipes/migrations/versions/` (next number, `down_revision` set to the previous one).
2. Update `models.py` to match.
3. Update [Database](../database.md).
4. `uv run pytest`: `alembic check` fails if the models and migrations disagree, and `tests/test_migrations.py` runs every migration up and down.
