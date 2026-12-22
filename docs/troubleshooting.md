# Troubleshooting

| Symptom | Fix |
|:--|:--|
| `No config file found` | Run `recipes config init`, or pass `--config PATH` ([Configuration](configuration.md#finding-the-file)) |
| `database.url is not set` | Add `[database] url = "…"` to `recipes.toml` |
| `unknown key …` / `must be …` | A typo or wrong type in `recipes.toml`. The message names the key; compare with `recipes.example.toml` |
| `warning: … other users can read it` | `chmod 600 recipes.toml` |
| `connection refused` on 5432 | `docker compose up -d`; check `docker compose logs db` |
| `relation "recipe" does not exist` | Run `recipes migrate` |
| Port 5432 already in use | Change the left side of the port mapping in `docker-compose.yml` (e.g. `"5433:5432"`) and the port in `database.url` |
| Port 8000 already in use | Change `server.port` |
| Page loads but shows no recipes | The database is empty: [load some](local-setup.md#5-fill-the-database) |
| Blank page, or 404 for `/` | Build the interface: `cd frontend && npm run build` |
| "Authentication is not configured" (503) | Set `auth.password_hash` and `auth.session_secret` (`recipes auth hash-password`, `recipes auth new-secret`) |
| Login succeeds but you're immediately asked again | Plain http with a secure cookie: set `auth.cookie_secure = false` locally |
| "Too many failed attempts" (429) | 5 wrong passwords in 15 minutes from one address. Wait, or restart the server |
| Every request answers `Forbidden` (403) | `server.proxy_secret` is set, so only the Cloudflare Worker gets in. Leave it empty locally |
| Executable: `not found` although the file is there, or `Error loading shared library` | It is a musl build and the host isn't Alpine (or is older than Alpine 3.25). Run it on Alpine, or from a checkout with `uv` |
| Executable can't find its libraries | It was copied out of its folder. Keep the folder together and link to it ([Server installation](deployment/server.md#install-the-executables)) |
| Importer: `Could not resolve authentication method` | Run `ant auth login` or set `anthropic.api_key`, then `recipes import extract` again |
| Recipe files show "File not found" (404) | The server's `storage.asset_dir` doesn't hold them. Its startup log names the folder (`asset_dir: …`) and warns if it's missing. Copy the files there or fix the setting, then restart: the config is read only at startup. Files imported with another config (e.g. a checkout's `recipes.toml`) go to that config's folder |
| Restore: missing `files/` | A rotated backup needs the `files/` folder next to it ([Backups](guides/backups.md#rotating-backups)) |
| Search results load full-size photos after a restore | Thumbnails aren't in backups: run `recipes thumbnails` |
