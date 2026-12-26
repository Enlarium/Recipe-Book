# Configuration

Both executables, `recipes-server` and `recipes`, read every setting from one TOML file. They don't read environment variables. [`recipes.example.toml`](../recipes.example.toml) lists every key with its default and a comment.

## Finding the file

The first that exists wins:

1. `--config PATH` (`-c PATH`), on either executable
2. `./recipes.toml`
3. `~/.config/recipes/recipes.toml`
4. `/etc/recipes/recipes.toml`

Relative paths inside the file resolve against the file's own directory, not the current directory.

## Creating and checking it

```bash
recipes config init [PATH]          # asks for the login password; writes a fresh session secret
recipes config init --insecure-cookie   # for plain http://localhost
recipes config check                # settings in use (secrets hidden), database connection, schema revision
```

`config init` refuses to overwrite an existing file. Every option is listed in [Commands](commands.md#recipes-config).

## Keeping it private

The file holds the password hash, the session secret and optionally an Anthropic API key. Keep it readable only by its owner (`chmod 600`). `config init` writes it that way, and the programs warn if others can read it.

Unknown keys and values of the wrong type are errors, and the message names the key.

## Keys

Every key is optional except `database.url`. The API also refuses to serve (503) until `auth.password_hash` and `auth.session_secret` are set.

### `[database]`

| Key | Default | Meaning |
|:--|:--|:--|
| `url` | *(required)* | SQLAlchemy URL, e.g. `postgresql+psycopg://recipes:recipes@localhost:5432/recipes`. For a Unix socket: `postgresql+psycopg://recipes:PASSWORD@/recipes?host=/var/run/postgresql` |
| `pool_size` | `2` | Connections `recipes-server` keeps open |
| `max_overflow` | `1` | Extra connections allowed at a busy moment. `pool_size + max_overflow` must stay below PostgreSQL's `max_connections` |

### `[storage]`

| Key | Default | Meaning |
|:--|:--|:--|
| `asset_dir` | `assets` | Where original files, attachments and thumbnails are stored (the stand-in for object storage) |

### `[server]`

| Key | Default | Meaning |
|:--|:--|:--|
| `host` | `127.0.0.1` | Address `recipes-server` listens on. `0.0.0.0` accepts other devices |
| `port` | `8000` | Port it listens on |
| `migrate_on_start` | `true` | Apply database migrations (in a short-lived child process) before serving |
| `threads` | `1` | Worker threads for request handlers and file reads. `1` handles one request at a time, which suits a small machine |
| `api_docs` | `false` | Serve the interactive API docs at `/docs` and `/openapi.json` |
| `proxy_secret` | empty | Behind the Cloudflare Worker: the same value as the Worker's `PROXY_SECRET`. Every request must then carry it (403 otherwise), and the client address the Worker reports is used for the login limiter. Empty: nothing is checked. See [Cloudflare deployment](deployment/cloudflare.md#2-the-shared-secret) |

### `[auth]`

| Key | Default | Meaning |
|:--|:--|:--|
| `password_hash` | empty | The shared login password, hashed by `recipes auth hash-password`. Write it as a single-quoted literal string: it contains `$` |
| `session_secret` | empty | Signs session cookies; at least 32 characters (`recipes auth new-secret`). Changing it logs out every device |
| `cookie_secure` | `true` | `true`: the cookie only travels over HTTPS. `false` for plain `http://localhost` |
| `public_view` | `false` | `true`: anyone who can reach the site can view everything on it, archived recipes and stored files included, without the password. Changing anything still needs it ([Web interface](interface.md#looking-without-the-password)) |

To change the password, put a new hash in place and restart the server.

### `[importer]`

| Key | Default | Meaning |
|:--|:--|:--|
| `workspace_dir` | `import` | Importer state: manifest, unpacked archives, extractions, drafts, Claude cache |
| `rules` | `import_rules.toml` | Folder rules and ingredient aliases ([Importing recipes](guides/importing.md#collection-rules)) |
| `model` | `claude-opus-5-5` | Claude model for PDF and photo extraction |

### `[backup]`

| Key | Default | Meaning |
|:--|:--|:--|
| `dir` | `backups` | Where `recipes backup rotate` writes its backups and their shared `files/` store |
| `keep` | `50` | How many of the newest rotated backups to keep |

### `[anthropic]`

| Key | Default | Meaning |
|:--|:--|:--|
| `api_key` | empty | API key for the importer's Claude tiers. Empty: use the credentials from `ant auth login` |

## Tests

The test suite reads the same file. It uses a separate `<database>_test` database ([Testing](development/testing.md)).
