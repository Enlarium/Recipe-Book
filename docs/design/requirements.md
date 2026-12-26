# Requirements

What the Recipe Organizer is for, as first set out for the project. How each requirement was met is in the documents linked at the end.

## Goal

Take a collection of recipes and build a more consistent, searchable database out of them.

The recipes start out as Excel, Word, PDF or image files. All of their information should be ported into the new format, and each recipe should keep an optional reference to its original file.

## Tagging

Each recipe is tagged by:

- ingredients
- season
- preparation and cooking time
- category
- required tools (for example a crockpot)
- user rating (1–5 stars)

## Searching and random selection

- The user can search for recipes, filter the results by tags, and get a random selection of recipes that fulfil a set of tags.
- Tags can be required, rejected or optional. The user says how many optional tags a recipe must fulfil to be a candidate.
- A search for a parent ingredient also returns recipes that use any of its children.

## Ingredients

- An ingredient may have substitutions.
- A recipe may need ingredients in different amounts for different batch sizes (for example 6 or 12 servings), and those amounts don't have to scale proportionally.

## Data rules

- Favor archiving over deleting recipes, ingredients and tags.
- Upload files to storage first, then record their metadata in the database.
- Files may exist without an associated recipe (an original can be stored before a recipe is extracted from it).
- Never delete files automatically when a recipe is archived. Files no recipe uses are deleted only when a person picks them on the [Files tab](../interface.md#the-files-tab).

## Guiding principle

Keep the implementation simple.

## Where each requirement is met

| Requirement | Document |
|:--|:--|
| Porting the original files | [Importing recipes](../guides/importing.md) |
| Tags, ingredients, substitutions, configurations | [Database](../database.md) |
| Search, filters, random order | [HTTP API](../api.md#searching), [Web interface](../interface.md) |
| System shape and constraints | [Architecture](architecture.md) |
