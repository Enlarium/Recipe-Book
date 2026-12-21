#!/usr/bin/env bash
# Build the standalone executables in Docker, for Alpine Linux (musl) on amd64:
#
#     packaging/build.sh
#
# Output: two folders, dist/amd64/recipes/ and dist/amd64/recipes-server/, each
# holding its executable and its libraries. The previous build there is replaced.
# amd64 is the only target; on another architecture Docker would need QEMU emulation.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
arch=amd64

if [[ $# -gt 0 && "$1" != "$arch" ]]; then
  echo "usage: $0 [amd64]   (amd64 is the only target)" >&2
  exit 2
fi

echo "==> linux/$arch (musl)"
# Replace the previous build: older builds made dist/amd64/recipes a single file,
# which a folder of the same name can't be written over.
rm -rf "$root/dist/$arch/recipes" "$root/dist/$arch/recipes-server"
# Pass a proxy on to the build (apk, pip and npm downloads), if one is set. These are
# Docker's predefined build arguments: they don't end up in the output.
proxy_args=()
for var in HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy; do
  [[ -n "${!var:-}" ]] && proxy_args+=(--build-arg "$var=${!var}")
done
docker buildx build --platform "linux/$arch" -f "$root/packaging/Dockerfile" \
  "${proxy_args[@]}" --output "type=local,dest=$root/dist/$arch" "$root"
ls -l "$root/dist/$arch"
