# Database

The layout of the PostgreSQL database at migration `0004`, in enough detail to rebuild it. The authoritative definition is the migrations in `src/recipes/migrations/versions/`. `src/recipes/storage/models.py` mirrors them, and `alembic check` (run in the tests) fails if the two drift apart. How code reads and writes these tables is in [Storage layer](development/storage-layer.md).

## Overview

```
tag_category 1──* tag *──* recipe            (via recipe_tag)
                  tag ──parent──> tag

recipe 1──* recipe_configuration 1──* configuration_ingredient_position
                                          1──* configuration_ingredient_option ──> ingredient
                                                                               ──> unit
recipe 1──* recipe_instruction
recipe ──default_configuration_id──> recipe_configuration   (must be one of its own)
recipe ──source_id──> recipe_asset          (the original document)
recipe ──image_id──> recipe_asset           (the display image)
recipe_asset ──recipe_id (nullable)──> recipe

ingredient ──parent──> ingredient
ingredient 1──* ingredient_alias
```

- **Configuration**: one way to make a recipe, such as "12 cookies" or "24 cookies". Each has its own ingredient list, so quantities don't have to scale proportionally. Instructions belong to the recipe and are shared by all of its configurations.
- **Position**: one ingredient line in a configuration, ordered by `sort_order`.
- **Option**: one ingredient that can fill a position. Exactly one option per position is the default (`is_default`). The others are substitutions.
- **Asset**: metadata for a stored file. The file itself is never stored in PostgreSQL. `recipe_id` is nullable so originals can be stored before a recipe is extracted from them.

## Common conventions

- Every `id` is `UUID PRIMARY KEY DEFAULT gen_random_uuid()` (except `recipe_tag`, which has a composite key).
- `is_archived` is `BOOLEAN NOT NULL DEFAULT false`. Archiving is the normal way to remove a recipe, ingredient or tag.
- `created_at` / `updated_at` are `TIMESTAMPTZ NOT NULL DEFAULT now()`.
- Name columns have a `CHECK (btrim(name) <> '')` so they can't be empty or blank.

## Extensions and types

| Object | Definition | Since |
|:--|:--|:--|
| `unit_type` | `ENUM ('mass', 'volume', 'count', 'length', 'temperature', 'other')` | `0001` |
| `fuzzystrmatch` | Extension: Levenshtein distance, for typo-tolerant name search | `0004` |
| `unaccent` | Extension: accent-insensitive name search | `0004` |

Both extensions ship with PostgreSQL (contrib) and are trusted, so the database owner can enable them without being a superuser.

## Tables

Columns are `NOT NULL` only where marked **yes**.

### `tag_category`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `name` | TEXT | yes | `UNIQUE` (`uq_tag_category_name`) |
| `description` | TEXT | | |

### `tag`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `name` | TEXT | yes | Not blank |
| `category_id` | UUID | yes | → `tag_category.id`, `ON DELETE RESTRICT` |
| `description` | TEXT | | |
| `parent_id` | UUID | | → `tag.id`, `ON DELETE RESTRICT`; `CHECK (parent_id <> id)` |
| `is_archived` | BOOLEAN | yes | Default `false` |

Unique index `uq_tag_category_id_name_lower` on `(category_id, lower(name))`: tag names are unique within a category, ignoring case.

### `unit`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `name` | TEXT | yes | `UNIQUE` (`uq_unit_name`) |
| `abbreviation` | TEXT | yes | `UNIQUE` (`uq_unit_abbreviation`) |
| `unit_type` | `unit_type` | yes | |

### `ingredient`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `name` | TEXT | yes | Canonical name; not blank |
| `description` | TEXT | | |
| `parent_id` | UUID | | → `ingredient.id`, `ON DELETE RESTRICT`; `CHECK (parent_id <> id)` |
| `is_archived` | BOOLEAN | yes | Default `false` |

Unique index `uq_ingredient_name_lower` on `lower(name)`.

### `ingredient_alias`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `ingredient_id` | UUID | yes | → `ingredient.id`, `ON DELETE CASCADE` |
| `alias` | TEXT | yes | Alternative name; not blank |

Unique index `uq_ingredient_alias_alias_lower` on `lower(alias)`.

### `recipe`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `name` | TEXT | yes | Not blank. Not unique: two recipes may share a name |
| `description` | TEXT | | |
| `notes` | TEXT | | |
| `preparation_time_seconds` | INTEGER | | `>= 0` |
| `cooking_time_seconds` | INTEGER | | `>= 0` |
| `resting_time_seconds` | INTEGER | | `>= 0` |
| `default_configuration_id` | UUID | | With `id`, → `recipe_configuration (id, recipe_id)`; see below |
| `source_id` | UUID | | → `recipe_asset.id`, `ON DELETE SET NULL`: the original document |
| `image_id` | UUID | | → `recipe_asset.id`, `ON DELETE SET NULL`: the chosen display image. Empty: the first attached file with `source_type` `photo`, if any |
| `created_at` | TIMESTAMPTZ | yes | Default `now()` |
| `updated_at` | TIMESTAMPTZ | yes | Default `now()`; set by trigger on every update |
| `is_archived` | BOOLEAN | yes | Default `false` |
| `rating` | SMALLINT | | `BETWEEN 1 AND 5` |

### `recipe_configuration`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `recipe_id` | UUID | yes | → `recipe.id`, `ON DELETE CASCADE` |
| `name` | TEXT | yes | Not blank |
| `description` | TEXT | | |
| `servings` | NUMERIC | | `> 0` |

`UNIQUE (id, recipe_id)` (`uq_recipe_configuration_id_recipe_id`) is the target of the recipe's default-configuration key.

### `configuration_ingredient_position`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `configuration_id` | UUID | yes | → `recipe_configuration.id`, `ON DELETE CASCADE` |
| `sort_order` | INTEGER | yes | `>= 0` |
| `notes` | TEXT | | |

`UNIQUE (configuration_id, sort_order)` (`uq_position_configuration_id_sort_order`), `DEFERRABLE INITIALLY DEFERRED`.

### `configuration_ingredient_option`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `position_id` | UUID | yes | → `configuration_ingredient_position.id`, `ON DELETE CASCADE` |
| `ingredient_id` | UUID | yes | → `ingredient.id`, `ON DELETE RESTRICT` |
| `preparation` | TEXT | | Minced, diced, softened… |
| `quantity` | NUMERIC | | `>= 0` |
| `unit_id` | UUID | | → `unit.id`, `ON DELETE RESTRICT` |
| `is_default` | BOOLEAN | yes | Default `false` |
| `notes` | TEXT | | |

### `recipe_instruction`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `recipe_id` | UUID | yes | → `recipe.id`, `ON DELETE CASCADE` |
| `sort_order` | INTEGER | yes | `>= 0` |
| `instruction` | TEXT | yes | Plain text; not blank |
| `notes` | TEXT | | |

`UNIQUE (recipe_id, sort_order)` (`uq_recipe_instruction_recipe_id_sort_order`), `DEFERRABLE INITIALLY DEFERRED`.

### `recipe_tag`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `recipe_id` | UUID | yes | → `recipe.id`, `ON DELETE CASCADE` |
| `tag_id` | UUID | yes | → `tag.id`, `ON DELETE CASCADE` |

Primary key `(recipe_id, tag_id)`.

### `recipe_asset`

| Column | Type | Not null | Notes |
|:--|:--|:--|:--|
| `id` | UUID | yes | Primary key |
| `recipe_id` | UUID | | → `recipe.id`, `ON DELETE SET NULL` |
| `object_key` | TEXT | yes | Storage key, `UNIQUE` (`uq_recipe_asset_object_key`) |
| `original_filename` | TEXT | | |
| `content_type` | TEXT | | MIME type |
| `file_size_bytes` | BIGINT | | `>= 0` |
| `checksum` | TEXT | | File integrity hash |
| `source_type` | TEXT | | `original document…` (imported), `photo`, or `attachment` (uploaded in the web interface; the importer still reads such a file if it is given one) |
| `description` | TEXT | | |
| `created_at` | TIMESTAMPTZ | yes | Default `now()` |

## Rules that need more than a CHECK

**The default configuration belongs to the same recipe.** `recipe (default_configuration_id, id)` references `recipe_configuration (id, recipe_id)` through the composite key `fk_recipe_default_configuration`. It is `DEFERRABLE INITIALLY DEFERRED` because a recipe and its configurations reference each other. It is created after both tables, together with `fk_recipe_source_id`.

**Exactly one default option per position.**

- At most one: the partial unique index `uq_configuration_ingredient_option_one_default` on `position_id WHERE is_default`. It is checked immediately, so to change the default, clear the old one before setting the new one.
- At least one: the function `check_position_default_option()`, run by two deferred constraint triggers at commit:
  - `position_has_default_option`: `AFTER INSERT ON configuration_ingredient_position`
  - `option_keeps_position_default`: `AFTER INSERT OR UPDATE OR DELETE ON configuration_ingredient_option`

  For each affected position that still exists, it raises `check_violation` (constraint name `position_has_one_default_option`) unless exactly one option has `is_default`. A position and its options can be inserted in any order within one transaction.

**Sort orders** are unique per configuration (positions) and per recipe (instructions). These checks are deferred, so items can be reordered by swapping values.

**`updated_at`.** The function `set_updated_at()` sets `NEW.updated_at := now()`, run by the trigger `recipe_set_updated_at` `BEFORE UPDATE ON recipe FOR EACH ROW`.

Deferred checks run at `COMMIT`. `repository.check_constraints(session)` runs them immediately.

## Deleting

Archiving is the normal path. A hard-deleted recipe cascades to its configurations, positions, options, instructions and tag links. Its assets are kept and unlinked (`SET NULL`). Ingredients, units, tags and categories that are still in use can't be deleted (`RESTRICT`).

## Hierarchies

Ingredients and tags form trees through `parent_id`. The schema rejects only self-parenting; the storage layer refuses a parent that is the item's own descendant. Descendant queries use a recursive `UNION`, so they still end if a longer cycle is ever created. A search for a parent matches its children.

## Indexes

| Index | Columns | Purpose |
|:--|:--|:--|
| `ix_recipe_name_lower` | `recipe (lower(name))` | Case-insensitive name lookup |
| `ix_recipe_active` | `recipe (is_archived) WHERE NOT is_archived` | Exclude archived recipes |
| `ix_recipe_default_configuration_id` | `recipe (default_configuration_id)` | Configuration lookup |
| `ix_recipe_configuration_recipe_id` | `recipe_configuration (recipe_id)` | Configurations of a recipe |
| `ix_configuration_ingredient_position_configuration_id` | `configuration_ingredient_position (configuration_id)` | Ingredient lines of a configuration |
| `ix_configuration_ingredient_option_position_id` | `configuration_ingredient_option (position_id)` | Substitutions |
| `ix_configuration_ingredient_option_ingredient_id` | `configuration_ingredient_option (ingredient_id)` | Recipes using an ingredient |
| `uq_ingredient_name_lower` | `ingredient (lower(name))`, unique | Canonical names |
| `ix_ingredient_parent_id` | `ingredient (parent_id)` | Child ingredients |
| `uq_ingredient_alias_alias_lower` | `ingredient_alias (lower(alias))`, unique | Ingredient normalization |
| `ix_ingredient_alias_ingredient_id` | `ingredient_alias (ingredient_id)` | Aliases of an ingredient |
| `uq_tag_category_id_name_lower` | `tag (category_id, lower(name))`, unique | Tag names within a category |
| `ix_tag_parent_id` | `tag (parent_id)` | Child tags |
| `recipe_tag` primary key | `(recipe_id, tag_id)` | Tags of a recipe |
| `ix_recipe_tag_tag_id` | `recipe_tag (tag_id)` | Recipes with a tag |
| `ix_recipe_asset_recipe_id` | `recipe_asset (recipe_id)` | Files of a recipe |

## Reference data

Seeded by migrations, so every database starts with them.

**Tag categories** (`0002`): Ingredient, Season, Equipment, Rating, Recipe category. `0005` dropped Preparation time and Cooking time, with their tags: times are stored as minutes on the recipe.

**Units** (name, abbreviation):

| Type | `0002` | `0003` |
|:--|:--|:--|
| mass | gram g, kilogram kg, milligram mg, ounce oz, pound lb | |
| volume | milliliter ml, liter l, teaspoon tsp, tablespoon tbsp, cup c, fluid ounce fl oz, pint pt, quart qt, gallon gal | |
| count | piece pc, clove, can, package pkg, slice | jar, bottle, box, bag, envelope, bunch, head, stalk, sprig, stick, strip, sheet, cube, ear, leaf, square |
| length | inch in, centimeter cm | |
| temperature | degree Fahrenheit °F, degree Celsius °C | |
| other | pinch, dash | handful, drop, scoop |

Units without an abbreviation shown use their name as the abbreviation.

## Migrations

| Revision | Change |
|:--|:--|
| `0001` | Every table, constraint, index and trigger above |
| `0002` | Tag categories and common units |
| `0003` | More count units seen in imported recipes |
| `0004` | `fuzzystrmatch` and `unaccent` extensions |

`recipes migrate` applies them ([Commands](commands.md#recipes-migrate)). `recipes-server` also applies them on start unless `server.migrate_on_start = false`.
