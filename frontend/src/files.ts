// Stored files: names and sizes for lists, and uploading one with its thumbnail.

import { api } from "./api";
import type { StoredFile, UploadResult, ViewableFile } from "./types";

/** The server's limit (MAX_UPLOAD_BYTES), checked first so a big file fails at once. */
const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
/** Longest edge of a thumbnail, as in storage/files.py. */
const THUMBNAIL_EDGE = 320;
/** Images every browser shows, as in storage/files.py: the ones that can be a display image. */
const DISPLAY_TYPES = new Set(["image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp", "image/avif"]);

export function isDisplayImage(f: ViewableFile): boolean {
  return DISPLAY_TYPES.has(f.content_type ?? "");
}

export function fileName(f: ViewableFile): string {
  return f.filename || f.description || f.source_type || "Unnamed file";
}

function fileSize(bytes: number | null): string {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** An original the importer stored but nobody has turned into a recipe yet. */
export function awaitsExtraction(f: StoredFile): boolean {
  return f.references.length === 0 && /awaiting manual extraction/i.test(f.source_type ?? "");
}

/** "PDF · 1.2 MB", and a note on files still to be extracted. */
export function fileDetail(f: StoredFile): string {
  const ext = /\.([a-z0-9]{1,10})$/i.exec(f.filename ?? "")?.[1]?.toUpperCase();
  return [ext ?? f.content_type, fileSize(f.size), awaitsExtraction(f) && "awaiting manual extraction"]
    .filter(Boolean)
    .join(" · ");
}

/** A small WebP copy of an image, or null when this browser can't make one. */
async function thumbnail(file: File): Promise<Blob | null> {
  try {
    const bitmap = await createImageBitmap(file); // turned upright, as its EXIF data says
    const scale = Math.min(1, THUMBNAIL_EDGE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext("2d");
    if (!context) return null;
    context.imageSmoothingQuality = "high";
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/webp", 0.75));
    return blob?.type === "image/webp" ? blob : null; // Safari answers with a PNG
  } catch {
    return null;
  }
}

/** Upload a file to a recipe; an image also gets the thumbnail that lists show. */
export async function uploadTo(recipeId: string, file: File): Promise<UploadResult> {
  if (file.size > MAX_UPLOAD_BYTES) throw new Error("it is larger than 25 MB");
  if (file.size === 0) throw new Error("it is empty");
  const result = await api.uploadFile(recipeId, file);
  if (isDisplayImage(result.file)) {
    const small = await thumbnail(file);
    // Without one, lists show the image itself, so a failure here is no reason to complain.
    if (small) await api.putThumbnail(result.file.id, small).catch(() => {});
  }
  return result;
}
