"""Only answer the Cloudflare Worker, and see the real client behind it.

In production the Worker (``worker/``) serves the web interface and forwards
``/api/*`` here. Two headers come with every forwarded request:

- ``X-Recipes-Proxy-Secret``: the Worker's ``PROXY_SECRET``, equal to
  ``server.proxy_secret``. A request without it answers 403, so a scanner that
  finds the backend's hostname, or the server's address, can't use it.
- ``X-Recipes-Client-IP``: the visitor's address (Cloudflare's
  ``CF-Connecting-IP``). Without it every request would come from Cloudflare,
  and the login limiter would lock out everyone after five wrong passwords from
  anyone. It is trusted only next to a valid secret.

With ``server.proxy_secret`` empty (local development) nothing is checked.
This is plain ASGI, not ``BaseHTTPMiddleware``, so it adds no thread or task
per request.
"""

from __future__ import annotations

import hmac

from starlette.types import ASGIApp, Receive, Scope, Send

SECRET_HEADER = b"x-recipes-proxy-secret"
CLIENT_HEADER = b"x-recipes-client-ip"


class ProxyGuard:
    def __init__(self, app: ASGIApp, secret: str) -> None:
        self.app = app
        self.secret = secret.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.secret:
            await self.app(scope, receive, send)
            return
        supplied = b""
        client = b""
        for name, value in scope["headers"]:
            if name == SECRET_HEADER:
                supplied = value
            elif name == CLIENT_HEADER:
                client = value
        if not hmac.compare_digest(supplied, self.secret):
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"text/plain"), (b"content-length", b"9")]})
            await send({"type": "http.response.body", "body": b"Forbidden"})
            return
        if client:
            scope = dict(scope, client=(client.decode("latin-1")[:64], 0))
        await self.app(scope, receive, send)
