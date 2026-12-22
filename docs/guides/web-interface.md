# Web interface

The interface is a single page (`frontend/`, plain TypeScript bundled by esbuild). It is desktop-only and always uses the light cream palette. The visual baseline is the mockups in `interface/` (desktop screens; the `_mobile` variants aren't built). It talks to the server only through the [HTTP API](../api.md).

Locally, open http://localhost:8000 after starting `recipes-server` ([Local setup](../local-setup.md)). Log in with the household's shared password. **Exit** in the header logs out.

## Tabs

The header has six tabs: **Recipes · Categories · Seasons · Equipment · Ingredients · Units**. Every page keeps its state in the URL (`#/search?…`, `#/recipe/<id>?config=<id>`, `#/<tab>?q=&sort=`), so reloading or going back returns to the same view.

## Searching

The Recipes tab is a search page with a filter sidebar:

- a name search, tolerant of typos and accents
- seasons, categories and equipment: several choices in one group mean "any of these"
- ingredients, each marked required, rejected or optional, with how many of the optional ones a recipe must use
- total time ranges (30 minutes or less, 30 minutes–1 hour, 1–2 hours, 2–4 hours, over 4 hours), combined with OR
- units, set from the Units tab

Results come in a random order: each new search reshuffles, and scrolling down loads more in the same order. That shuffled list is the random selection of recipes that fit the filters. Each result shows a small photo thumbnail. The exact matching rules are in [HTTP API → Searching](../api.md#searching).

## A recipe

The recipe page shows the ingredients, the instructions, the source files and a configuration selector (for example "12 cookies" or "24 cookies").

Clicking a source file opens it in an in-page viewer. Images can be rotated and zoomed, and PDFs open in a frame. Spreadsheets, Word documents and text files are read by the browser itself (`frontend/src/preview/`), so the server only sends the file.

## Editing a recipe

- **Right-click** a section to edit it in place: the name and description, a step, an ingredient line with its substitutions, the notes, the tags, the rating-and-times pill in the top bar, or the configuration button (or a configuration in its menu).
- **Click the empty space** at the end of a list (ingredients, instructions, the configuration menu) to add an entry.
- **Enter** or **Ctrl+Enter** saves, **Escape** cancels. A left click outside an open editor closes it if nothing changed, and otherwise flashes it: it never saves or discards on its own.
- **Shift+right-click** still opens the browser's own menu.

An ingredient name that doesn't exist yet is created when the line is saved.

**Create New** on the search page asks only for a name (it starts with whatever is in the search box). Saving creates the recipe with one empty configuration, "Original", and opens it, ready to fill in by editing. Another recipe with the same name is allowed.

## The list tabs

Categories, Seasons, Equipment, Ingredients and Units each show a sidebar with a name search, a sort menu (by name or by number of recipes) and **Create New**, and a card per item with the number of active recipes that use it. A parent's count includes its children's recipes.

- **Click** a card to open the recipe search filtered by that item.
- **Right-click** a card to edit it in place: name, description and parent; aliases on ingredients (one row per alias); abbreviation and type on units.
- On the **Ingredients** tab, select several cards and **merge** them into one. Everything that used the merged ingredients moves to the one kept, and their names become its aliases.

## Developing the interface

Build and watch commands are in [Build instructions](../build-instructions.md#web-interface). Source layout:

| Path | Contents |
|:--|:--|
| `frontend/src/main.ts`, `router.ts` | Start-up and hash routes |
| `frontend/src/views/` | Login, search, recipe, recipe editing, list tabs (`catalog.ts`) |
| `frontend/src/preview/` | In-browser readers for xlsx and docx (own zip and XML reader, no dependency) |
| `frontend/src/api.ts`, `types.ts` | API calls and their types |
| `frontend/test/` | Preview tests (`npm test`) |
