// The Worker's proxy rules, with fetch, the asset binding and the rate limiters faked.
// Run: npm test (node --test; Node strips the types itself).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import worker, { type Env } from "../src/index.ts";
import { MAX_BODY_BYTES, MAX_UPLOAD_BYTES } from "../src/limits.ts";

const ORIGIN = "https://recipes.example.com";
const realFetch = globalThis.fetch;
let calls: Request[];
let backend: (req: Request) => Response | Promise<Response>;

function limiter(allow = true): RateLimit {
  return { limit: async () => ({ success: allow }) } as RateLimit;
}

function env(overrides: Partial<Env> = {}): Env {
  return {
    ASSETS: { fetch: async () => new Response("asset") } as unknown as Fetcher,
    BACKEND_ORIGIN: "https://origin.internal",
    PROXY_SECRET: "s3cret",
    LOGIN_LIMIT: limiter(),
    API_LIMIT: limiter(),
    ...overrides,
  };
}

function call(path: string, init: RequestInit = {}, e: Env = env()): Promise<Response> {
  const headers = new Headers(init.headers);
  if (!headers.has("CF-Connecting-IP")) headers.set("CF-Connecting-IP", "203.0.113.9");
  return worker.fetch(new Request(`${ORIGIN}${path}`, { ...init, headers }), e);
}

beforeEach(() => {
  calls = [];
  backend = () => Response.json({ ok: true });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init);
    calls.push(req);
    return backend(req);
  }) as typeof fetch;
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

test("non-API paths go to the static assets", async () => {
  const res = await call("/index.html");
  assert.equal(await res.text(), "asset");
  assert.equal(calls.length, 0);
});

test("API requests are forwarded with the secret and the client address", async () => {
  const res = await call("/api/recipes?q=stew", {
    headers: { Cookie: "recipes_session=abc", "X-Recipes-Client-IP": "6.6.6.6", "X-Recipes-Proxy-Secret": "forged" },
  });
  assert.equal(res.status, 200);
  const [req] = calls;
  assert.equal(req.url, "https://origin.internal/api/recipes?q=stew");
  assert.equal(req.headers.get("X-Recipes-Proxy-Secret"), "s3cret");
  assert.equal(req.headers.get("X-Recipes-Client-IP"), "203.0.113.9"); // not the forged one
  assert.equal(req.headers.get("Cookie"), "recipes_session=abc");
  assert.equal(res.headers.get("Cache-Control"), "no-store");
});

test("Set-Cookie from the backend reaches the browser", async () => {
  backend = () => new Response(null, { status: 204, headers: { "Set-Cookie": "recipes_session=t; HttpOnly" } });
  const res = await call("/api/login", { method: "POST", headers: { Origin: ORIGIN }, body: "{}" });
  assert.equal(res.status, 204);
  assert.equal(res.headers.get("Set-Cookie"), "recipes_session=t; HttpOnly");
});

test("writes from another origin are refused", async () => {
  for (const origin of ["https://evil.example", null]) {
    const headers: Record<string, string> = origin ? { Origin: origin } : {};
    const res = await call("/api/recipes/x", { method: "PATCH", headers, body: "{}" });
    assert.equal(res.status, 403);
  }
  assert.equal(calls.length, 0);
});

test("large bodies are refused, whatever Content-Length says", async () => {
  const big = "x".repeat(MAX_BODY_BYTES + 1);
  const res = await call("/api/recipes/x", { method: "PATCH", headers: { Origin: ORIGIN }, body: big });
  assert.equal(res.status, 413);
  const streamed = new ReadableStream({
    start(c) {
      c.enqueue(new TextEncoder().encode(big));
      c.close();
    },
  });
  const res2 = await call("/api/recipes/x", {
    method: "PATCH", headers: { Origin: ORIGIN }, body: streamed, duplex: "half",
  } as RequestInit);
  assert.equal(res2.status, 413);
  assert.equal(calls.length, 0);
});

test("only the upload route takes a file, up to its own limit", async () => {
  const file = "x".repeat(MAX_BODY_BYTES + 1);
  const post = (path: string, length: number | null, method = "POST", origin = ORIGIN) => call(path, {
    method, headers: { Origin: origin, ...(length === null ? {} : { "Content-Length": String(length) }) }, body: file,
  });
  const path = "/api/recipes/abc/attachments";
  let received = "";
  backend = async (req) => {
    received = await req.text();
    return Response.json({ ok: true }, { status: 201 });
  };
  assert.equal((await post(`${path}?filename=a.jpg`, file.length)).status, 201);
  assert.equal(received, file);
  assert.equal(calls[0].url, "https://origin.internal/api/recipes/abc/attachments?filename=a.jpg");
  assert.equal(calls[0].headers.get("X-Recipes-Proxy-Secret"), "s3cret");
  calls = [];
  assert.equal((await post(path, MAX_UPLOAD_BYTES + 1)).status, 413);
  assert.equal((await post(path, null)).status, 411);
  assert.equal((await post(path, file.length, "POST", "https://evil.example")).status, 403);
  assert.equal((await post(path, file.length, "PUT")).status, 413);
  assert.equal((await post(`${path}/def`, file.length)).status, 413);
  assert.equal(calls.length, 0);
});

test("rate limits answer 429, login on its own limiter", async () => {
  const e = env({ LOGIN_LIMIT: limiter(false) });
  const res = await call("/api/login", { method: "POST", headers: { Origin: ORIGIN }, body: "{}" }, e);
  assert.equal(res.status, 429);
  assert.equal(res.headers.get("Retry-After"), "60");
  assert.equal((await call("/api/recipes", {}, e)).status, 200);
});

test("an unreachable backend is a 502 the page can show; GETs are retried once", async () => {
  backend = () => {
    throw new TypeError("connection refused");
  };
  const res = await call("/api/recipes");
  assert.equal(res.status, 502);
  assert.match(((await res.json()) as { detail: string }).detail, /Could not reach/);
  assert.equal(calls.length, 2);
  calls = [];
  await call("/api/recipes/x", { method: "PATCH", headers: { Origin: ORIGIN }, body: "{}" });
  assert.equal(calls.length, 1); // writes are not repeated
});

test("a backend 403 means the secrets differ", async () => {
  backend = () => new Response("Forbidden", { status: 403 });
  const res = await call("/api/recipes");
  assert.equal(res.status, 502);
  assert.match(((await res.json()) as { detail: string }).detail, /misconfigured/);
});

test("missing configuration fails closed", async () => {
  const res = await call("/api/recipes", {}, env({ PROXY_SECRET: "" }));
  assert.equal(res.status, 503);
  assert.equal(calls.length, 0);
});

test("unknown methods are refused", async () => {
  const res = await call("/api/recipes", { method: "OPTIONS" });
  assert.equal(res.status, 405);
});
