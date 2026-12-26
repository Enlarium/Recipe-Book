// The printed recipe: a plain sheet made from the recipe's data, the same for
// every recipe. It is hidden on screen and replaces the app on paper; see
// "Printed recipe" in styles.css.

import { esc, minutes, quantity, totalSeconds } from "../dom";
import type { Configuration, IngredientLine, RecipeDetail } from "../types";
import { lineNotes, optionName, servingsText } from "./recipe-text";

const EQUIPMENT_CATEGORY = "Equipment";

function ingredient(line: IngredientLine): string {
  const amount = [quantity(line.quantity), line.unit].filter(Boolean).join(" ");
  return `<li><span class="print-amount">${esc(amount)}</span><span>${esc(optionName(line))}${
    lineNotes(line).map((n) => `<span class="print-note">${esc(n)}</span>`).join("")}</span></li>`;
}

function section(title: string, body: string): string {
  return `<section><h2>${esc(title)}</h2>${body}</section>`;
}

/** The sheet's HTML, with the ingredients of `config`. Whatever is empty is left out. */
export function printSheet(r: RecipeDetail, config: Configuration | undefined): string {
  const times: [string, number | null][] = [
    ["Prep", r.preparation_time_seconds],
    ["Cook", r.cooking_time_seconds],
    ["Rest", r.resting_time_seconds],
    ["Total", totalSeconds(r)],
  ];
  const facts = [
    servingsText(config),
    ...times.filter(([, s]) => s != null).map(([label, s]) => `${label} ${minutes(s)}`),
  ].filter(Boolean).join(" · ");
  const equipment = r.tags.filter((t) => t.category === EQUIPMENT_CATEGORY).map((t) => t.name).join(", ");
  const configName = config && r.configurations.length > 1 ? config.name : "";
  const about = [
    configName && `<p class="print-config">${esc(configName)}</p>`,
    config?.description && `<p class="print-text">${esc(config.description)}</p>`,
  ].filter(Boolean).join("");
  const lines = config?.ingredients ?? [];

  return [
    `<header><h1>${esc(r.name)}</h1>`,
    facts && `<p class="print-facts">${esc(facts)}</p>`,
    r.description && `<p class="print-text">${esc(r.description)}</p>`,
    `</header>`,
    lines.length ? section("Ingredients", `${about}<ul class="print-ingredients">${lines.map(ingredient).join("")}</ul>`) : about,
    equipment && section("Equipment", `<p>${esc(equipment)}</p>`),
    r.instructions.length
      ? section("Instructions", `<ol class="print-steps">${r.instructions.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>`)
      : "",
    r.notes && section("Notes", `<p class="print-text">${esc(r.notes)}</p>`),
  ].filter(Boolean).join("");
}
