#!/bin/sh
# Server half of packaging/deploy.sh: don't run it by hand. It runs on the Alpine host
# from the temporary folder deploy.sh uploads it to, next to recipes-build.tar.gz:
#
#     sh <dir>/deploy-remote.sh <dir>
#
# It backs up the database, replaces /opt/recipes and /opt/recipes-server with the new
# build, restarts the server, and shows its status and latest log lines. The folder
# is deleted when it finishes, whether it succeeds or fails.
set -eu

dir="$1"
config=/etc/recipes/recipes.toml

case "$dir" in
  /tmp/*) ;;
  *) echo "deploy-remote.sh: expected a folder under /tmp, got '$dir'" >&2; exit 2 ;;
esac
trap 'rm -rf "$dir"' EXIT

echo "==> Unpacking"
mkdir "$dir/build"
tar -C "$dir/build" -xzf "$dir/recipes-build.tar.gz"
for name in recipes recipes-server; do
  if [ ! -x "$dir/build/$name/$name" ]; then
    echo "The archive has no $name/$name: not replacing anything" >&2
    exit 1
  fi
done

# The new server applies migrations when it starts, and some can't be undone.
if [ -x /opt/recipes/recipes ]; then
  echo "==> Backing up the database"
  doas su -s /bin/sh recipes -c "/opt/recipes/recipes --config $config backup rotate"
else
  echo "==> No /opt/recipes yet: skipping the backup"
fi

echo "==> Replacing /opt/recipes and /opt/recipes-server"
if rc-service recipes-server status >/dev/null 2>&1; then
  doas rc-service recipes-server stop
fi
doas rm -rf /opt/recipes /opt/recipes-server
doas cp -r "$dir/build/recipes" "$dir/build/recipes-server" /opt/
doas ln -sf /opt/recipes/recipes /usr/local/bin/recipes
doas ln -sf /opt/recipes-server/recipes-server /usr/local/bin/recipes-server

echo "==> Starting recipes-server"
doas rc-service recipes-server start
# supervise-daemon reports "started" at once; give migrations and a crash time to show.
sleep 8
rc-service recipes-server status || true
echo "--- latest log lines"
grep recipes-server /var/log/messages | tail -n 20 || true
