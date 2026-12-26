// Thin typed wrapper around fetch for the same-origin JSON API.
// The session lives in an HttpOnly cookie, so nothing here touches credentials.

import type {
  ConfigurationInput,
  DeleteResult,
  RestoreResult,
  Ingredient,
  IngredientDetail,
  IngredientInput,
  NewConfigurationInput,
  RecipeDetail,
  RecipePatch,
  SearchResults,
  Session,
  StoredFile,
  TagCategory,
  TagDetail,
  TagInput,
  Unit,
  UnitDetail,
  UnitInput,
  UploadResult,
} from "./types";

export class HttpError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let unauthorizedHandler: () => void = () => {};

/** Called whenever the API answers 401 (session missing or expired). */
export function onUnauthorized(handler: () => void): void {
  unauthorizedHandler = handler;
}

async function detail(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body?.detail === "string") return body.detail;
    // FastAPI validation errors: [{loc: ["body", "name"], msg: "..."}, ...]
    if (Array.isArray(body?.detail)) {
      return body.detail
        .map((e: { loc?: unknown[]; msg?: string }) => {
          const where = (e.loc ?? []).filter((p) => p !== "body").join(" › ");
          return where ? `${where}: ${e.msg}` : e.msg;
        })
        .join("; ");
    }
  } catch {
    /* not JSON */
  }
  return `${res.status} ${res.statusText}`;
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const res = await fetch(path, {
    credentials: "same-origin",
    ...init,
    headers: { Accept: "application/json", ...(init.headers ?? {}) },
  });
  if (res.status === 401 && !path.startsWith("/api/login")) unauthorizedHandler();
  if (!res.ok) throw new HttpError(res.status, await detail(res));
  return res;
}

async function getJSON<T>(path: string, params?: URLSearchParams, signal?: AbortSignal): Promise<T> {
  const qs = params?.toString();
  const res = await request(qs ? `${path}?${qs}` : path, { signal });
  return res.json() as Promise<T>;
}

async function sendJSON<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await request(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return res.json() as Promise<T>;
}

const recipePath = (id: string) => `/api/recipes/${encodeURIComponent(id)}`;

export const api = {
  searchRecipes: (params: URLSearchParams, signal?: AbortSignal) =>
    getJSON<SearchResults>("/api/recipes", params, signal),

  /** A source file's bytes (for previews made in the browser). */
  assetFile: (url: string) => request(url, { headers: { Accept: "*/*" } }),

  recipe: (id: string) => getJSON<RecipeDetail>(`/api/recipes/${encodeURIComponent(id)}`),

  tags: () => getJSON<TagCategory[]>("/api/tags"),
  /** Every tag, archived ones too (each says is_archived). */
  allTags: () => getJSON<TagCategory[]>("/api/tags", new URLSearchParams({ include_archived: "1" })),

  units: () => getJSON<Unit[]>("/api/units"),

  // Every edit answers with the whole recipe as it now stands.
  /** A new recipe with just a name and one empty configuration; the rest is filled in by editing it. */
  createRecipe: (name: string) => sendJSON<RecipeDetail>("POST", "/api/recipes", { name }),

  patchRecipe: (id: string, patch: RecipePatch) => sendJSON<RecipeDetail>("PATCH", recipePath(id), patch),

  putInstructions: (id: string, instructions: string[]) =>
    sendJSON<RecipeDetail>("PUT", `${recipePath(id)}/instructions`, { instructions }),

  putConfiguration: (id: string, configId: string, config: ConfigurationInput) =>
    sendJSON<RecipeDetail>("PUT", `${recipePath(id)}/configurations/${encodeURIComponent(configId)}`, config),

  addConfiguration: (id: string, config: NewConfigurationInput) =>
    sendJSON<RecipeDetail>("POST", `${recipePath(id)}/configurations`, config),

  deleteConfiguration: (id: string, configId: string) =>
    sendJSON<RecipeDetail>("DELETE", `${recipePath(id)}/configurations/${encodeURIComponent(configId)}`),

  // --- Files ---

  /** Store a file and attach it to the recipe. The body is the file itself. */
  uploadFile: async (id: string, file: File): Promise<UploadResult> => {
    const res = await request(`${recipePath(id)}/attachments?${new URLSearchParams({ filename: file.name })}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    });
    return res.json() as Promise<UploadResult>;
  },
  putThumbnail: (assetId: string, webp: Blob) =>
    request(`/api/assets/${encodeURIComponent(assetId)}/thumbnail`, { method: "PUT", body: webp }),
  attachFile: (id: string, assetId: string) =>
    sendJSON<RecipeDetail>("PUT", `${recipePath(id)}/attachments/${encodeURIComponent(assetId)}`),
  /** Unlink a file from the recipe in every role; the file stays stored. */
  removeFile: (id: string, assetId: string) =>
    sendJSON<RecipeDetail>("DELETE", `${recipePath(id)}/attachments/${encodeURIComponent(assetId)}`),
  findFiles: (q: string, signal?: AbortSignal) =>
    getJSON<StoredFile[]>("/api/assets", new URLSearchParams({ q }), signal),
  manageFiles: () => getJSON<StoredFile[]>("/api/manage/files"),
  deleteFiles: (ids: string[]) => sendJSON<DeleteResult>("POST", "/api/manage/files/delete", { ids }),

  findIngredients: (q: string, signal?: AbortSignal) =>
    getJSON<Ingredient[]>("/api/ingredients", new URLSearchParams({ q, limit: "12" }), signal),

  ingredientsById: (ids: string[]) =>
    getJSON<Ingredient[]>("/api/ingredients", new URLSearchParams(ids.map((id) => ["id", id]))),

  // --- Catalog: the list tabs. Writes answer with the item as it now stands. ---

  /** The active ingredients, or the archived ones (counting archived recipes). */
  manageIngredients: (archived = false) =>
    getJSON<IngredientDetail[]>("/api/manage/ingredients", new URLSearchParams(archived ? { archived: "1" } : {})),
  createIngredient: (body: IngredientInput) => sendJSON<IngredientDetail>("POST", "/api/manage/ingredients", body),
  updateIngredient: (id: string, body: IngredientInput) =>
    sendJSON<IngredientDetail>("PATCH", `/api/manage/ingredients/${encodeURIComponent(id)}`, body),
  mergeIngredients: (keep_id: string, merge_ids: string[]) =>
    sendJSON<IngredientDetail>("POST", "/api/manage/ingredients/merge", { keep_id, merge_ids }),
  deleteIngredients: (ids: string[]) => sendJSON<DeleteResult>("POST", "/api/manage/ingredients/delete", { ids }),
  restoreIngredients: (ids: string[]) => sendJSON<RestoreResult>("POST", "/api/manage/ingredients/restore", { ids }),

  manageUnits: () => getJSON<UnitDetail[]>("/api/manage/units"),
  createUnit: (body: UnitInput) => sendJSON<UnitDetail>("POST", "/api/manage/units", body),
  updateUnit: (id: string, body: UnitInput) =>
    sendJSON<UnitDetail>("PATCH", `/api/manage/units/${encodeURIComponent(id)}`, body),
  deleteUnits: (ids: string[]) => sendJSON<DeleteResult>("POST", "/api/manage/units/delete", { ids }),

  manageTags: (category: string, archived = false) =>
    getJSON<TagDetail[]>("/api/manage/tags", new URLSearchParams({ category, ...(archived ? { archived: "1" } : {}) })),
  createTag: (category: string, body: TagInput) =>
    sendJSON<TagDetail>("POST", "/api/manage/tags", { ...body, category }),
  updateTag: (id: string, body: TagInput) =>
    sendJSON<TagDetail>("PATCH", `/api/manage/tags/${encodeURIComponent(id)}`, body),
  deleteTags: (ids: string[]) => sendJSON<DeleteResult>("POST", "/api/manage/tags/delete", { ids }),
  restoreTags: (ids: string[]) => sendJSON<RestoreResult>("POST", "/api/manage/tags/restore", { ids }),

  /** 'ok', or the reason the login failed. */
  async login(password: string): Promise<"ok" | string> {
    try {
      await request("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      return "ok";
    } catch (err) {
      if (err instanceof HttpError) return err.message;
      throw err;
    }
  },

  async logout(): Promise<void> {
    await fetch("/api/logout", { method: "POST", credentials: "same-origin" });
  },

  /** What this visitor may do, 'login' (nothing before logging in), or an error message (e.g. auth not configured). */
  async session(): Promise<Session | "login" | string> {
    const res = await fetch("/api/session", { credentials: "same-origin" });
    if (res.ok) return res.json() as Promise<Session>;
    if (res.status === 401) return "login";
    return detail(res);
  },
};
