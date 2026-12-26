import re
import time

import pytest
from fastapi.testclient import TestClient

from recipes import config
from recipes.api.app import app, get_session
from recipes.api.auth import COOKIE_NAME, hash_password, issue_token, token_is_valid, verify_password

from conftest import TEST_PASSWORD

SECRET = b"s" * 48


@pytest.fixture
def client(session, auth_env):
    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


def login(client, password=TEST_PASSWORD):
    return client.post("/api/login", json={"password": password})


def test_password_hash_round_trip():
    encoded = hash_password("hunter2", n=2**4)
    assert encoded.startswith("scrypt$16$")
    assert verify_password("hunter2", encoded)
    assert not verify_password("hunter3", encoded)
    assert hash_password("hunter2", n=2**4) != encoded  # salted
    assert not verify_password("hunter2", "garbage")
    assert not verify_password("hunter2", "bcrypt$1$2$3$4$5")


def test_tokens():
    token = issue_token(SECRET, now=1000, lifetime=60)
    assert token_is_valid(SECRET, token, now=1059)
    assert not token_is_valid(SECRET, token, now=1060)  # expired
    assert not token_is_valid(b"x" * 48, token, now=1000)  # other secret
    payload, sig = token.split(".")
    forged = issue_token(SECRET, now=5000, lifetime=60).split(".")[0]
    assert not token_is_valid(SECRET, f"{forged}.{sig}", now=1000)  # tampered payload
    assert not token_is_valid(SECRET, f"{payload}.{sig[:-1]}A", now=1000)
    assert not token_is_valid(SECRET, None)
    assert not token_is_valid(SECRET, "nodot")


def test_data_routes_require_login(client):
    for path in ["/api/recipes", "/api/tags", "/api/ingredients?q=a", "/api/recipes/00000000-0000-0000-0000-000000000000"]:
        assert client.get(path).status_code == 401, path
    assert client.get("/api/session").status_code == 401


def test_static_page_is_public(client):
    assert client.get("/").status_code == 200


def test_login_sets_cookie(client):
    r = login(client)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    for attr in ["HttpOnly", "SameSite=strict", "Path=/", "Max-Age=7776000"]:
        assert attr.lower() in cookie.lower()
    assert "secure" not in cookie.lower()  # auth.cookie_secure = false in tests
    session = client.get("/api/session")
    assert (session.status_code, session.json()) == (200, {"can_edit": True, "public_view": False})
    assert client.get("/api/tags").status_code == 200


def test_secure_cookie_by_default(client, set_config):
    set_config(auth={"cookie_secure": config.AuthSettings().cookie_secure})
    assert "secure" in login(client).headers["set-cookie"].lower()


def test_wrong_password(client):
    r = login(client, "nope")
    assert r.status_code == 401
    assert "set-cookie" not in r.headers
    assert client.get("/api/tags").status_code == 401


def test_forged_cookie_rejected(client):
    client.cookies.set(COOKIE_NAME, issue_token(b"x" * 48))
    assert client.get("/api/tags").status_code == 401


def test_expired_cookie_rejected(client):
    client.cookies.set(COOKIE_NAME, issue_token(SECRET, now=time.time() - 100, lifetime=50))
    assert client.get("/api/tags").status_code == 401


def test_changing_secret_logs_everyone_out(client, set_config):
    login(client)
    set_config(auth={"session_secret": "t" * 48})
    assert client.get("/api/tags").status_code == 401


def test_logout(client):
    login(client)
    r = client.post("/api/logout")
    assert r.status_code == 204
    assert COOKIE_NAME in r.headers["set-cookie"]
    assert client.get("/api/tags").status_code == 401


def test_rate_limit(client):
    for _ in range(5):
        assert login(client, "nope").status_code == 401
    assert login(client).status_code == 429  # even the right password, while blocked


def test_success_resets_failures(client):
    for _ in range(4):
        login(client, "nope")
    assert login(client).status_code == 204
    for _ in range(4):
        assert login(client, "nope").status_code == 401


@pytest.mark.parametrize("missing", ["password_hash", "session_secret"])
def test_unconfigured_auth_fails_closed(client, set_config, missing):
    set_config(auth={missing: ""})
    assert client.get("/api/tags").status_code == 503
    assert login(client).status_code == 503


def test_short_secret_counts_as_unconfigured(client, set_config):
    set_config(auth={"session_secret": "short"})
    assert client.get("/api/tags").status_code == 503


# --- auth.public_view: reading without the password ----------------------------


@pytest.fixture
def public(client, set_config):
    set_config(auth={"public_view": True})
    return client


def _data_routes():
    """(method, path) of every route behind the login, with ids filled in."""
    # Read from the OpenAPI description, so a route added later is covered too.
    for path, operations in app.openapi()["paths"].items():
        if path in ("/api/login", "/api/logout", "/api/session"):
            continue
        for method in operations:
            yield method.upper(), re.sub(r"\{[^}]*\}", "00000000-0000-0000-0000-000000000000", path)


def test_public_view_reads_without_login(public):
    for path in ["/api/recipes", "/api/tags", "/api/ingredients?q=a", "/api/units", "/api/assets", "/api/manage/files"]:
        assert public.get(path).status_code == 200, path
    assert public.get("/api/session").json() == {"can_edit": False, "public_view": True}
    reads = [path for method, path in _data_routes() if method == "GET"]
    assert reads
    for path in reads:
        assert public.get(path).status_code != 401, path


def test_public_view_refuses_every_change(public):
    writes = [(method, path) for method, path in _data_routes() if method != "GET"]
    assert len(writes) > 20
    for method, path in writes:
        assert public.request(method, path, json={}).status_code == 401, (method, path)


def test_public_view_edits_after_login(public):
    assert public.post("/api/recipes", json={"name": "Soup"}).status_code == 401
    login(public)
    assert public.get("/api/session").json() == {"can_edit": True, "public_view": True}
    assert public.post("/api/recipes", json={"name": "Soup"}).status_code == 201
    public.post("/api/logout")
    assert public.post("/api/recipes", json={"name": "Stew"}).status_code == 401
    assert public.get("/api/recipes").json()["total"] == 1


def test_public_view_is_off_by_default():
    assert config.AuthSettings().public_view is False


def test_public_view_still_needs_auth_configured(public, set_config):
    set_config(auth={"password_hash": ""})
    assert public.get("/api/tags").status_code == 503
    assert public.get("/api/session").status_code == 503
