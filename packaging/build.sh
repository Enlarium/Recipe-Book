#!/usr/bin/env bash
# Build the standalone executables in Docker.
#
#     packaging/build.sh            # the machine's own architecture
#     packaging/build.sh amd64      # or arm64, or all
#
# Output: dist/<arch>/recipes and dist/<arch>/recipes-server.
# A foreign architecture builds under QEMU emulation (slow: allow 15+ minutes).
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
native="$(uname -m)"
case "$native" in
  x86_64) native=amd64 ;;
  aarch64|arm64) native=arm64 ;;
esac

case "${1:-$native}" in
  amd64|arm64) arches=("${1:-$native}") ;;
  all) arches=(amd64 arm64) ;;
  *) echo "usage: $0 [amd64|arm64|all]" >&2; exit 2 ;;
esac

for arch in "${arches[@]}"; do
  if [[ "$arch" != "$native" ]] && ! docker run --rm --platform "linux/$arch" python:3.14-slim-bookworm true >/dev/null 2>&1; then
    echo "Docker can't run linux/$arch containers here. Install QEMU emulation once with:" >&2
    echo "  docker run --privileged --rm tonistiigi/binfmt --install $arch" >&2
    exit 1
  fi
  echo "==> linux/$arch"
  docker buildx build --platform "linux/$arch" -f "$root/packaging/Dockerfile" \
    --output "type=local,dest=$root/dist/$arch" "$root"
  ls -l "$root/dist/$arch"
done
