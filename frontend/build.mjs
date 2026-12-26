// Bundles the web interface into the FastAPI static folder,
// ../src/recipes/api/static/build/. `--watch` rebuilds on change.
// `--worker` bundles it for the Cloudflare Worker instead, into ../worker/public/:
// no precompressed copies (Cloudflare compresses), and a `_headers` file with the
// caching and security headers that the FastAPI server would otherwise send.
//
// Every file gets a content hash in its name (app-3FQ7XK2M.js), so the server
// can tell browsers to keep it forever; src/index.html is copied with the
// hashed names filled in, and is the one file browsers check each time.
// Text files are also written precompressed (.br, .gz), so the server never
// compresses at request time.
//
// Fonts (@fontsource) are copied next to the CSS; icons (Material Symbols
// SVGs) are inlined into the JS, so the page loads nothing from other hosts.
import * as esbuild from "esbuild";
import { mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { basename, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";

const worker = process.argv.includes("--worker");
const outdir = fileURLToPath(new URL(worker ? "../worker/public/" : "../src/recipes/api/static/build/", import.meta.url));
const template = fileURLToPath(new URL("src/index.html", import.meta.url));
const watch = process.argv.includes("--watch");

// Inline style="" attributes are used (sheet column widths, indents), scripts never.
const CSP = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self'",
  "style-src-attr 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  "connect-src 'self'",
  "base-uri 'none'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

// Cloudflare static-asset headers (https://developers.cloudflare.com/workers/static-assets/headers/).
// Hashed names never change, so browsers keep them; index.html is checked each load.
const HEADERS = `/*
  Content-Security-Policy: ${CSP}
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()
  Cross-Origin-Opener-Policy: same-origin
  Strict-Transport-Security: max-age=31536000

/app-*
  Cache-Control: public, max-age=31536000, immutable

/theme-*
  Cache-Control: public, max-age=31536000, immutable

/chunks/*
  Cache-Control: public, max-age=31536000, immutable

/fonts/*
  Cache-Control: public, max-age=31536000, immutable
`;
const COMPRESS = /\.(js|css|html|svg|json|map)$/;

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

/** After each build: write index.html with the hashed names, then the compressed copies. */
const finish = {
  name: "finish",
  setup(build) {
    build.onStart(() => rmSync(outdir, { recursive: true, force: true }));
    build.onEnd((result) => {
      if (result.errors.length) return;
      const outputs = result.metafile.outputs;
      const entry = (name) => {
        const out = Object.keys(outputs).find((o) => outputs[o].entryPoint && basename(o).startsWith(`${name}-`) && !o.endsWith(".map"));
        if (!out) throw new Error(`no output for ${name}`);
        return relative(outdir, fileURLToPath(new URL(out, `file://${process.cwd()}/`)));
      };
      const html = readFileSync(template, "utf8")
        .replace('href="app-styles.css"', `href="${entry("app-styles")}"`)
        .replace('src="theme.js"', `src="${entry("theme")}"`)
        .replace('src="app.js"', `src="${entry("app")}"`);
      mkdirSync(outdir, { recursive: true });
      writeFileSync(join(outdir, "index.html"), html);
      if (worker) {
        writeFileSync(join(outdir, "_headers"), HEADERS);
        return;
      }
      if (watch) return; // fast rebuilds; the server serves uncompressed files too
      for (const path of files(outdir).filter((p) => COMPRESS.test(p))) {
        const data = readFileSync(path);
        writeFileSync(`${path}.br`, brotliCompressSync(data, { params: { [constants.BROTLI_PARAM_QUALITY]: 11 } }));
        writeFileSync(`${path}.gz`, gzipSync(data, { level: 9 }));
      }
    });
  },
};

const options = {
  entryPoints: { app: "src/main.ts", theme: "src/theme.ts", "app-styles": "src/styles.css" },
  outdir,
  bundle: true,
  splitting: true, // the file preview code loads only when a file is first opened
  format: "esm",
  target: ["es2022"],
  minify: !watch,
  sourcemap: true,
  logLevel: "info",
  metafile: true,
  loader: { ".svg": "text", ".woff2": "file", ".woff": "file" },
  entryNames: "[name]-[hash]",
  chunkNames: "chunks/[name]-[hash]",
  assetNames: "fonts/[name]-[hash]",
  plugins: [finish],
};

if (watch) {
  const ctx = await esbuild.context(options);
  await ctx.watch();
} else {
  await esbuild.build(options);
}
