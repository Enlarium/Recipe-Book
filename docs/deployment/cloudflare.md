# Deploying on Cloudflare

The web interface runs as a Cloudflare Worker. recipes-server and PostgreSQL stay on the VM. The Worker serves the built page from Cloudflare's static assets and forwards every `/api/*` request to the VM:

```
browser ──https──> Worker (recipes.example.com)
                     ├─ /, /app-*.js, /fonts/…   static assets, never reach the VM
                     └─ /api/*  rate limit, Origin check, size cap (256 KB; uploads 25 MB), add secret
                                  │
                                  └─https──> Cloudflare Tunnel (recipes-origin.example.com)
                                               └─> cloudflared on the VM ─> 127.0.0.1:8000 recipes-server
```

The page and the API share one origin, so the session cookie works as it does locally and no CORS setup is needed. The VM opens **no inbound ports**: `cloudflared` dials out to Cloudflare. recipes-server keeps listening on `127.0.0.1`.

## 1. The tunnel (on the VM)

You need a domain on Cloudflare. In the dashboard, go to **Zero Trust → Networks → Tunnels → Create a tunnel** (type *Cloudflared*). Name it `recipes`, and copy the token from the install command it shows (the long value after `service install`). Don't run that command on the VM: Alpine has no cloudflared package, and `cloudflared service install` writes a systemd or SysV service, not an OpenRC one. Instead, install Cloudflare's static `cloudflared-linux-amd64` release (a Go program, so it runs on musl) and the OpenRC script [`packaging/openrc/cloudflared`](../../packaging/openrc/cloudflared):

```bash
doas install -m 755 cloudflared-linux-amd64 /usr/local/bin/cloudflared
doas addgroup -S cloudflared && doas adduser -S -D -H -s /sbin/nologin -G cloudflared cloudflared
doas install -m 755 packaging/openrc/cloudflared /etc/init.d/
doas install -m 600 /dev/null /etc/conf.d/cloudflared
echo 'TUNNEL_TOKEN="<token>"' | doas tee /etc/conf.d/cloudflared
doas rc-update add cloudflared default && doas rc-service cloudflared start
```

The token reaches cloudflared through its environment, so it doesn't show in the process list. Update cloudflared by replacing the binary and restarting the service: self-updates are off.

Then add a **public hostname**: `recipes-origin.example.com` → service `http://127.0.0.1:8000`.

cloudflared uses about 30–50 MB. On the E2.1.Micro, that comes out of the half of RAM not reserved for PostgreSQL and the server. The script caps it like the server, at `memory.high 80M` / `memory.max 120M`.

## 2. The shared secret

The tunnel hostname is public: anyone who finds it can send requests. The Worker adds a secret header to each request it forwards, and recipes-server refuses everything without it (403).

```bash
recipes auth new-secret            # prints a random value
```

Put the value in `/etc/recipes/recipes.toml` and restart the server:

```toml
[server]
host = "127.0.0.1"
proxy_secret = '<value>'

[auth]
cookie_secure = true
```

The same setting makes the server use the visitor's address, which the Worker sends as `X-Recipes-Client-IP`, for the login limiter. Without it, every request would appear to come from Cloudflare, and five wrong passwords from anyone would lock everyone out.

Check it: `curl https://recipes-origin.example.com/api/health` should answer `Forbidden`.

## 3. The Worker (from a checkout)

```bash
cd frontend && npm install && cd ../worker && npm install
npx wrangler login
```

In `worker/wrangler.jsonc`, set `BACKEND_ORIGIN` to the tunnel hostname. To serve on your own domain, uncomment `routes`. Then:

```bash
npx wrangler secret put PROXY_SECRET    # paste the value from step 2
npm run deploy                          # builds the interface into worker/public/, then deploys
```

`https://recipes.example.com/api/health` should now answer `{"status":"ok"}`.

After a frontend or Worker change, run `npm run deploy` again. After a backend change, rebuild and restart recipes-server as usual ([Server installation](server.md#upgrading)). The two halves deploy separately, so an API change should keep the old page working until the new one is deployed.

## Local test of the Worker

```bash
uv run recipes-server                    # with server.proxy_secret = 'dev-secret' in recipes.toml
printf 'BACKEND_ORIGIN=http://127.0.0.1:8000\nPROXY_SECRET=dev-secret\n' > worker/.dev.vars
cd worker && npm run dev                 # http://localhost:8787
```

`npm test` runs the Worker's unit tests. `npm run typecheck` checks types (it regenerates `worker-configuration.d.ts` from `wrangler.jsonc` first).

## What the Worker enforces

| Rule | Value | Where |
|:--|:--|:--|
| Login attempts per visitor | 10 / minute (and the server's own 5 failures / 15 min) | `wrangler.jsonc` `LOGIN_LIMIT` |
| API requests per visitor | 300 / minute | `wrangler.jsonc` `API_LIMIT` |
| Request body | 256 KiB; 25 MiB on the upload route, streamed through | `src/limits.ts` |
| Backend time limit | 30 s → 504; 5 minutes for an upload | `src/limits.ts` |
| Writes (POST/PUT/PATCH/DELETE) | only with `Origin` = this site | `src/index.ts` |
| Backend down | 502 JSON the page shows; GETs retried once | `src/index.ts` |
| API caching | `no-store` unless the server says otherwise (files: `private`) | `src/index.ts` |

Cloudflare's rate limits are counted per location and are approximate. They are there to keep floods off the 1/8-core VM, not to count exactly. Static files get a strict Content-Security-Policy and other security headers from `worker/public/_headers`, which `frontend/build.mjs --worker` writes.
