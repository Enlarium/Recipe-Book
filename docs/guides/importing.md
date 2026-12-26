# Importing recipes

`recipes import` ports recipe files (xlsx, docx, PDF, photos) into the database. It is meant to be re-run whenever new recipes arrive: files are tracked by SHA-256, so a new batch only processes files it has never seen. Every subcommand and option is listed in [Commands](../commands.md#recipes-import).

## A typical run

```bash
ant auth login                           # or set anthropic.api_key; only needed for PDFs and photos
recipes import run recipes/Recipes.zip   # scan + triage + extract + draft
recipes import status                    # counts, Claude cost, failures
recipes import review list --status review
recipes import review show chili         # read one draft
recipes import review approve chili      # or edit import/drafts/chili.json first
recipes import load                      # loads 'ready' and 'approved' drafts
```

To try the free parsers first, add `--no-llm` to `run`. Later, `recipes import extract --limit 5` makes a cheap first live check of the Claude tiers, and `recipes import extract` does the rest; failed files are retried.

Re-running any step is safe: Claude responses are cached, and drafts that were approved, rejected or loaded are left alone.

## The steps

1. **scan**: adds files from folders or zip archives to the manifest, by checksum.
2. **triage**: chooses a route for each file (`triage --explain` prints the reasons).
3. **extract**: runs the parser or Claude call for each route and validates the result.
4. **assemble**: groups the extractions into one draft per recipe and normalizes ingredient names.
5. **review**: a person looks at the drafts that need it.
6. **load**: writes `ready` and `approved` drafts to the database and stores their originals.

## Routes

| Route | Used for | Cost |
|:--|:--|:--|
| `xlsx` | Spreadsheets with ingredient tables (`qty \| unit \| ingredient \| cal \| total`) and/or the original recipe in column A | free |
| `docx` | Word documents with ingredient lines and steps | free |
| `llm` | PDFs (text or scanned) and photos: one Claude call | about cents per file |
| `agent` | Layouts the parsers can't trust (several sheets, more than `triage.max_versions` versions, PDFs over `triage.max_pdf_pages` pages, pictures in documents): a higher-effort Claude call that sees the parser's attempt | more |
| `manual` | Unsupported formats and folders marked `route = "manual"`; the originals are stored as unattached assets | a person |
| `skip` | Folders marked `skip = true` | – |

## Validation and draft statuses

Every draft is validated. A deterministic or `llm` draft that fails is escalated once to the `agent` tier. If it still fails, or Claude asks for a person, it goes to the `manual` queue.

Drafts that pass but need a human look are `review`: files merged by name, two recipes in one sheet, an ambiguous default. The rest are `ready`. Files that turn out not to be recipes are `not_recipe`. Reviewing sets `approved` or `rejected`, and loading sets `loaded`.

## Spreadsheet conventions

- Each ingredient table is a configuration, and **the rightmost table is the default**.
- Column A's original recipe becomes an "Original" configuration.
- A table stacked below another with different ingredients (a sauce, a side) is merged into that version.
- Quantity 0 drops the ingredient from that version.
- Calorie columns are ignored.
- A remark in the ingredient table or list without an amount ("can add nuts", "use large stock pot") goes to the recipe's notes. A row ending in a colon ("Added to soup:") heads the rows below it.
- Steps that were cut at a line width are joined again, and what follows a "Notes" heading becomes notes, not steps.
- If the first row is already an ingredient, the file name is the title. A title that has nothing in common with the file name is flagged for review.

## Ingredient lines

`normalize.py` reads these the same way in tables, lists and documents:

| Written | Read as |
|:--|:--|
| `4 (6-ounce) skinless, boneless chicken thighs, cubed` | 4 × skinless boneless chicken thighs; preparation: cubed; note: 6-ounce |
| `cherry or grape tomatoes` | cherry tomatoes, or grape tomatoes |
| `2 T chopped fresh or 2 tsp dried oregano` | 2 tbsp fresh oregano, or 2 tsp dried oregano |
| `1-1/2 cups`, `1 and 1/2 cups` | 1.5 c |
| `1 tablespoon plus 1 teaspoon oil` | 4 tsp oil, with the original amount as a note |
| `1/2 and 1/2`, `half & half` | half-and-half |
| `28-oz cans diced tomatoes` in a table with `1`, `ea` | 1 can tomatoes; preparation: diced; note: 28-oz |
| `butter--I use 1/4 cup` | butter; note: I use 1/4 cup |

A name that still looks misread (only adjectives, starting with an amount, stray punctuation) sets the draft to `review`.

## Collection rules

Knowledge specific to the collection lives in [`import_rules.toml`](../../import_rules.toml) (path: `importer.rules`):

| Section | Meaning |
|:--|:--|
| `[folders."NAME"]` | Matches a folder of that name anywhere in a file's path, ignoring case. Keys: `category` (adds a Recipe category tag), `archived = true` (import, then archive), `skip = true`, `route = "manual"` |
| `[triage]` | `max_pdf_pages` (6) and `max_versions` (3): past these, a file goes to the `agent` tier |
| `[ingredient_aliases]` | `"spelling" = "Canonical name"`, applied before fuzzy matching |

`recipes import review ingredients` lists new ingredient names and near-duplicates. Add an alias, run `recipes import assemble`, and every draft picks it up.

## Where state lives

| Path | Contents |
|:--|:--|
| `importer.workspace_dir` (`import/`) | `manifest.jsonl`, unpacked archives, per-file extractions, drafts (`drafts/<group>.json`), the cache of Claude responses |
| `storage.asset_dir` (`assets/`) | The originals, named by checksum, and photo thumbnails |

The database also records which files were loaded, so new batches import correctly even without the workspace. If you reset the database but keep `import/`, delete `import/` and `assets/` before importing again, or the importer will think those files are already loaded.

## On a small machine

Importing (Claude calls, opening Office files, making thumbnails) takes far more memory and CPU than serving. Run large batches on a bigger machine and move the data with a [backup](backups.md#moving-data-to-another-machine), or use `--workers 1` on the small one.

## Code

| Module (`src/recipes/importer/`) | Role |
|:--|:--|
| `scan.py` | Manifest entries and file features |
| `triage.py` | Routes |
| `extract/` | `xlsx.py`, `docx.py` parsers; `llm.py` Claude tiers |
| `pipeline.py` | Extraction with escalation, and assembly of drafts |
| `group.py` | Groups files that hold the same recipe, by normalized name |
| `draft.py` | The draft JSON model |
| `validate.py` | Whether a draft is loadable, needs a look, or must escalate |
| `normalize.py` | Units, quantities, ingredient lines and names |
| `load.py` | Writes drafts through the storage layer, one transaction per group |
| `rules.py`, `workspace.py` | `import_rules.toml`, and the on-disk state |
| `cli.py`, `arguments.py` | The commands; `arguments.py` must stay cheap to import |
