# Storage Schema (Stage 1)

The authoritative schema is `src/recipes/migrations/versions/`. `src/recipes/storage/models.py` mirrors it, and `alembic check` (also run in the tests) fails if the two drift apart.

## Entities

```
tag_category 1──* tag *──* recipe            (via recipe_tag)
                  tag ──parent──> tag

recipe 1──* recipe_configuration 1──* configuration_ingredient_position
                                          1──* configuration_ingredient_option ──> ingredient
                                                                               ──> unit
recipe 1──* recipe_instruction
recipe ──default_configuration_id──> recipe_configuration   (must be one of its own)
recipe ──source_id──> recipe_asset          (the original document)
recipe_asset ──recipe_id (nullable)──> recipe

ingredient ──parent──> ingredient
ingredient 1──* ingredient_alias
```

- **Configuration**: one way to make the recipe, e.g. "12 cookies" or "24 cookies". Each configuration has its own ingredient list, so quantities don't have to scale proportionally. Instructions belong to the recipe and are shared by all of its configurations.
- **Position**: one ingredient line in a configuration, ordered by `sort_order`.
- **Option**: one ingredient that can fill a position. Exactly one option per position is the default (`is_default`); the rest are substitutions.
- **Asset**: metadata for a file in object storage. The file itself is never stored in Postgres. `recipe_id` is nullable so that originals can be uploaded before a recipe is extracted from them.

## Decisions beyond the README

| Topic | Decision |
|:--|:--|
| `recipe.source_id` | FK to `recipe_asset.id` (`ON DELETE SET NULL`). |
| Tag category | `tag.category_id` → `tag_category`. The 7 README categories are seeded by migration `0002`. |
| `unit_type` | Postgres enum: `mass, volume, count, length, temperature, other`. Common units are seeded by `0002`. |
| Rating | `recipe.rating` SMALLINT 1–5, nullable. |
| Name uniqueness | Ingredient names, ingredient aliases (each case-insensitive), and tag names within a category are unique. Recipe names are not unique, so two recipes can share a name. |
| Deletes | Archiving (`is_archived`) is the normal path. Hard-deleting a recipe cascades to its configurations, positions, options, instructions and tag links. Its assets are kept and unlinked (`SET NULL`). Ingredients, units, tags and categories that are still in use cannot be deleted (`RESTRICT`). |
| Hierarchy cycles | The schema rejects only self-parenting. Descendant queries use a recursive `UNION`, so they still terminate if a longer cycle is ever created. |
| Timestamps | `created_at`/`updated_at` default to `now()`. A trigger sets `recipe.updated_at` on every update. |

## Constraints that need more than a CHECK

- **The default configuration belongs to the same recipe.** `recipe_configuration` has `UNIQUE (id, recipe_id)`, and `recipe (default_configuration_id, id)` references it through a composite FK. The FK is `DEFERRABLE INITIALLY DEFERRED` because recipe and configuration reference each other.
- **Exactly one default option per position.**
  - "At most one" is a partial unique index on `position_id WHERE is_default`. It is checked immediately, so to change the default, clear the old one before setting the new one.
  - "At least one" is a deferred constraint trigger (`check_position_default_option`) that runs at commit. A position and its options can therefore be inserted in any order within one transaction.
- **Sort orders.** They are unique per configuration (positions) and per recipe (instructions). These checks are deferred so items can be reordered by swapping values.

Deferred checks run at `COMMIT`. To surface them earlier, `repository.check_constraints(session)` runs them immediately.

## Indexes

| Index | Purpose |
|:--|:--|
| `ix_recipe_name_lower` | Case-insensitive name lookup |
| `ix_recipe_active` (partial, `NOT is_archived`) | Exclude archived recipes |
| `ix_recipe_default_configuration_id` | Configuration lookup |
| `ix_recipe_configuration_recipe_id` | Configurations for a recipe |
| `ix_configuration_ingredient_position_configuration_id` | Ingredient lines for a configuration |
| `ix_configuration_ingredient_option_position_id` | Substitutions |
| `ix_configuration_ingredient_option_ingredient_id` | Recipes using an ingredient |
| `uq_ingredient_alias_alias_lower` | Ingredient normalization |
| `ix_ingredient_parent_id`, `ix_tag_parent_id` | Child lookup |
| `recipe_tag` PK `(recipe_id, tag_id)`, `ix_recipe_tag_tag_id` | Lookups in both directions |
| `ix_recipe_asset_recipe_id` | Files for a recipe |

## Data access

`recipes.storage.repository` provides plain functions that take a SQLAlchemy `Session`. The caller owns the transaction. The main entry points are:

- `create_recipe(session, RecipeSpec(...))` and `get_recipe`.
- `list_recipes`, `update_recipe`, `archive_recipe`.
- `resolve_ingredient` (looks up a name or alias) and `ingredient_descendants`.
- `create_tag`, `tag_recipe`, `tag_descendants`.
- `register_asset`, `attach_asset`, `list_orphan_assets`.

- `search_recipes` / `count_recipes` take a `SearchCriteria`:
  - The name query (`query`) splits into words that AND together. Case and accents are ignored on both sides. Each word matches as a substring of the name, or, from four letters on, a name word within one Levenshtein edit (two from eight letters). This uses the `fuzzystrmatch` and `unaccent` extensions, enabled by migration `0004`.
  - Tags OR within a category and AND across categories. Selecting two seasons finds recipes in either; a season plus a category needs both.
  - Required ingredients AND together; rejected ingredients exclude a recipe only when used as a default option.
  - Total-time ranges (`time_ranges`) OR together.
  - Units (`unit_ids`) OR together.
- `ingredient_recipe_counts`, `tag_recipe_counts`, `unit_recipe_counts`: the number of active recipes using each item. A parent's count includes its children's recipes, the same rule search uses.
- `update_ingredient`, `update_tag`, `create_unit`/`update_unit`: edits behind the web interface's list tabs. A parent may not be the item itself or one of its descendants.
- `merge_ingredients(session, keep_id, merge_ids)`:
  - Moves every recipe option, child and alias of the merged ingredients to the kept one, and adds the merged names as its aliases.
  - Then deletes the merged ingredients.
  - If a recipe line ends up offering the same ingredient twice, only the first (the default) is kept.
