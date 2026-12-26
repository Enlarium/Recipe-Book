// The Recipe Book on Cloudflare: the built web interface from static assets,
// and /api/* forwarded to recipes-server on the VM.
//
// The page and the API share one origin, so the session cookie (HttpOnly,
// SameSite=Strict, set by the backend) works exactly as it does locally and no
// CORS is needed. Only /api/* runs this code (wrangler.jsonc run_worker_first);
// every other path is a static file that Cloudflare serves without the Worker.
//
// In front of a 1/8-core VM, the Worker's job is to absorb what the VM can't:
// - rate limits per visitor (login much tighter than the rest);
// - small request bodies only, except on the one route that takes a file;
// - writes only from this site's own pages (Origin check);
// - a time limit, and a JSON error the page can show when the VM is down;
// - a shared secret, so the VM answers nothing that didn't pass through here.

import { MAX_BODY_BYTES, MAX_UPLOAD_BYTES, TIMEOUT_MS, UPLOAD_TIMEOUT_MS } from "./limits.ts";

export interface Env {
  ASSETS: Fetcher;
  /** https://… of recipes-server, e.g. its Cloudflare Tunnel hostname. No trailing slash. */
  BACKEND_ORIGIN: string;
  /** Equal to server.proxy_secret in recipes.toml. `wrangler secret put PROXY_SECRET`. */
  PROXY_SECRET: string;
  LOGIN_LIMIT: RateLimit;
  API_LIMIT: RateLimit;
}


const METHODS = new Set(["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]);
const SAFE = new Set(["GET", "HEAD"]);
const UPLOAD_PATH = /^\/api\/recipes\/[^/]+\/attachments$/;
/** Request headers the visitor may not set: the backend trusts them from us alone. */
const PRIVATE_HEADERS = ["x-recipes-proxy-secret", "x-recipes-client-ip", "x-forwarded-for", "x-real-ip"];

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname !== "/api" && !url.pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    return proxy(request, env, url);
  },
} satisfies ExportedHandler<Env>;

/** The FastAPI error shape, which the page's api.ts shows as the message. */
function error(status: number, detail: string, headers: Record<string, string> = {}): Response {
  return Response.json({ detail }, { status, headers: { "Cache-Control": "no-store", ...headers } });
}

async function proxy(request: Request, env: Env, url: URL): Promise<Response> {
  if (!env.BACKEND_ORIGIN || !env.PROXY_SECRET) {
    console.error("BACKEND_ORIGIN or PROXY_SECRET is not set");
    return error(503, "The recipe server is not configured");
  }
  if (!METHODS.has(request.method)) return error(405, "Method not allowed");

  const client = request.headers.get("CF-Connecting-IP") ?? "unknown";
  const limiter = url.pathname === "/api/login" ? env.LOGIN_LIMIT : env.API_LIMIT;
  const { success } = await limiter.limit({ key: client });
  if (!success) return error(429, "Too many requests; try again in a minute", { "Retry-After": "60" });

  const upload = request.method === "POST" && UPLOAD_PATH.test(url.pathname);
  let body: ArrayBuffer | ReadableStream<Uint8Array> | undefined;
  if (!SAFE.has(request.method)) {
    // Browsers send Origin with every non-GET fetch, same-origin ones included.
    // The cookie is SameSite=Strict already; this also stops other sites' forms.
    if (request.headers.get("Origin") !== url.origin) return error(403, "Cross-site request refused");
    const length = request.headers.get("Content-Length");
    const declared = Number(length ?? 0);
    if (upload) {
      // Streamed through, never held here. HTTP keeps the body to its declared
      // length, so that is the check; browsers always declare a file's length.
      if (length === null || !Number.isFinite(declared)) return error(411, "The upload has no Content-Length");
      if (declared > MAX_UPLOAD_BYTES) return error(413, "The file is larger than 25 MB");
      body = request.body ?? undefined;
    } else {
      if (declared > MAX_BODY_BYTES) return error(413, "Request too large");
      const read = await readCapped(request.body, MAX_BODY_BYTES);
      if (read === null) return error(413, "Request too large");
      body = read;
    }
  }

  const headers = new Headers(request.headers);
  for (const name of PRIVATE_HEADERS) headers.delete(name);
  headers.set("X-Recipes-Proxy-Secret", env.PROXY_SECRET);
  headers.set("X-Recipes-Client-IP", client);
  headers.set("X-Forwarded-Proto", "https");

  const target = `${env.BACKEND_ORIGIN}${url.pathname}${url.search}`;
  let upstream: Response;
  try {
    // `duplex` is required by the standard for a streamed body; workerd ignores it.
    const init = { method: request.method, headers, body, ...(upload ? { duplex: "half" } : {}) };
    upstream = await send(target, init, SAFE.has(request.method), upload ? UPLOAD_TIMEOUT_MS : TIMEOUT_MS);
  } catch (err) {
    const timedOut = err instanceof DOMException && err.name === "TimeoutError";
    console.error(`backend ${timedOut ? "timeout" : "unreachable"}: ${request.method} ${url.pathname}: ${err}`);
    return timedOut
      ? error(504, "The recipe server took too long to answer")
      : error(502, "Could not reach the recipe server; try again shortly", { "Retry-After": "30" });
  }

  if (upstream.status === 403) {
    // recipes-server answers 403 only when the proxy secret doesn't match.
    console.error("backend refused the proxy secret: PROXY_SECRET and server.proxy_secret differ");
    return error(502, "The recipe server is misconfigured");
  }

  const response = new Response(upstream.body, upstream);
  if (!response.headers.has("Cache-Control")) response.headers.set("Cache-Control", "no-store");
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.delete("Server");
  return response;
}

/** fetch with a time limit; a GET or HEAD that fails to connect is tried once more. */
async function send(target: string, init: RequestInit, retry: boolean, timeout: number): Promise<Response> {
  const once = () => fetch(target, { ...init, redirect: "manual", signal: AbortSignal.timeout(timeout) });
  try {
    return await once();
  } catch (err) {
    if (!retry || (err instanceof DOMException && err.name === "TimeoutError")) throw err;
    await new Promise((resolve) => setTimeout(resolve, 250));
    return once();
  }
}

/** The whole body, or null once it passes `limit` bytes (whatever Content-Length said). */
async function readCapped(stream: ReadableStream<Uint8Array> | null, limit: number): Promise<ArrayBuffer | undefined | null> {
  if (!stream) return undefined;
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const out = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out.buffer;
}
