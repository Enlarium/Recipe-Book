"""The shared password and secrets, without any web framework.

``recipes auth hash-password`` and ``recipes auth new-secret`` run from here, and
:mod:`recipes.api.auth` (the login route) uses the same functions. Keeping them
apart means the admin tool doesn't load FastAPI to print a random string.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sys

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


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
