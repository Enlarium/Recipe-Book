// Kept apart from index.ts: workerd treats every export of the main module as an entrypoint.

/** The largest request body forwarded. Recipe edits are a few kilobytes. */
export const MAX_BODY_BYTES = 256 * 1024;
/** How long the VM gets to answer before the visitor sees a 504. */
export const TIMEOUT_MS = 30_000;
