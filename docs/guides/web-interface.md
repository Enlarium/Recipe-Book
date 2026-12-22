# Web interface

The interface is a single page (`frontend/`, plain TypeScript bundled by esbuild). It always uses the light cream palette. The visual baseline is the mockups in `interface/`: the desktop screens from 1024 pixels wide, and the `_mobile` variants below that (see [Phones and narrow windows](#phones-and-narrow-windows)). It talks to the server only through the [HTTP API](../api.md).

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

Results come in a random order: each new search reshuffles, and scrolling down loads more in the same order. That shuffled list is the random selection of recipes that fit the filters. Each result shows a small photo thumbnail. **Show archived recipes** at the bottom of the sidebar searches the archived recipes instead, with the same filters; a filter on an archived tag shows as a chip. The exact matching rules are in [HTTP API → Searching](../api.md#searching).

## A recipe

The recipe page shows the ingredients, the instructions, the source files and a configuration selector (for example "12 cookies" or "24 cookies").

Clicking a source file opens it in an in-page viewer. Images can be rotated and zoomed, and PDFs open in a frame. Spreadsheets, Word documents and text files are read by the browser itself (`frontend/src/preview/`), so the server only sends the file.

**Archive** at the bottom right hides the recipe from search, after asking. On an archived recipe the button reads **Restore**, and an Archived pill sits by the name and in the top bar. Restoring also brings back any archived ingredient or tag the recipe uses. Archived recipes can still be opened and edited.

## Editing a recipe

- **Right-click** a section to edit it in place: the name and description, a step, an ingredient line with its substitutions, the notes, the tags, the rating-and-times pill in the top bar, or the configuration button (or a configuration in its menu).
- **Click the empty space** at the end of a list (ingredients, instructions, the configuration menu) to add an entry.
- **Enter** or **Ctrl+Enter** saves, **Escape** cancels. A left click outside an open editor closes it if nothing changed, and otherwise flashes it: it never saves or discards on its own.
- **Shift+right-click** still opens the browser's own menu.

An ingredient name that doesn't exist yet is created when the line is saved.

The tags editor has a search box for each of Category, Season and Equipment. Focus a box to see its tags, type to narrow them, and press Enter or click to add one; × or Backspace in an empty box removes a tag. When nothing matches, **Create ‘…’** adds a new tag (shown dashed), which is created when you save. Typing the name of an archived tag brings it back. Ingredient tags aren't edited here: they come from the ingredient list and are kept as they are. Times are edited in the rating-and-times pill, in minutes.

**Create New** on the search page asks only for a name (it starts with whatever is in the search box). Saving creates the recipe with one empty configuration, "Original", and opens it, ready to fill in by editing. Another recipe with the same name is allowed.

## The list tabs

Categories, Seasons, Equipment, Ingredients and Units each show a sidebar with a name search, a sort menu (by name or by number of recipes) and **Create New**, and a card per item with the number of active recipes that use it. A parent's count includes its children's recipes.

- **Click** a card to open the recipe search filtered by that item.
- **Right-click** a card to edit it in place: name, description and parent; aliases on ingredients (one row per alias); abbreviation and type on units.
- On the **Ingredients** tab, select several cards and **merge** them into one. Everything that used the merged ingredients moves to the one kept, and their names become its aliases.
- On every tab, tick cards and choose **Delete selected**. Only items nothing uses can go. An ingredient, category, season or piece of equipment that only archived recipes use is archived instead: it leaves the list, and those recipes keep it. If any ticked item is still in use, the button is disabled and its tooltip names the items. Archiving a recipe never archives its ingredients or tags; that only happens when you delete them here. Typing an archived ingredient's name into a recipe brings it back.
- **Show archived** (not on Units, which are never archived) lists the archived items instead, counted by archived recipes. Clicking one opens the search of archived recipes that use it. Tick cards to **Restore selected**, or to delete them when nothing uses them at all. Create New and Merge are hidden there.
- **Create New** with the name of an archived item brings that item back, with its recipes, instead of making a new one. What you typed replaces its description and parent unless left blank, and new aliases are added to its old ones.

## Phones and narrow windows

Below 1024 pixels wide (phones, tablets held upright, a narrowed window) the page switches to one column, as in the `interface/*_mobile` mockups. Everything above works the same; only the layout and a few controls change:

- The header keeps the brand, the pill and **Exit** on one row; the tabs scroll sideways underneath, and the pill text is shortened (for example "4★ · 55m · 6 srv").
- **Recipes:** under the search box, **Filters** (with the number of active filters) opens and closes the filter drawer, and each active filter shows as a chip next to it; × on a chip removes that filter. **New** is Create New. Results load as the page scrolls.
- **A recipe:** name and description, the photo (when the recipe has one), the ingredients, then the instructions, notes and tags. The footer with the source list, the configuration and Archive stays at the bottom of the screen.
- **List tabs:** search, sort and **New** share a row. **Select** shows the tick boxes (a wide screen shows them on hover); **Done** hides them again and clears the selection. When a ticked item is still in use, the reason is printed under **Delete selected**.
- **Press and hold** (about half a second) on a touch screen does what right-click does: it opens the editor. The tap that ends the press does nothing else. On a touch screen, sections that can be edited this way can't be selected as text. The "Add …" rows at the end of lists are always shown, since there is no hover.
- Text fields use 16-pixel text on touch screens so that iOS doesn't zoom in when one is focused.

## Developing the interface

Build and watch commands are in [Build instructions](../build-instructions.md#web-interface). Source layout:

| Path | Contents |
|:--|:--|
| `frontend/src/main.ts`, `router.ts` | Start-up and hash routes |
| `frontend/src/views/` | Login, search, recipe, recipe editing, list tabs (`catalog.ts`) |
| `frontend/src/touch.ts` | The narrow-layout breakpoint, press-and-hold editing, touch-aware hints |
| `frontend/src/preview/` | In-browser readers for xlsx and docx (own zip and XML reader, no dependency) |
| `frontend/src/api.ts`, `types.ts` | API calls and their types |
| `frontend/test/` | Preview tests (`npm test`) |
