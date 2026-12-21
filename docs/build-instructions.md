# Build instructions

How to build each subproject in the repository. To set up a working development environment from scratch, follow [Local setup](local-setup.md). Every command named here is listed in [Commands](commands.md).

| Subproject | Directory | Output |
|:--|:--|:--|
| Python package | `src/recipes/` | `recipes` and `recipes-server` in `.venv/` |
| Web interface | `frontend/` | `src/recipes/api/static/build/`, or `worker/public/` |
| Cloudflare Worker | `worker/` | Deployed to Cloudflare |
| Standalone executables | `packaging/` | `dist/<arch>/recipes/`, `dist/<arch>/recipes-server/` |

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
packaging/build.sh            # this machine's architecture → dist/<arch>/
packaging/build.sh arm64      # amd64, arm64, or all
```

The build runs entirely in Docker (`packaging/Dockerfile`):

1. It builds the web interface.
2. It bundles the Python code, its dependencies, the interface and the migrations with PyInstaller (`packaging/recipes.spec`, entry points `packaging/entry_*.py`).

Each program is a folder holding the executable and its libraries (`_internal/`), so it starts without unpacking anything:

| Output | Size | Contents |
|:--|:--|:--|
| `dist/<arch>/recipes/` | about 124 MB | The admin tool, importer included |
| `dist/<arch>/recipes-server/` | about 78 MB | The server, without the importer's libraries |

A new build replaces the previous one in `dist/<arch>/`.

**Compatibility.** The executables need glibc 2.35 or newer: Debian 12+, Ubuntu 22.04+ or Raspberry Pi OS bookworm+. Debian 11 is too old, and musl-based systems such as Alpine can't run them.

**Other architectures.** PyInstaller can't cross-compile, so a build for the other architecture runs under QEMU emulation, which is slow (allow 15 minutes or more). If Docker can't run foreign containers yet, the script prints the one-time setup command. Building on a machine of the target architecture is faster.

Installing the result on a host: [Server installation](deployment/server.md).
