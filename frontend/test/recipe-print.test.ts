import assert from "node:assert/strict";
import { test } from "node:test";

import type { Configuration, IngredientLine, RecipeDetail } from "../src/types";
import { printSheet } from "../src/views/recipe-print";

function line(over: Partial<IngredientLine>): IngredientLine {
  return {
    ingredient: "Flour", ingredient_id: "i", quantity: null, unit: null, unit_id: null,
    preparation: null, notes: null, line_notes: null, substitutions: [], ...over,
  };
}

function configuration(over: Partial<Configuration>): Configuration {
  return { id: "c", name: "Original", description: null, servings: null, is_default: true, ingredients: [], ...over };
}

function recipe(over: Partial<RecipeDetail>): RecipeDetail {
  return {
    id: "r", name: "Stew", description: null, rating: null, preparation_time_seconds: null,
    cooking_time_seconds: null, resting_time_seconds: null, tags: [], image_url: null, is_archived: false,
    notes: null, configurations: [], instructions: [], sources: [], image_id: null, full_image_url: null, ...over,
  };
}

test("amounts, preparation, notes and substitutions", () => {
  const c = configuration({
    ingredients: [line({
      ingredient: "Butter", quantity: "1.5000", unit: "cup", preparation: "melted", notes: "unsalted", line_notes: "divided",
      substitutions: [{ ...line({ ingredient: "Oil", quantity: "0.333", unit: "cup", notes: "neutral" }) }],
    })],
  });
  const html = printSheet(recipe({ configurations: [c] }), c);
  assert.match(html, />1½ cup</);
  assert.match(html, /Butter, melted/);
  assert.match(html, />unsalted · divided</);
  assert.match(html, />or Oil \(⅓ cup\): neutral</);
});

test("the given configuration is printed, and named only when there are several", () => {
  const small = configuration({ id: "a", name: "12 cookies", servings: "12", ingredients: [line({ ingredient: "Sugar" })] });
  const large = configuration({ id: "b", name: "24 cookies", servings: "24", description: "Two trays", ingredients: [line({ ingredient: "Honey" })] });
  const html = printSheet(recipe({ configurations: [small, large] }), large);
  assert.match(html, /24 cookies/);
  assert.match(html, /Two trays/);
  assert.match(html, /Serves 24/);
  assert.match(html, /Honey/);
  assert.doesNotMatch(html, /12 cookies|Sugar/);
  assert.doesNotMatch(printSheet(recipe({ configurations: [small] }), small), /12 cookies/);
});

test("times, equipment, steps and notes; other tags, rating and archived status stay off", () => {
  const tag = (name: string, category: string) => ({ id: name, name, category, parent_id: null, is_archived: false });
  const html = printSheet(recipe({
    preparation_time_seconds: 900, cooking_time_seconds: 7200, rating: 4, is_archived: true,
    tags: [tag("Dutch oven", "Equipment"), tag("Winter", "Season")],
    instructions: ["Chop.", "Simmer."], notes: "Freezes well",
  }), undefined);
  assert.match(html, /Prep 15 min · Cook 2 h · Total 2 h 15 min/);
  assert.match(html, /Dutch oven/);
  assert.match(html, /<li>Chop\.<\/li><li>Simmer\.<\/li>/);
  assert.match(html, /Freezes well/);
  assert.doesNotMatch(html, /Winter|★|Archived|Rest/);
});

test("empty parts are left out", () => {
  const c = configuration({});
  assert.equal(printSheet(recipe({ configurations: [c] }), c), "<header><h1>Stew</h1></header>");
  assert.equal(printSheet(recipe({}), undefined), "<header><h1>Stew</h1></header>");
});

test("everything is escaped", () => {
  const x = "<b>&";
  const c = configuration({ name: x, description: x, ingredients: [line({ ingredient: x, unit: x, preparation: x, notes: x, substitutions: [line({ ingredient: x })] })] });
  const html = printSheet(recipe({
    name: x, description: x, notes: x, instructions: [x], configurations: [c, c],
    tags: [{ id: "t", name: x, category: "Equipment", parent_id: null, is_archived: false }],
  }), c);
  assert.doesNotMatch(html, /<b>/);
});
