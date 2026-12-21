# Build instructions

How to build each subproject in the repository. To set up a working development environment from scratch, follow [Local setup](local-setup.md). Every command named here is listed in [Commands](commands.md).

| Subproject | Directory | Output |
|:--|:--|:--|
| Python package | `src/recipes/` | `recipes` and `recipes-server` in `.venv/` |
| Web interface | `frontend/` | `src/recipes/api/static/build/`, or `worker/public/` |
| Cloudflare Worker | `worker/` | Deployed to Cloudflare |
| Standalone executables | `packaging/` | `dist/amd64/recipes/`, `dist/amd64/recipes-server/` |

## Prerequisites

| Tool | Needed for |
|:--|:--|
| [uv](https://docs.astral.sh/uv/) | The Python package. It installs Python ≥ 3.12 itself |
| Node.js ≥ 20 with npm | The web interface and the Worker |
| Docker (with Buildx) | The standalone executables, and the local database |

## Python package

```bash
uv sync                 # or just run `uv run …`: it creates .venv/ the first time
```

This installs the dependencies from `uv.lock` and the two entry points, `recipes` and `recipes-server`. Nothing is compiled. The server needs the web interface built (below) to serve the page; the API works without it.

## Web interface

```bash
cd frontend
npm install
npm run build           # → ../src/recipes/api/static/build/
```

The build (`frontend/build.mjs`) bundles the TypeScript with esbuild, copies the fonts and icons from npm, gives every file except `index.html` a content hash in its name, and writes Brotli and gzip copies of each text file so the server never compresses anything itself. `npm run watch` rebuilds on every save.

`npm run build:worker` writes the same files into `worker/public/` for the Cloudflare Worker, plus a `_headers` file with the Content-Security-Policy and cache headers.

## Cloudflare Worker

```bash
cd frontend && npm install && cd ../worker && npm install
npm run build           # runs the frontend's build:worker
```

`npm run deploy` builds and deploys in one step. Configuration (`wrangler.jsonc`, the secret) is covered in [Cloudflare deployment](deployment/cloudflare.md).

## Standalone executables

`recipes` and `recipes-server` can be built as standalone Linux programs. The target host then needs no Python, uv, Node or checkout.

```bash
packaging/build.sh            # → dist/amd64/
```

The build runs entirely in Docker (`packaging/Dockerfile`):

1. It builds the web interface.
2. It bundles the Python code, its dependencies, the interface and the migrations with PyInstaller (`packaging/recipes.spec`, entry points `packaging/entry_*.py`).

Each program is a folder holding the executable and its libraries (`_internal/`), so it starts without unpacking anything:

| Output | Size | Contents |
|:--|:--|:--|
| `dist/amd64/recipes/` | about 124 MB | The admin tool, importer included |
| `dist/amd64/recipes-server/` | about 78 MB | The server, without the importer's libraries |

A new build replaces the previous one in `dist/amd64/`.

**Compatibility.** The executables are for **Alpine Linux** on amd64: they are linked against musl, built on `python:3.14-alpine3.25`, so they need Alpine 3.25 or newer (the target runs edge). They don't run on glibc systems such as Debian or Ubuntu; there, run from a checkout with `uv`. Every dependency installs from a musllinux wheel, so the build compiles nothing.

**Only amd64.** That is the target's architecture, and PyInstaller can't cross-compile. On an arm64 build machine Docker runs the amd64 build under QEMU emulation, which is slow.

Installing the result on a host: [Server installation](deployment/server.md).
