"""Many requests at once on a small server: one worker thread, a small connection pool.

The other API tests share one session, so they never touch the pool. These use the
app's own sessions, on a real pool and in one event loop, as in production.
"""

import asyncio

import anyio.to_thread
import httpx2 as httpx
import pytest

from recipes import config
from recipes.api import app as app_module
from recipes.storage import files, make_engine, make_session_factory, repository as repo

REQUESTS = 12


@pytest.fixture
def asset_ids(make_db, monkeypatch, auth_env):
    """Stored photos with thumbnails, in a database that the app reaches through its pool."""
    url = make_db("concurrency", "head").url.render_as_string(hide_password=False)
    # The production pool, except that a deadlock fails in a second rather than 30.
    engine = make_engine(url, pool_timeout=1)
    factory = make_session_factory(engine)
    monkeypatch.setattr(app_module, "_session_factory", lambda: factory)
    ids = []
    with factory() as session:
        for i in range(REQUESTS):
            checksum = f"{i:064x}"
            files.save_thumbnail(checksum, b"RIFF0000WEBP")
            asset = repo.register_asset(
                session, f"originals/{checksum}.jpg", content_type="image/jpeg", checksum=checksum
            )
            ids.append(asset.id)
        session.commit()
    yield ids
    engine.dispose()


def get_all(paths):
    """The status of each path, all requested at the same moment."""
    token = app_module.auth.issue_token(config.get().auth.session_secret.encode())

    async def run():
        anyio.to_thread.current_default_thread_limiter().total_tokens = 1  # server.threads
        transport = httpx.ASGITransport(app=app_module.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", cookies={app_module.auth.COOKIE_NAME: token}
        ) as client:
            responses = await asyncio.gather(*(client.get(p) for p in paths))
        return [r.status_code for r in responses]

    return asyncio.run(run())


def test_many_photos_at_once(asset_ids):
    assert get_all([f"/api/assets/{i}/thumbnail" for i in asset_ids]) == [200] * REQUESTS


def test_many_lists_at_once(asset_ids):
    assert get_all(["/api/recipes", "/api/assets"] * (REQUESTS // 2)) == [200] * REQUESTS
