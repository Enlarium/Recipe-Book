// Kept apart from index.ts: workerd treats every export of the main module as an entrypoint.

/** The largest request body forwarded. Recipe edits are a few kilobytes. */
export const MAX_BODY_BYTES = 256 * 1024;
/** The largest attachment (MAX_UPLOAD_BYTES in src/recipes/api/app.py). */
export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
/** How long the VM gets to answer before the visitor sees a 504. */
export const TIMEOUT_MS = 30_000;
/** The same for an upload, which includes the time the visitor takes to send the file. */
export const UPLOAD_TIMEOUT_MS = 300_000;
