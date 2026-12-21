// Previews of source files, made in the browser: spreadsheets and Word files
// become plain data (cells, paragraphs) that viewer.ts draws, with every bit of
// text escaped, so nothing from a file is ever run or rendered as markup.
//
// This used to happen on the server. Doing it here keeps the server small:
// it only sends the file's bytes.

import type { Preview } from "../types";
import { documentPreview } from "./docx";
import { workbookPreview } from "./xlsx";
import { PreviewError, Zip } from "./zip";

export { PreviewError } from "./zip";

/** Bigger files are not opened at all. */
export const MAX_FILE_BYTES = 32 << 20;
/** The most a file may inflate to while being read: a decompression bomb guard. */
export const MAX_UNZIPPED_BYTES = 64 << 20;
export const MAX_TEXT_BYTES = 1 << 20;

export type PreviewKind = "sheets" | "document" | "text";

export function previewKind(filename: string | null, contentType: string | null): PreviewKind | null {
  const ext = /\.([a-z0-9]+)$/i.exec(filename ?? "")?.[1]?.toLowerCase();
  if (ext === "xlsx" || ext === "xlsm") return "sheets";
  if (ext === "docx") return "document";
  if (ext === "txt") return "text";
  const type = (contentType ?? "").toLowerCase();
  if (type.includes("spreadsheetml")) return "sheets";
  if (type.includes("wordprocessingml")) return "document";
  if (type.startsWith("text/plain")) return "text";
  return null;
}

/** The preview of a file's bytes; throws PreviewError with a message for the reader. */
export async function previewBytes(data: Uint8Array, kind: PreviewKind): Promise<Preview> {
  if (data.length > MAX_FILE_BYTES) throw new PreviewError("This file is too large to preview");
  if (kind === "text") {
    const cut = data.length > MAX_TEXT_BYTES;
    return { kind: "text", text: new TextDecoder().decode(data.subarray(0, MAX_TEXT_BYTES)), truncated: cut };
  }
  const zip = new Zip(data, MAX_UNZIPPED_BYTES);
  try {
    return kind === "sheets" ? await workbookPreview(zip) : await documentPreview(zip);
  } catch (err) {
    if (err instanceof PreviewError) throw err;
    const what = kind === "sheets" ? "spreadsheet" : "document";
    throw new PreviewError(`Could not read this ${what} (${err instanceof Error ? err.constructor.name : "error"})`);
  }
}

/** The preview of a downloaded file. */
export async function previewResponse(res: Response, kind: PreviewKind): Promise<Preview> {
  const size = Number(res.headers.get("Content-Length"));
  if (size > MAX_FILE_BYTES) {
    await res.body?.cancel();
    throw new PreviewError("This file is too large to preview");
  }
  return previewBytes(new Uint8Array(await res.arrayBuffer()), kind);
}
