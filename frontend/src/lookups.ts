// Reference data shared between pages: units, tags and ingredient names.
//
// Each is loaded at most once and reused until something changes it. The list
// tabs (views/catalog.ts) call the invalidate functions after every create,
// edit or merge, so the recipe editor and the search sidebar see the change on
// their next use instead of after a page reload.

import { api } from "./api";
import type { TagCategory, Unit } from "./types";

let units: Promise<Unit[]> | null = null;
let unitsLoaded: Unit[] | null = null;
let tags: Promise<TagCategory[]> | null = null;
let tagsLoaded: TagCategory[] | null = null;

/** Ingredient names by id, for the search page's chips; filled as names become known. */
export const ingredientNames = new Map<string, string>();

export function loadUnits(): Promise<Unit[]> {
  if (!units) {
    const p: Promise<Unit[]> = api.units().then(
      (all) => {
        if (units === p) unitsLoaded = all;
        return all;
      },
      (err) => {
        if (units === p) units = null;
        throw err;
      },
    );
    units = p;
  }
  return units;
}

export function loadTags(): Promise<TagCategory[]> {
  if (!tags) {
    const p: Promise<TagCategory[]> = api.tags().then(
      (all) => {
        if (tags === p) tagsLoaded = all;
        return all;
      },
      (err) => {
        if (tags === p) tags = null;
        throw err;
      },
    );
    tags = p;
  }
  return tags;
}

/** The units if they are loaded and current, without waiting. */
export function cachedUnits(): Unit[] | null {
  return unitsLoaded;
}

/** The tags if they are loaded and current, without waiting. */
export function cachedTags(): TagCategory[] | null {
  return tagsLoaded;
}

export function invalidateUnits(): void {
  units = null;
  unitsLoaded = null;
}

export function invalidateTags(): void {
  tags = null;
  tagsLoaded = null;
}

export function invalidateIngredients(): void {
  ingredientNames.clear();
}
