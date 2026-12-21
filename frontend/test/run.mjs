// Bundles each test/*.test.ts with esbuild and runs it with Node's test runner.
// `npm test`; fixtures come from test/make_fixtures.py.
import * as esbuild from "esbuild";
import { spawnSync } from "node:child_process";
import { readdirSync, rmSync } from "node:fs";
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const outdir = fileURLToPath(new URL("../.test-build/", import.meta.url));
const tests = readdirSync(here).filter((f) => f.endsWith(".test.ts")).map((f) => here + f);
rmSync(outdir, { recursive: true, force: true });
await esbuild.build({
  entryPoints: tests, outdir, bundle: true, platform: "node", format: "esm",
  outExtension: { ".js": ".mjs" }, logLevel: "warning", sourcemap: "inline",
  define: { FIXTURES: JSON.stringify(here + "fixtures/") },
});
const files = readdirSync(outdir).map((f) => outdir + f);
const run = spawnSync(process.execPath, ["--enable-source-maps", "--test", ...files], { stdio: "inherit" });
process.exit(run.status ?? 1);
