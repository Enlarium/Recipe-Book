// Shapes returned by the JSON API (see src/recipes/api/schemas.py).

export interface Tag {
  id: string;
  name: string;
  category: string;
  parent_id: string | null;
  is_archived: boolean;
}

export interface TagCategory {
  name: string;
  description: string | null;
  tags: Tag[];
}

export interface RecipeSummary {
  id: string;
  name: string;
  description: string | null;
  rating: number | null;
  preparation_time_seconds: number | null;
  cooking_time_seconds: number | null;
  resting_time_seconds: number | null;
  tags: Tag[];
  image_url: string | null;
  /** Archived recipes only show up when searching with archived=1. */
  is_archived: boolean;
}

export interface SearchResults {
  total: number;
  items: RecipeSummary[];
}

export interface IngredientOption {
  ingredient: string;
  ingredient_id: string;
  quantity: string | number | null; // Decimal: serialized as a string
  unit: string | null;
  unit_id: string | null;
  preparation: string | null;
  notes: string | null;
}

export interface IngredientLine extends IngredientOption {
  line_notes: string | null;
  substitutions: IngredientOption[];
}

export interface Configuration {
  id: string;
  name: string;
  description: string | null;
  servings: string | number | null;
  is_default: boolean;
  ingredients: IngredientLine[];
}

export interface Source {
  id: string;
  filename: string | null;
  content_type: string | null;
  source_type: string | null;
  description: string | null;
  url: string;
}

export interface RecipeDetail extends RecipeSummary {
  notes: string | null;
  configurations: Configuration[];
  instructions: string[];
  sources: Source[];
}

export interface Ingredient {
  id: string;
  name: string;
  parent: string | null;
  matched_alias: string | null;
}

export interface Unit {
  id: string;
  name: string;
  abbreviation: string;
  unit_type: string;
}

// --- Editing requests (see the *In models in schemas.py) -------------------------

/** Recipe fields to change; fields left out keep their value. */
export interface RecipePatch {
  name?: string;
  description?: string | null;
  notes?: string | null;
  rating?: number | null;
  preparation_time_seconds?: number | null;
  cooking_time_seconds?: number | null;
  resting_time_seconds?: number | null;
  default_configuration_id?: string;
  tag_ids?: string[];
  /** Tags to add by name: an existing one is used, an archived one revived, else created. */
  new_tags?: { category: string; name: string }[];
  /** Archive (true) or restore (false). */
  is_archived?: boolean;
}

/** An existing ingredient by id, or a name (an unknown name creates it). */
export interface OptionInput {
  ingredient_id?: string;
  ingredient_name?: string;
  quantity: string | null;
  unit_id: string | null;
  preparation: string | null;
  notes: string | null;
}

export interface LineInput {
  option: OptionInput;
  substitutions: OptionInput[];
  line_notes: string | null;
}

export interface ConfigurationInput {
  name: string;
  description: string | null;
  servings: string | null;
  /** The whole ingredient list; left out, the lines stay as they are. */
  ingredients?: LineInput[];
  make_default?: boolean;
}

export interface NewConfigurationInput extends ConfigurationInput {
  copy_from?: string | null;
}

// --- Catalog (the list tabs) -----------------------------------------------------

/** What deleting an item does: removes it, archives it (only archived recipes
 *  or children use it), or null when it is in use and cannot be deleted. */
export type Removal = "delete" | "archive" | null;

export interface RestoreResult {
  restored: number;
}

export interface DeleteResult {
  deleted: number;
  archived: number;
}

export interface IngredientDetail {
  id: string;
  name: string;
  description: string | null;
  parent_id: string | null;
  parent: string | null;
  aliases: string[];
  recipe_count: number;
  removal: Removal;
  is_archived: boolean;
  /** Create New brought back an archived ingredient of the same name. */
  revived: boolean;
}

export interface IngredientInput {
  name: string;
  description: string | null;
  parent_id: string | null;
  aliases: string[];
}

export interface UnitDetail extends Unit {
  recipe_count: number;
  removal: Removal;
}

export interface UnitInput {
  name: string;
  abbreviation: string;
  unit_type: string;
}

export interface TagDetail extends Tag {
  description: string | null;
  recipe_count: number;
  removal: Removal;
  /** Create New brought back an archived tag of the same name. */
  revived: boolean;
}

export interface TagInput {
  name: string;
  description: string | null;
  parent_id: string | null;
}

// --- Source file previews (made in the browser by ./preview) -----------------------------------

export interface SheetCell {
  v?: string;
  /** The formula, when the cell has one. */
  f?: string;
  num?: boolean;
  b?: boolean;
  i?: boolean;
  u?: boolean;
  color?: string;
  bg?: string;
  align?: "left" | "center" | "right";
  wrap?: boolean;
  rs?: number;
  cs?: number;
}

export interface Sheet {
  name: string;
  /** Column widths in pixels; 0 = hidden. */
  widths: number[];
  /** null = covered by a merged cell. */
  rows: (SheetCell | null)[][];
  truncated: boolean;
}

export interface DocRun { t: string; b?: boolean; i?: boolean; u?: boolean }
export type DocBlock =
  | { type: "p" | "title" | "h1" | "h2" | "h3" | "h4" | "ul" | "ol"; runs: DocRun[]; align?: "center" | "right" }
  | { type: "table"; rows: DocBlock[][][] };

export type Preview =
  | { kind: "sheets"; sheets: Sheet[]; active: number }
  | { kind: "document"; blocks: DocBlock[] }
  | { kind: "text"; text: string; truncated: boolean };
