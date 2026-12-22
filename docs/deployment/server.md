# Server installation

How to install the standalone executables on an **Alpine Linux** host (the target runs Alpine edge, amd64) and run the server under OpenRC. Build them first ([Build instructions](../build-instructions.md#standalone-executables)). The host needs Alpine 3.25 or newer and a PostgreSQL 17 server; it needs no Python, Node or checkout. The commands use `doas`, Alpine's default; `sudo` works the same if installed.

For a machine with 1 GB of RAM or less, follow [Small machines](small-machines.md) as well. For the public web interface, see [Cloudflare deployment](cloudflare.md).

## Packages

```bash
doas apk add tzdata                                     # time zones, for Python and crond
doas apk add postgresql17 postgresql17-contrib postgresql17-openrc
```

`postgresql17-contrib` holds the `fuzzystrmatch` and `unaccent` extensions the migrations create; without it `recipes migrate` fails with `extension "fuzzystrmatch" is not available`. Setting up the database itself: [Small machines](small-machines.md#setting-up-the-machine).

## Install the executables

Copy `dist/amd64/recipes/` and `dist/amd64/recipes-server/` to the host, then:

```bash
doas rm -rf /opt/recipes /opt/recipes-server             # upgrading: replace, don't merge
doas cp -r recipes recipes-server /opt/                   # keep each folder together
doas ln -sf /opt/recipes/recipes /usr/local/bin/recipes
doas ln -sf /opt/recipes-server/recipes-server /usr/local/bin/recipes-server
```

Run them through the links or the paths in `/opt`, but don't copy an executable out of its folder: it loads its libraries from `_internal/` next to it.

## Write the config file

```bash
doas addgroup -S recipes
doas adduser -S -D -H -h /var/lib/recipes -s /sbin/nologin -G recipes recipes
doas install -d -o recipes -g recipes -m 750 /var/lib/recipes /etc/recipes
doas su -s /bin/sh recipes -c 'recipes config init /etc/recipes/recipes.toml'
```

Then edit `/etc/recipes/recipes.toml`: `database.url`, `server.host`, and `storage.asset_dir`, `importer.workspace_dir` and `backup.dir` under `/var/lib/recipes`. Check it:

```bash
doas su -s /bin/sh recipes -c 'recipes --config /etc/recipes/recipes.toml config check'
```

All keys: [Configuration](../configuration.md).

## Run the server under OpenRC

[`packaging/openrc/recipes-server`](../../packaging/openrc/recipes-server) is the service script. Its header repeats the steps above.

```bash
doas install -m 755 packaging/openrc/recipes-server /etc/init.d/
doas rc-update add recipes-server default
doas rc-service recipes-server start
rc-service recipes-server status
grep recipes-server /var/log/messages                     # its log (busybox syslogd)
```

`supervise-daemon` runs it as the `recipes` user in `/var/lib/recipes` and restarts it 5 seconds after it exits for any reason. The server applies migrations each time it starts. A different config file: set `RECIPES_CONFIG=/path/to/recipes.toml` in `/etc/conf.d/recipes-server`.

The script caps the server with cgroup v2 settings (`memory.high 200M`, `memory.max 256M`), so a fault in it can't starve PostgreSQL. They apply only when OpenRC runs in cgroup v2 mode (`rc_cgroup_mode="unified"` in `/etc/rc.conf`, the default) and the `cgroups` service is in the sysinit runlevel (`doas rc-update add cgroups sysinit`). Check after starting:

```bash
cat /sys/fs/cgroup/openrc.recipes-server/memory.max      # 268435456 when the cap applies
```

## Scheduled backups

OpenRC has no timers: busybox `crond` (in Alpine's default runlevel) runs the backups from [`packaging/openrc/recipes-backup.crontab`](../../packaging/openrc/recipes-backup.crontab), at 00:00 and 12:00 local time.

```bash
doas install -m 600 packaging/openrc/recipes-backup.crontab /etc/crontabs/recipes
doas rc-update add crond default && doas rc-service crond restart
doas su -s /bin/sh recipes -c 'recipes --config /etc/recipes/recipes.toml backup rotate'   # one now
grep recipes-backup /var/log/messages                     # what each run wrote and removed
```

Each run has the lowest CPU and disk priority (`nice -n 19 ionice -c 3`). It has no memory cap, and a run missed while the machine was off is skipped rather than made up. What the backups hold and how to copy them off the machine: [Backups](../guides/backups.md).

## Load the data

Either restore a backup made elsewhere (`recipes backup restore`, then `recipes thumbnails`), or run the importer on the host ([Importing recipes](../guides/importing.md)).

## Upgrading

`packaging/deploy.sh <ssh-host>` does all of this from the development machine: it builds, uploads, backs up the database, stops the server, replaces the folders in `/opt`, starts the server again and shows its status and latest log lines. `--no-build` deploys the build already in `dist/amd64`. By hand:

1. Build new executables. Back up the database first (`recipes backup rotate`): the server applies new migrations when it starts, and some can't be undone.
2. `doas rc-service recipes-server stop`, then replace the two folders in `/opt` (the `rm -rf` and `cp` above). Unpack the new build into an empty folder, so that no files from an older build are carried over.
3. `doas rc-service recipes-server start`. New migrations are applied on start.

The Cloudflare Worker deploys separately, so an API change should keep the old page working until the new one is deployed.
