"""The Worker-only guard (recipes.api.proxy) and the health route."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from recipes.api.app import app, get_session
from recipes.api.proxy import ProxyGuard

SECRET = "w" * 48


@pytest.fixture
def guarded():
    inner = FastAPI()

    @inner.get("/who")
    def who(request: Request) -> dict[str, str]:
        return {"client": request.client.host if request.client else ""}

    return TestClient(ProxyGuard(inner, SECRET))


def test_missing_or_wrong_secret_is_forbidden(guarded):
    assert guarded.get("/who").status_code == 403
    assert guarded.get("/who", headers={"X-Recipes-Proxy-Secret": "nope"}).status_code == 403
    assert guarded.get("/who", headers={"X-Recipes-Proxy-Secret": SECRET[:-1]}).status_code == 403


def test_client_ip_header_trusted_only_with_secret(guarded):
    r = guarded.get("/who", headers={"X-Recipes-Proxy-Secret": SECRET, "X-Recipes-Client-IP": "203.0.113.7"})
    assert r.status_code == 200
    assert r.json() == {"client": "203.0.113.7"}
    # Without the client header the socket address stays.
    r = guarded.get("/who", headers={"X-Recipes-Proxy-Secret": SECRET})
    assert r.json() == {"client": "testclient"}


def test_empty_secret_checks_nothing():
    inner = FastAPI()
    inner.get("/")(lambda: {"ok": True})
    assert TestClient(ProxyGuard(inner, "")).get("/").status_code == 200


def test_login_limiter_counts_each_forwarded_client(session, auth_env):
    """Behind the Worker, one visitor's wrong passwords must not lock out the others."""
    app.dependency_overrides[get_session] = lambda: session
    try:
        client = TestClient(ProxyGuard(app, SECRET))

        def login(ip, password):
            return client.post("/api/login", json={"password": password},
                               headers={"X-Recipes-Proxy-Secret": SECRET, "X-Recipes-Client-IP": ip})

        for _ in range(5):
            assert login("198.51.100.1", "nope").status_code == 401
        assert login("198.51.100.1", "nope").status_code == 429
        from conftest import TEST_PASSWORD

        assert login("198.51.100.2", TEST_PASSWORD).status_code == 204
    finally:
        app.dependency_overrides.clear()


def test_health_is_public(session, auth_env):
    app.dependency_overrides[get_session] = lambda: session
    try:
        r = TestClient(app).get("/api/health")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}
    finally:
        app.dependency_overrides.clear()
