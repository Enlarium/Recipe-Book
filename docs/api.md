# HTTP API

`recipes-server` serves a JSON API under `/api`. The web interface uses nothing else. With `server.api_docs = true`, the generated OpenAPI description is at `/openapi.json` and an interactive version at `/docs`.

Request and response shapes are defined in `src/recipes/api/schemas.py`. Request bodies reject unknown fields (422).

## Authentication

| Endpoint | Description |
|:--|:--|
| `POST /api/login` `{"password": "…"}` | 204 and a session cookie, or 401. Five failed logins per 15 minutes from one client → 429 |
| `POST /api/logout` | 204; clears the cookie |
| `GET /api/session` | 204 when logged in, 401 when not |
| `GET /api/health` | `{"status": "ok"}`; no login needed |

Every other route requires the session cookie. It is HttpOnly, `SameSite=Strict`, signed with HMAC-SHA256 using `auth.session_secret`, and valid for 90 days. Nothing is stored on the server, so changing the secret logs out every session. Without `auth.password_hash` and `auth.session_secret`, protected routes answer 503.

Behind the Cloudflare Worker, `server.proxy_secret` adds a check in front of all of this: see [Cloudflare deployment](deployment/cloudflare.md).

## Reading

| Endpoint | Description |
|:--|:--|
| `GET /api/recipes?…` | Search → `{total, items}` ([below](#searching)) |
| `GET /api/recipes/{id}` | Full recipe: configurations, ingredient lines with substitutions, instructions, tags, source files |
| `GET /api/tags` | Tags grouped by category |
| `GET /api/ingredients?q=…` | Ingredient autocomplete by name or alias |
| `GET /api/ingredients?id=…&id=…` | Ingredients by id |
| `GET /api/units` | Units of measure |
| `GET /api/assets/{id}` | A stored file: images and PDFs inline, other types as downloads. The checksum is the `ETag`, so a repeat request can get `304` |
| `GET /api/assets/{id}/thumbnail` | A photo's small WebP copy, or the photo itself if there is none (`recipes thumbnails` makes them) |

## Searching

`GET /api/recipes` returns `{total, items}`: the number of matches and one page of recipe summaries. Archived recipes are left out. All filters combine with AND.

| Parameter | Meaning |
|:--|:--|
| `q` | Words that must all appear in the name, in any order, ignoring case and accents ("gulyas" finds "Gulyás"). Each word matches as a substring, or, from four letters on, as a whole name word with a typo: one edit under eight letters, two from eight on. `thai bique` finds "Thai Shrimp Bisque" |
| `tag` (repeatable) | OR within a tag category, AND across categories: "Winter or Fall" and "Crockpot". A parent tag matches its children |
| `ingredient` (repeatable) | Required: used as any option, default or substitution, in any configuration. A parent ingredient matches its children. Several AND together |
| `exclude_ingredient` (repeatable) | Rejected: not used as a *default* option in any configuration. A recipe that lists it only as a substitution still matches |
| `optional_ingredient` (repeatable) + `min_optional` | Uses at least `min_optional` (default 1) of them |
| `time` (repeatable) | Total time (preparation + cooking + resting) in minutes: `low-high`, `low-` or `-high`. A recipe matches if it falls in any of the ranges |
| `max_minutes` | Total time at most this many minutes |
| `unit` (repeatable) | Uses any of these units |
| `seed` | Random order, stable for the seed, so pages don't overlap. Without it, results sort by name |
| `limit`, `offset` | Paging: `limit` 1–200 (default 50), `offset` ≥ 0 |

Recipes without recorded times never match `time` or `max_minutes`.

"Random selection of recipes that fulfil a set of tags" is this search with a `seed`: the interface sends a new seed for each search and keeps it while paging.

## Editing recipes

Each of these answers with the whole recipe as it now stands, like `GET /api/recipes/{id}`.

| Endpoint | Description |
|:--|:--|
| `POST /api/recipes` `{"name": …}` | Create a recipe with only a name and one empty default configuration, "Original" (201). Names need not be unique |
| `PATCH /api/recipes/{id}` | Change name, description, notes, rating, times, default configuration and/or tags (`tag_ids` replaces them). Fields left out stay |
| `PUT /api/recipes/{id}/instructions` `{"instructions": […]}` | Replace the steps, in order |
| `PUT /api/recipes/{id}/configurations/{cid}` | Change a configuration's name, description and servings; `make_default` makes it the default. With `ingredients`, replace its lines |
| `POST /api/recipes/{id}/configurations` | Add a configuration (201). Without `ingredients`, `copy_from` copies the lines of another |
| `DELETE /api/recipes/{id}/configurations/{cid}` | Delete a configuration. 409 for the last one; the default moves to another |

An ingredient line is `{option, substitutions, line_notes}`. Each option names an `ingredient_id`, or an `ingredient_name` that is created if it doesn't exist yet, plus optional `quantity`, `unit_id`, `preparation` and notes.

Deleting recipes isn't supported yet.

## Managing ingredients, tags and units

The list tabs of the interface use `/api/manage/*`. Each item comes with `recipe_count`: the number of active recipes that use it, a parent's count including its children's recipes.

| Endpoint | Description |
|:--|:--|
| `GET /api/manage/ingredients` | Every ingredient, with aliases, parent and count |
| `POST /api/manage/ingredients` `{name, description, parent_id, aliases}` | Create one (201) |
| `PATCH /api/manage/ingredients/{id}` | Change one; `aliases` replaces them |
| `POST /api/manage/ingredients/merge` `{keep_id, merge_ids}` | Move every recipe line, child and alias of the merged ingredients to the kept one, add their names as its aliases, then delete them |
| `GET /api/manage/tags?category=NAME` | The tags of one category |
| `POST /api/manage/tags` `{category, name, description, parent_id}` | Create one (201) |
| `PATCH /api/manage/tags/{id}` `{name, description, parent_id}` | Change one |
| `GET /api/manage/units` | Every unit |
| `POST /api/manage/units` `{name, abbreviation, unit_type}` | Create one (201) |
| `PATCH /api/manage/units/{id}` | Change one |

A parent may not be the item itself or one of its descendants. Invalid changes, such as a duplicate name, answer 422 with a message; unknown ids answer 404.

## Errors

| Status | When |
|:--|:--|
| 401 | Not logged in, or a wrong password |
| 403 | `server.proxy_secret` is set and the request doesn't carry it |
| 404 | Unknown id |
| 409 | Deleting a recipe's last configuration |
| 422 | Invalid parameters or body |
| 429 | Too many failed logins |
| 503 | Authentication isn't configured |
