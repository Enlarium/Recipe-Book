"""Shared-password authentication with a signed session cookie.

One household password protects the API. Logging in with it sets an
HttpOnly cookie holding a token signed with HMAC-SHA256; every protected
route checks that token. Nothing is stored on the server, so changing
``auth.session_secret`` logs out every session.

With ``auth.public_view`` anyone may read (GET) without logging in; every
other method still needs the cookie. So a GET route must never change data.

Configuration (the ``[auth]`` section of the config file):

- ``password_hash``: from ``recipes auth hash-password``.
- ``session_secret``: from ``recipes auth new-secret``.
- ``cookie_secure``: ``true`` (default) sends the cookie over HTTPS only;
  set ``false`` for plain-http local development.
- ``public_view``: ``true`` lets anyone read without the password.

Without a password hash and a secret, protected routes answer 503.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

# Hashing and the `recipes auth` commands need no web framework: they live in
# recipes.passwords, so the admin tool can use them without loading FastAPI.
from recipes.passwords import _b64, _unb64, hash_password, new_secret, prompt_password_hash, verify_password  # noqa: F401

COOKIE_NAME = "recipes_session"
SESSION_SECONDS = 90 * 24 * 3600

# Brute-force guard: at most MAX_FAILURES failed logins per client per window.
MAX_FAILURES = 5
FAILURE_WINDOW_SECONDS = 15 * 60
FAILURE_DELAY_SECONDS = 0.5

_MIN_SECRET_BYTES = 32


# --- Configuration -----------------------------------------------------------


@dataclass(frozen=True)
class AuthConfig:
    password_hash: str
    secret: bytes
    cookie_secure: bool
    public_view: bool


def load_config() -> AuthConfig | None:
    """The ``[auth]`` settings, or None if incomplete."""
    from recipes import config

    settings = config.get().auth
    password_hash = settings.password_hash.strip()
    secret = settings.session_secret.strip().encode()
    if not password_hash or len(secret) < _MIN_SECRET_BYTES:
        return None
    return AuthConfig(password_hash, secret, settings.cookie_secure, settings.public_view)


def _config() -> AuthConfig:
    config = load_config()
    if config is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Authentication is not configured: set auth.password_hash and auth.session_secret in the config file",
        )
    return config


# --- Session tokens ----------------------------------------------------------


def _sign(secret: bytes, payload: str) -> str:
    return _b64(hmac.new(secret, payload.encode(), hashlib.sha256).digest())


def issue_token(secret: bytes, *, now: float | None = None, lifetime: int = SESSION_SECONDS) -> str:
    now = int(time.time() if now is None else now)
    payload = _b64(json.dumps({"iat": now, "exp": now + lifetime}, separators=(",", ":")).encode())
    return f"{payload}.{_sign(secret, payload)}"


def token_is_valid(secret: bytes, token: str | None, *, now: float | None = None) -> bool:
    if not token or token.count(".") != 1:
        return False
    payload, signature = token.split(".")
    if not hmac.compare_digest(signature, _sign(secret, payload)):
        return False
    try:
        claims = json.loads(_unb64(payload))
        expires = int(claims["exp"])
    except (ValueError, KeyError, TypeError):
        return False
    return (time.time() if now is None else now) < expires


# --- Brute-force guard -------------------------------------------------------


class FailureLimiter:
    """Counts failed logins per client in a sliding window (in memory)."""

    def __init__(self, max_failures: int = MAX_FAILURES, window: float = FAILURE_WINDOW_SECONDS):
        self.max_failures = max_failures
        self.window = window
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, client: str, now: float) -> deque[float]:
        q = self._failures.setdefault(client, deque())
        while q and q[0] <= now - self.window:
            q.popleft()
        return q

    def blocked(self, client: str) -> bool:
        with self._lock:
            return len(self._recent(client, time.monotonic())) >= self.max_failures

    def fail(self, client: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._recent(client, now).append(now)
            # Forget idle clients so the table can't grow without bound.
            if len(self._failures) > 10_000:
                for key in [k for k, q in self._failures.items() if not q or q[-1] <= now - self.window]:
                    del self._failures[key]

    def reset(self, client: str) -> None:
        with self._lock:
            self._failures.pop(client, None)


limiter = FailureLimiter()

#: One password check at a time: each scrypt call takes about 16 MB of memory
#: (128 * N * r bytes), so parallel logins would add up on a small machine.
_hashing = threading.Lock()


# --- FastAPI glue ------------------------------------------------------------


#: The methods ``auth.public_view`` opens to everyone. Anything else is a change.
READ_METHODS = frozenset({"GET", "HEAD"})


def _logged_in(config: AuthConfig, request: Request) -> bool:
    return token_is_valid(config.secret, request.cookies.get(COOKIE_NAME))


def require_auth(request: Request) -> None:
    """Dependency for protected routes: 401 without a valid session cookie,
    unless the request only reads and ``auth.public_view`` is on."""
    config = _config()
    if config.public_view and request.method in READ_METHODS:
        return
    if not _logged_in(config, request):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")


class LoginIn(BaseModel):
    password: str


class SessionOut(BaseModel):
    #: Logged in, so allowed to make changes.
    can_edit: bool
    #: Anyone may read without logging in.
    public_view: bool


router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
def login(body: LoginIn, request: Request, response: Response) -> None:
    config = _config()
    client = request.client.host if request.client else "unknown"
    if limiter.blocked(client):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts; try again later")
    with _hashing:
        ok = verify_password(body.password, config.password_hash)
    if not ok:
        limiter.fail(client)
        time.sleep(FAILURE_DELAY_SECONDS)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong password")
    limiter.reset(client)
    response.set_cookie(
        COOKIE_NAME,
        issue_token(config.secret),
        max_age=SESSION_SECONDS,
        path="/",
        httponly=True,
        secure=config.cookie_secure,
        samesite="strict",
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> None:
    config = load_config()
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, secure=bool(config and config.cookie_secure), samesite="strict"
    )


@router.get("/session")
def session_status(request: Request) -> SessionOut:
    """What this visitor may do; 401 when that is nothing (503 when auth isn't configured)."""
    config = _config()
    can_edit = _logged_in(config, request)
    if not can_edit and not config.public_view:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    return SessionOut(can_edit=can_edit, public_view=config.public_view)


if __name__ == "__main__":
    from recipes.cli import main

    raise SystemExit(main(["auth", *sys.argv[1:]]))
