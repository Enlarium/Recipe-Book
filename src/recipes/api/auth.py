"""Shared-password authentication with a signed session cookie.

One household password protects the API. Logging in with it sets an
HttpOnly cookie holding a token signed with HMAC-SHA256; every protected
route checks that token. Nothing is stored on the server, so changing
``auth.session_secret`` logs out every session.

Configuration (the ``[auth]`` section of the config file):

- ``password_hash``: from ``recipes auth hash-password``.
- ``session_secret``: from ``recipes auth new-secret``.
- ``cookie_secure``: ``true`` (default) sends the cookie over HTTPS only;
  set ``false`` for plain-http local development.

Without a password hash and a secret, protected routes answer 503.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

COOKIE_NAME = "recipes_session"
SESSION_SECONDS = 90 * 24 * 3600

# Brute-force guard: at most MAX_FAILURES failed logins per client per window.
MAX_FAILURES = 5
FAILURE_WINDOW_SECONDS = 15 * 60
FAILURE_DELAY_SECONDS = 0.5

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_MIN_SECRET_BYTES = 32


# --- Password hashing --------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def hash_password(password: str, *, n: int = _SCRYPT_N, r: int = _SCRYPT_R, p: int = _SCRYPT_P) -> str:
    """``scrypt$n$r$p$salt$hash`` with a random salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = encoded.split("$")
        if scheme != "scrypt":
            return False
        expected = _unb64(digest)
        actual = hashlib.scrypt(
            password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p),
            dklen=len(expected), maxmem=256 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# --- Configuration -----------------------------------------------------------


@dataclass(frozen=True)
class AuthConfig:
    password_hash: str
    secret: bytes
    cookie_secure: bool


def load_config() -> AuthConfig | None:
    """The ``[auth]`` settings, or None if incomplete."""
    from recipes import config

    settings = config.get().auth
    password_hash = settings.password_hash.strip()
    secret = settings.session_secret.strip().encode()
    if not password_hash or len(secret) < _MIN_SECRET_BYTES:
        return None
    return AuthConfig(password_hash, secret, settings.cookie_secure)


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


def require_auth(request: Request) -> None:
    """Dependency for protected routes: 401 without a valid session cookie."""
    config = _config()
    if not token_is_valid(config.secret, request.cookies.get(COOKIE_NAME)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")


class LoginIn(BaseModel):
    password: str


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


@router.get("/session", status_code=status.HTTP_204_NO_CONTENT)
def session_status(request: Request) -> None:
    """204 when logged in, 401 when not (503 when auth isn't configured)."""
    require_auth(request)


# --- CLI ---------------------------------------------------------------------


def new_secret() -> str:
    return secrets.token_urlsafe(48)


def prompt_password_hash() -> str | None:
    """Ask for the shared password twice; its hash, or None (with a message) on a mistake."""
    import getpass

    password = getpass.getpass("Password: ")
    if not password:
        print("The password cannot be empty.", file=sys.stderr)
        return None
    if getpass.getpass("Repeat: ") != password:
        print("The passwords don't match.", file=sys.stderr)
        return None
    return hash_password(password)


def add_arguments(sub) -> None:
    """``recipes auth`` subcommands (``sub`` is an argparse subparsers object)."""
    sub.add_parser("hash-password", help="prompt for the shared password and print auth.password_hash")
    sub.add_parser("new-secret", help="print a random auth.session_secret")


def run(args) -> int:
    if args.auth_command == "new-secret":
        print(new_secret())
        return 0
    encoded = prompt_password_hash()
    if encoded is None:
        return 1
    print(encoded)
    return 0


if __name__ == "__main__":
    from recipes.cli import main

    raise SystemExit(main(["auth", *sys.argv[1:]]))
