# syntax=docker/dockerfile:1
# Builds the standalone executables for one Linux architecture:
#
#     docker buildx build --platform linux/arm64 -f packaging/Dockerfile --output dist/arm64 .
#
# packaging/build.sh wraps this. The executables need glibc 2.35 or newer: checked on
# Debian 12, Ubuntu 22.04 and 24.04 (Debian 11 is too old). Raspberry Pi OS bookworm+.

# --- 1. Web interface: plain JavaScript/CSS, the same for every architecture ---------------
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN mkdir -p ../src/recipes/api/static && npm run build

# --- 2. Python executables, on the target architecture -----------------------------------
FROM python:3.14-slim-bookworm AS build
RUN apt-get update \
 && apt-get install -y --no-install-recommends binutils \
 && rm -rf /var/lib/apt/lists/*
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
