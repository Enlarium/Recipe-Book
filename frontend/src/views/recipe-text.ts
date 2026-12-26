// How a recipe's ingredients and configurations are worded, shared by the
// recipe page and its printed sheet. Plain text: callers escape it.

import { quantity } from "../dom";
import type { Configuration, IngredientLine, IngredientOption } from "../types";

export function optionName(o: IngredientOption): string {
  return o.preparation ? `${o.ingredient}, ${o.preparation}` : o.ingredient;
}

/** The small print under an ingredient: its notes, then one entry per substitution. */
export function lineNotes(line: IngredientLine): string[] {
  const notes = [line.notes, line.line_notes].filter(Boolean).join(" · ");
  const subs = line.substitutions.map((s) => {
    const amount = [quantity(s.quantity), s.unit].filter(Boolean).join(" ");
    return `or ${optionName(s)}${amount ? ` (${amount})` : ""}${s.notes ? `: ${s.notes}` : ""}`;
  });
  return notes ? [notes, ...subs] : subs;
}

export function servingsText(c: Configuration | undefined): string | null {
  return c?.servings != null ? `Serves ${quantity(c.servings)}` : null;
}

export function configLabel(c: Configuration): string {
  if (c.servings == null) return c.name;
  const servings = `${quantity(c.servings)} servings`;
  // Imported configurations are often already named after their servings.
  return c.name.toLowerCase().includes(servings) ? c.name : `${c.name} · ${servings}`;
}
