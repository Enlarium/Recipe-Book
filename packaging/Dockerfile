# syntax=docker/dockerfile:1
# Builds the standalone executables for one Linux architecture:
#
#     docker buildx build --platform linux/amd64 -f packaging/Dockerfile --output dist/amd64 .
#
# packaging/build.sh wraps this. The executables are linked against musl, for Alpine
# Linux (the target runs Alpine edge); they don't run on glibc distributions such as
# Debian or Ubuntu. Every dependency installs from a musllinux wheel, and PyInstaller
# ships a musl bootloader, so nothing is compiled here.

# --- 1. Web interface: plain JavaScript/CSS, the same for every architecture ---------------
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN mkdir -p ../src/recipes/api/static && npm run build

# --- 2. Python executables, on the target architecture -----------------------------------
# Alpine edge has no official Python image: build on the newest Alpine release, whose
# musl the binaries then need at least (edge is always newer).
FROM python:3.14-alpine3.25 AS build
# PyInstaller uses objdump (binutils) and ldd (musl-utils) to find shared libraries.
RUN apk add --no-cache binutils musl-utils
ARG UV_VERSION=0.13.13
RUN pip install --no-cache-dir "uv==${UV_VERSION}"
# Use the image's Python; never download one.
ENV UV_PYTHON=/usr/local/bin/python3 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /src
COPY pyproject.toml uv.lock README.md ./
# Dependencies first, so source edits don't reinstall them.
RUN uv sync --frozen --no-dev --group build --no-install-project
COPY src/ src/
COPY packaging/ packaging/
COPY --from=frontend /src/src/recipes/api/static/build/ src/recipes/api/static/build/
RUN uv sync --frozen --no-dev --group build \
 && uv run --no-sync pyinstaller --noconfirm --clean \
      --distpath /out --workpath /tmp/pyinstaller packaging/recipes.spec \
 && /out/recipes/recipes --help >/dev/null \
 && /out/recipes-server/recipes-server --help >/dev/null

# --- 3. Just the executables -------------------------------------------------------------
FROM scratch
COPY --from=build /out/ /
