#!/usr/bin/env bash
# Build the standalone executables and install them on an Alpine host over SSH:
#
#     packaging/deploy.sh <ssh-host>              # build, then deploy
#     packaging/deploy.sh --no-build <ssh-host>   # deploy the build already in dist/amd64
#
# On the host (packaging/deploy-remote.sh): back up the database, stop recipes-server,
# replace /opt/recipes and /opt/recipes-server, start it again (it applies new
# migrations on start), then show its status and latest log lines. doas asks for your
# password there. It assumes the first install is done: docs/deployment/server.md.
#
# The web page is deployed separately, by `npm run deploy` in worker/: do that after
# this when the frontend changed.
set -euo pipefail

usage() { echo "usage: $0 [--no-build] <ssh-host>" >&2; exit 2; }

build=1
if [[ "${1:-}" == "--no-build" ]]; then build=0; shift; fi
[[ $# -eq 1 && "$1" != -* ]] || usage
host="$1"

root="$(cd "$(dirname "$0")/.." && pwd)"
dist="$root/dist/amd64"

# The build takes the working tree as it is, committed or not.
if [[ -n "$(git -C "$root" status --porcelain 2>/dev/null)" ]]; then
  echo "Warning: the working tree has uncommitted changes, and the build includes them." >&2
  if [[ -t 0 ]]; then
    read -r -p "Deploy anyway? [y/N] " answer
    [[ "$answer" == [yY]* ]] || exit 1
  fi
fi

if (( build )); then
  "$root/packaging/build.sh"
fi
for name in recipes recipes-server; do
  [[ -x "$dist/$name/$name" ]] || { echo "No build in $dist/$name: run packaging/build.sh" >&2; exit 1; }
done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
echo "==> Packing"
tar -C "$dist" -czf "$work/recipes-build.tar.gz" recipes recipes-server
ls -lh "$work/recipes-build.tar.gz"

echo "==> Uploading to $host"
remote="$(ssh "$host" mktemp -d /tmp/recipes-deploy.XXXXXX)"
scp -q "$work/recipes-build.tar.gz" "$root/packaging/deploy-remote.sh" "$host:$remote/"

# -t: doas needs a terminal for its password prompt.
ssh -t "$host" sh "$remote/deploy-remote.sh" "$remote"
