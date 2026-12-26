# Web interface

The interface is a single page (`frontend/`, plain TypeScript bundled by esbuild). The visual baseline is the mockups in `interface/`, each in light and dark: the desktop screens from 1024 pixels wide, and the `_mobile` variants below that (see [Phones and narrow windows](#phones-and-narrow-windows)). It talks to the server only through the [HTTP API](api.md).

Locally, open http://localhost:8000 after starting `recipes-server` ([Local setup](local-setup.md)). Log in with the household's shared password. **Exit** in the header logs out.

### Looking without the password

With `auth.public_view = true` in the [configuration](configuration.md#auth), the site opens without asking for the password. Visitors can search, open recipes and files, check off ingredients, choose a configuration and print. This covers everything on the site: archived recipes and every stored original too.

Everything that edits stays in its place, greyed out: Create New, Archive, the "Add …" rows, the file actions, and the tick boxes on the list tabs. Right-click opens the browser's own menu. **Log in** in the header asks for the password, returns to the same page and unlocks editing; **Exit** goes back to only looking. The server refuses changes from anyone not logged in, whatever the page shows.

## Light and dark

The page follows the system's light or dark setting. The moon or sun button in the header switches to the other one; from then on that browser keeps your choice, whatever the system setting. The choice is stored in the browser (`localStorage`), not on the server, so each device has its own.

Spreadsheet and Word previews keep a white page in dark mode, because the files bring their own colours. Printing always uses the light colours.

## Tabs

The header has seven tabs: **Recipes · Categories · Seasons · Equipment · Ingredients · Units · Files**. Every page keeps its state in the URL (`#/search?…`, `#/recipe/<id>?config=<id>`, `#/<tab>?q=&sort=&dir=`), so reloading or going back returns to the same view.

## Searching

The Recipes tab is a search page with a filter sidebar:

- a name search, tolerant of typos and accents
- seasons, categories and equipment: several choices in one group mean "any of these"
- ingredients, each marked required, rejected or optional, with how many of the optional ones a recipe must use
- total time ranges (30 minutes or less, 30 minutes–1 hour, 1–2 hours, 2–4 hours, over 4 hours), combined with OR
- units, set from the Units tab

Results come **shuffled**: each new search reshuffles, and scrolling down loads more in the same order. That shuffled list is the random selection of recipes that fit the filters. The sort menu under the search box orders them by **name** or **category** instead, and the button beside it switches between ascending and descending. By category, a recipe goes under its alphabetically first one, and recipes without a category come last in both directions.

Each result shows its [display image](#files-on-a-recipe) as a small thumbnail. **Show archived recipes** at the bottom of the sidebar searches the archived recipes instead, with the same filters; a filter on an archived tag shows as a chip. The exact matching rules are in [HTTP API → Searching](api.md#searching).

## A recipe

The recipe page shows the ingredients, the instructions, notes and tags. The footer has the source files, a configuration selector (for example "12 cookies" or "24 cookies"), Print and Archive. The pill in the top bar shows the rating, the total time and the servings; hover over it for the separate times.

**Click an ingredient** to check it off while cooking, and again to uncheck it. The marks are kept separately for each configuration and are gone when you leave the page.

The recipe's display image, if it has one, fills the space to the right of the instructions, cropped to fit. Without one the background stays plain. In a window narrower than 1200 pixels there is no room for it, so it is left out (phones show it [under the name](#phones-and-narrow-windows)).

**Source List** in the footer lists the recipe's files. Clicking one opens it in an in-page viewer; Ctrl-, ⌘- or middle-click opens it in a new tab. Images can be rotated, and a click zooms them. PDFs open in a frame. Any file can be downloaded. Spreadsheets, Word documents and text files are read by the browser itself (`frontend/src/preview/`), so the server only sends the file.

**Archive** at the bottom right hides the recipe from search, after asking. On an archived recipe the button reads **Restore**, and an Archived pill sits by the name and in the top bar. Restoring also brings back any archived ingredient or tag the recipe uses. Archived recipes can still be opened and edited.

### Printing a recipe

**Print** in the footer, or the browser's own print command (Ctrl+P), prints the open recipe from its stored data, never from its source files, so every recipe comes out in the same layout. To get a PDF, choose "Save as PDF" in the print dialog.

The sheet has the name, servings, times, description, the ingredients of the configuration shown on the page, equipment, steps and notes. Anything empty is left out, and so are the photo, rating, other tags, source files and check marks. It fits both Letter and A4. Changes in an open editor aren't printed until they are saved. The date and address some browsers add at the edges of the paper are switched off in the print dialog ("Headers and footers").

### Files on a recipe

**Source List** also manages the files. It works on any recipe, with files or without.

- **Upload files…** stores one or more files from your device and attaches them to the recipe. Any type is accepted, up to 25 MB each. The button shows the progress, and you can keep reading or editing meanwhile.
- **Link a stored file…** finds a file that is already in the database by name, such as an original that was imported but never made into a recipe. Choose the file, then whether to link it as an attachment, the origin or the display image.
- **Set as origin** marks the document the recipe came from. It shows an *Origin* badge and is listed first. A recipe has one origin; replacing it asks first. **Not the origin** clears it, and the file stays attached.
- **Use as display image** (JPEG, PNG, WebP, GIF, BMP and AVIF) chooses the picture shown in search results and on the recipe page. **Not the display image** undoes that. Uploading an image doesn't choose it. With none chosen, a recipe uses the first file recorded as a photo, if it has one.
- **Remove from recipe** unlinks the file, whatever it was used as. The file itself is kept: find it on the [Files tab](#the-files-tab).

A file is attached to one recipe at most, but any number of others can use it as their origin or display image. Uploading a file that is already stored doesn't make a second copy: it is attached if it was free, and if another recipe has it, you are asked whether to use it as this recipe's display image or origin. An iPhone's HEIC photos can be attached, but most browsers can't show them, so they can't be the display image.

## Editing a recipe

- **Right-click** a section to edit it in place: the name and description, a step, an ingredient line with its substitutions, the notes, the tags, the rating-and-times pill in the top bar, or the configuration button (or a configuration in its menu).
- **Click the empty space** at the end of a list (ingredients, instructions, the configuration menu) to add an entry.
- **Enter** or **Ctrl+Enter** saves, **Escape** cancels. A left click outside an open editor closes it if nothing changed, and otherwise flashes it: it never saves or discards on its own.
- **Shift+right-click** still opens the browser's own menu.

An ingredient name that doesn't exist yet is created when the line is saved.

The tags editor has a search box for each of Category, Season and Equipment. Focus a box to see its tags, type to narrow them, and press Enter or click to add one; × or Backspace in an empty box removes a tag. When nothing matches, **Create ‘…’** adds a new tag (shown dashed), which is created when you save. Typing the name of an archived tag brings it back. Ingredient tags aren't edited here: they come from the ingredient list and are kept as they are. Times are edited in the rating-and-times pill, in minutes.

Arrows in a step's or an ingredient line's editor move it up or down, and **Delete** removes it. Quantities can be typed as `1.5`, `1 1/2` or `1½`.

A **configuration** has its own name, description, servings and ingredient list; the instructions are shared. **New configuration…** in the configuration menu adds one, and editing one can make it the default or delete it. A recipe keeps at least one.

**Create New** on the search page asks only for a name (it starts with whatever is in the search box). Saving creates the recipe with one empty configuration, "Original", and opens it, ready to fill in by editing. Another recipe with the same name is allowed.

## The list tabs

Categories, Seasons, Equipment, Ingredients and Units each show a sidebar with a name search, a sort menu (by name or by number of recipes) with a button for ascending or descending, and **Create New**, and a card per item with the number of active recipes that use it. A parent's count includes its children's recipes.

- **Click** a card to open the recipe search filtered by that item.
- **Right-click** a card to edit it in place: name, description and parent; aliases on ingredients (one row per alias); abbreviation and type on units.
- On the **Ingredients** tab, select several cards and **merge** them into one. Everything that used the merged ingredients moves to the one kept, and their names become its aliases.
- On every tab, tick cards and choose **Delete selected**. Only items nothing uses can go. An ingredient, category, season or piece of equipment that only archived recipes use is archived instead: it leaves the list, and those recipes keep it. If any ticked item is still in use, the button is disabled and its tooltip names the items. Archiving a recipe never archives its ingredients or tags; that only happens when you delete them here. Typing an archived ingredient's name into a recipe brings it back.
- **Show archived** (not on Units, which are never archived) lists the archived items instead, counted by archived recipes. Clicking one opens the search of archived recipes that use it. Tick cards to **Restore selected**, or to delete them when nothing uses them at all. Create New and Merge are hidden there.
- **Create New** with the name of an archived item brings that item back, with its recipes, instead of making a new one. What you typed replaces its description and parent unless left blank, and new aliases are added to its old ones.

## The Files tab

Every stored file, attached or not, with how many times recipes refer to it. Being a recipe's attachment, its origin and its display image each count as one reference, so an imported original usually has two from the same recipe.

- **Click** a card to open the file. A type the viewer can't show is downloaded.
- **Click the count** to open a list of the recipes that use the file and what for, archived recipes included. Each one links to its recipe.
- Search by name, sort by name or number of references, or tick **Unreferenced only** to see just the files nothing uses.
- Tick cards and choose **Delete selected**. As on the other tabs, only files nothing uses can go: while any ticked file is in use, the button is disabled and its tooltip names those files. Files can't be archived, so an archived recipe keeps its files from being deleted, as on Units.

Deleting erases the file from storage. Only a [backup that includes files](guides/backups.md) can bring it back. Originals the importer stored for someone to extract by hand are unreferenced too; they are labelled *awaiting manual extraction*, and the confirmation mentions them.

Files are added on a recipe's page, so this tab has no Create New, and right-click does nothing.

## Phones and narrow windows

Below 1024 pixels wide (phones, tablets held upright, a narrowed window) the page switches to one column, as in the `interface/*_mobile` mockups. Everything above works the same; only the layout and a few controls change:

- The header keeps the brand, the pill, the light/dark button and **Exit** on one row; the tabs scroll sideways underneath, and the pill text is shortened (for example "4★ · 55m · 6 srv"). On a small phone, a recipe page shows only the brand's icon, to leave room for the pill; on the smallest, every page does.
- **Recipes:** under the search box, **Filters** (with the number of active filters) slides the filters in over the page (**Done**, ×, Escape or a tap beside them closes them), and each active filter shows as a chip next to it; × on a chip removes that filter. **New** is Create New. Results load as the page scrolls.
- **A recipe:** name and description, the photo (when the recipe has one), the ingredients, then the instructions, notes and tags. The footer with the source list, the configuration, Print and Archive stays at the bottom of the screen.
- **List tabs:** the search box has a row of its own, and sort and **New** share the next one (Files has no New). **Select** shows the tick boxes (a wide screen shows them on hover); **Done** hides them again and clears the selection. When a ticked item is still in use, the reason is printed under **Delete selected**.
- **Press and hold** (about half a second) on a touch screen does what right-click does: it opens the editor. The tap that ends the press does nothing else. On a touch screen, sections that can be edited this way can't be selected as text. The "Add …" rows at the end of lists are always shown, since there is no hover.
- Text fields use 16-pixel text on touch screens so that iOS doesn't zoom in when one is focused.

## Developing the interface

Build and watch commands are in [Build instructions](build-instructions.md#web-interface). Source layout:

| Path | Contents |
|:--|:--|
| `frontend/src/main.ts`, `router.ts` | Start-up and hash routes |
| `frontend/src/theme.ts`, `header.ts` | The light or dark theme on load, and the top bar with its toggle. The colours are at the top of `styles.css` |
| `frontend/src/views/` | Login, search, recipe, recipe editing, list tabs (`catalog.ts`) |
| `frontend/src/views/recipe-print.ts`, `recipe-text.ts` | The printed sheet, and the wording it shares with the recipe page |
| `frontend/src/sort.ts` | The sort menu and its direction button, on the search page and the list tabs |
| `frontend/src/files.ts` | File names and sizes, uploading, and the thumbnail made in the browser |
| `frontend/src/access.ts` | Whether the visitor may edit or only look, and the greyed-out controls |
| `frontend/src/touch.ts` | The narrow-layout breakpoint, press-and-hold editing, touch-aware hints |
| `frontend/src/preview/` | In-browser readers for xlsx and docx (own zip and XML reader, no dependency) |
| `frontend/src/api.ts`, `types.ts` | API calls and their types |
| `frontend/test/` | Preview and printing tests (`npm test`) |
