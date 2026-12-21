# Server installation

How to install the standalone executables on a Linux host and run the server under systemd. Build them first ([Build instructions](../build-instructions.md#standalone-executables)). The host needs glibc 2.35 or newer and a PostgreSQL 17 server; it needs no Python, Node or checkout.

For a machine with 1 GB of RAM or less, follow [Small machines](small-machines.md) as well. For the public web interface, see [Cloudflare deployment](cloudflare.md).

## Install the executables

Copy `dist/<arch>/recipes/` and `dist/<arch>/recipes-server/` to the host, then:

```bash
sudo rm -rf /opt/recipes /opt/recipes-server             # upgrading: replace, don't merge
sudo cp -r recipes recipes-server /opt/                   # keep each folder together
sudo ln -sf /opt/recipes/recipes /usr/local/bin/recipes
sudo ln -sf /opt/recipes-server/recipes-server /usr/local/bin/recipes-server
```

Run them through the links or the paths in `/opt`, but don't copy an executable out of its folder: it loads its libraries from `_internal/` next to it.

## Write the config file

```bash
sudo useradd --system --home /var/lib/recipes --create-home recipes
sudo install -d -o recipes -m 750 /etc/recipes
sudo -u recipes recipes config init /etc/recipes/recipes.toml
```

Then edit `/etc/recipes/recipes.toml`: `database.url`, `server.host`, and `storage.asset_dir`, `importer.workspace_dir` and `backup.dir` under `/var/lib/recipes`. Check it:

```bash
sudo -u recipes recipes --config /etc/recipes/recipes.toml config check
```

All keys: [Configuration](../configuration.md).

## Run the server under systemd

[`packaging/recipes-server.service`](../../packaging/recipes-server.service) is an example unit. Its header repeats the steps above.

```bash
sudo cp packaging/recipes-server.service /etc/systemd/system/
sudo systemctl enable --now recipes-server
systemctl status recipes-server            # also shows its memory use
```

The unit runs as the `recipes` user in `/var/lib/recipes`, restarts on failure, and caps the server at `MemoryHigh=200M` / `MemoryMax=256M` so a fault in it can't starve PostgreSQL. The server applies migrations each time it starts.

## Scheduled backups

```bash
sudo cp packaging/recipes-backup.service packaging/recipes-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now recipes-backup.timer
systemctl list-timers recipes-backup.timer      # when it runs next
journalctl -u recipes-backup.service            # what each run wrote and removed
```

What the backups hold and how to copy them off the machine: [Backups](../guides/backups.md).

## Load the data

Either restore a backup made elsewhere (`recipes backup restore`, then `recipes thumbnails`), or run the importer on the host ([Importing recipes](../guides/importing.md)).

## Upgrading

1. Build new executables.
2. Replace the two folders in `/opt` (the `rm -rf` and `cp` above).
3. `sudo systemctl restart recipes-server`. New migrations are applied on start.

The Cloudflare Worker deploys separately, so an API change should keep the old page working until the new one is deployed.
