"""Files in the web interface: uploading, linking, the display image, and the Files tab."""

import hashlib
import io
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_PASSWORD

from recipes.api import app as app_module
from recipes.api.app import app, get_session
from recipes.storage import files, repository as repo
from recipes.storage.repository import RecipeSpec


@pytest.fixture
def store(tmp_path, set_config):
    set_config(storage={"asset_dir": tmp_path / "assets"})
    return tmp_path / "assets"


@pytest.fixture
def client(session, auth_env, store):
    session.expire_on_commit = False  # as in make_session_factory
    app.dependency_overrides[get_session] = lambda: session
    c = TestClient(app)
    assert c.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 204
    yield c
    app.dependency_overrides.clear()


@pytest.fixture
def recipes(session):
    stew, soup = (repo.create_recipe(session, RecipeSpec(name=n)) for n in ("Stew", "Soup"))
    session.commit()
    return stew.id, soup.id


def upload(client, recipe_id, name, content=b"content"):
    return client.post(f"/api/recipes/{recipe_id}/attachments", params={"filename": name}, content=content)


def stored(store):
    return sorted(p.name for p in (store / "originals").iterdir())


def listed(client):
    return {f["filename"]: f for f in client.get("/api/manage/files").json()}


def roles(file):
    return [(r["recipe"], r["role"]) for r in file["references"]]


def test_upload(client, recipes, store):
    stew, _ = recipes
    r = upload(client, stew, "../notes/Grandma's\nstew.TXT", b"Brown the beef.")
    assert r.status_code == 201
    body = r.json()
    assert body["attached"] is True
    assert body["file"]["filename"] == "Grandma'sstew.TXT"
    assert (body["file"]["content_type"], body["file"]["size"]) == ("text/plain", 15)
    [source] = body["recipe"]["sources"]
    assert (source["source_type"], source["is_origin"], source["is_image"]) == ("attachment", False, False)
    sha = hashlib.sha256(b"Brown the beef.").hexdigest()
    assert stored(store) == [f"{sha}.txt"]
    assert client.get(source["url"]).content == b"Brown the beef."


def test_upload_refusals(client, recipes, store, monkeypatch):
    stew, _ = recipes
    assert upload(client, uuid.uuid4(), "a.txt").status_code == 404
    assert upload(client, stew, "a.txt", b"").status_code == 422
    assert client.post(f"/api/recipes/{stew}/attachments", content=b"x").status_code == 422
    monkeypatch.setattr(app_module, "MAX_UPLOAD_BYTES", 10)
    assert upload(client, stew, "a.txt", b"x" * 10).status_code == 201
    assert upload(client, stew, "b.txt", b"y" * 11).status_code == 413
    # Without a Content-Length the body is counted as it arrives.
    assert upload(client, stew, "c.txt", iter([b"z" * 6, b"z" * 6])).status_code == 413
    assert len(stored(store)) == 1  # no partial files left
    client.post("/api/logout")
    assert upload(client, stew, "d.txt").status_code == 401


def test_uploading_a_stored_file_again(client, recipes, store):
    stew, soup = recipes
    first = upload(client, stew, "a.pdf").json()["file"]["id"]
    again = upload(client, stew, "renamed.pdf").json()
    assert (again["file"]["id"], again["attached"], len(again["recipe"]["sources"])) == (first, True, 1)
    other = upload(client, soup, "a.pdf").json()
    assert (other["file"]["id"], other["attached"], other["recipe"]["sources"]) == (first, False, [])
    assert len(stored(store)) == 1
    # A record whose file went missing gets it back.
    (store / "originals" / stored(store)[0]).unlink()
    upload(client, stew, "other-extension.bin")
    assert client.get(f"/api/assets/{first}").content == b"content"


def test_origin_and_display_image(client, recipes):
    stew, soup = recipes
    doc = upload(client, stew, "stew.docx", b"doc").json()["file"]["id"]
    photo = upload(client, stew, "stew.jpg", b"jpg").json()["file"]["id"]
    heic = upload(client, stew, "stew.heic", b"heic").json()["file"]["id"]
    url = f"/api/recipes/{stew}"
    assert client.get(url).json()["image_url"] is None  # uploads aren't chosen on their own

    body = client.patch(url, json={"source_id": doc, "image_id": photo}).json()
    assert (body["image_id"], body["image_url"], body["full_image_url"]) == (
        photo, f"/api/assets/{photo}/thumbnail", f"/api/assets/{photo}")
    assert [s["id"] for s in body["sources"] if s["is_origin"]] == [doc] == [body["sources"][0]["id"]]
    assert [s["id"] for s in body["sources"] if s["is_image"]] == [photo]
    [hit] = client.get("/api/recipes", params={"q": "stew"}).json()["items"]
    assert hit["image_url"] == body["image_url"]

    for bad in ({"image_id": doc}, {"image_id": heic}, {"image_id": str(uuid.uuid4())}, {"source_id": str(uuid.uuid4())}):
        assert client.patch(url, json=bad).status_code == 422
    # Another recipe can use both without taking them away, and lists them.
    body = client.patch(f"/api/recipes/{soup}", json={"source_id": doc, "image_id": photo}).json()
    assert {s["id"] for s in body["sources"]} == {doc, photo}
    body = client.patch(url, json={"source_id": None, "image_id": None}).json()
    assert body["image_url"] is None and len(body["sources"]) == 3
    assert roles(listed(client)["stew.jpg"]) == [("Soup", "image"), ("Stew", "attachment")]


def test_chosen_image_wins_over_the_automatic_one(client, session, recipes):
    stew, _ = recipes
    auto = repo.register_asset(session, "originals/p.jpg", recipe_id=stew, content_type="image/jpeg", source_type="photo")
    session.commit()
    url = f"/api/recipes/{stew}"
    before = client.get(url).json()
    assert (before["image_id"], before["full_image_url"]) == (None, f"/api/assets/{auto.id}")
    photo = upload(client, stew, "mine.png").json()["file"]["id"]
    assert client.patch(url, json={"image_id": photo}).json()["full_image_url"] == f"/api/assets/{photo}"
    assert client.patch(url, json={"image_id": None}).json()["full_image_url"] == f"/api/assets/{auto.id}"


def test_link_and_remove(client, recipes, store):
    stew, soup = recipes
    photo = upload(client, stew, "p.png").json()["file"]["id"]
    client.patch(f"/api/recipes/{stew}", json={"source_id": photo, "image_id": photo})
    client.patch(f"/api/recipes/{soup}", json={"image_id": photo})
    assert client.put(f"/api/recipes/{soup}/attachments/{photo}").status_code == 422  # Stew has it

    body = client.delete(f"/api/recipes/{stew}/attachments/{photo}").json()
    assert (body["sources"], body["image_url"]) == ([], None)
    assert client.delete(f"/api/recipes/{stew}/attachments/{photo}").status_code == 404
    assert roles(listed(client)["p.png"]) == [("Soup", "image")]  # the other recipe keeps it
    assert len(stored(store)) == 1

    [hit] = client.get("/api/assets", params={"q": "P.P", "unattached": True}).json()
    assert hit["id"] == photo
    assert client.get("/api/assets", params={"q": "%"}).json() == []
    assert len(client.put(f"/api/recipes/{stew}/attachments/{photo}").json()["sources"]) == 1
    assert client.get("/api/assets", params={"unattached": True}).json() == []


def test_deleting_files(client, session, recipes, store):
    stew, soup = recipes
    ids = {}
    for name in ("used.png", "origin.pdf", "free.png", "free.txt"):
        ids[name] = upload(client, stew, name, name.encode()).json()["file"]["id"]
    for name in ("origin.pdf", "free.png", "free.txt"):
        client.delete(f"/api/recipes/{stew}/attachments/{ids[name]}")
    client.patch(f"/api/recipes/{soup}", json={"source_id": ids["origin.pdf"], "is_archived": True})
    files.save_thumbnail(hashlib.sha256(b"free.png").hexdigest(), b"webp")

    before = listed(client)
    assert {n: f["removal"] for n, f in before.items()} == {
        "used.png": None, "origin.pdf": None, "free.png": "delete", "free.txt": "delete"}
    assert before["origin.pdf"]["references"][0]["is_archived"] is True  # archived recipes keep their files

    r = client.post("/api/manage/files/delete", json={"ids": list(ids.values())})
    assert r.status_code == 422 and "origin.pdf, used.png" in r.json()["detail"]
    assert len(stored(store)) == 4
    r = client.post("/api/manage/files/delete", json={"ids": [ids["free.png"], str(uuid.uuid4())]})
    assert r.status_code == 404 and len(stored(store)) == 4

    r = client.post("/api/manage/files/delete", json={"ids": [ids["free.png"], ids["free.txt"]]})
    assert r.json() == {"deleted": 2, "archived": 0}
    assert set(listed(client)) == {"used.png", "origin.pdf"}
    assert len(stored(store)) == 2 and list((store / "thumbnails").iterdir()) == []


def test_deleting_never_leaves_the_store(client, session, recipes, store, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    bad = repo.register_asset(session, "../outside.txt")
    session.commit()
    assert client.post("/api/manage/files/delete", json={"ids": [str(bad.id)]}).status_code == 200
    assert outside.exists()


def test_thumbnail_from_the_browser(client, recipes):
    from PIL import Image

    stew, _ = recipes
    photo = upload(client, stew, "p.png", b"png").json()["file"]["id"]
    text = upload(client, stew, "t.txt", b"txt").json()["file"]["id"]
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), "orange").save(buf, "WEBP")
    webp = buf.getvalue()
    url = f"/api/assets/{photo}/thumbnail"
    assert client.put(url, content=b"<script>").status_code == 422
    assert client.put(f"/api/assets/{text}/thumbnail", content=webp).status_code == 422
    assert client.put(f"/api/assets/{uuid.uuid4()}/thumbnail", content=webp).status_code == 404
    assert client.put(url, content=b"x" * (201 * 1024)).status_code == 413
    assert client.put(url, content=webp).status_code == 204
    r = client.get(url)
    assert (r.headers["content-type"], r.content) == ("image/webp", webp)
    client.put(url, content=webp + b"later")  # the first one stays
    assert client.get(url).content == webp


def test_the_importer_still_reads_uploaded_files(client, session, recipes, store, tmp_path):
    from types import SimpleNamespace

    from recipes.importer.load import Loader, known_checksums

    stew, _ = recipes
    asset_id = upload(client, stew, "stew.xlsx", b"sheet").json()["file"]["id"]
    sha = hashlib.sha256(b"sheet").hexdigest()
    assert sha not in known_checksums(session)
    entry = SimpleNamespace(sha256=sha, path=str(tmp_path / "stew.xlsx"), source_path="stew.xlsx", batch="b")
    assert str(Loader(session, None).asset_for(entry).id) == asset_id  # reused, and now loaded
    session.flush()
    assert sha in known_checksums(session)


def test_deleting_a_file_clears_nothing_by_accident(session, recipes):
    """The database's own rule, for deletions made outside the interface."""
    stew, _ = recipes
    photo = repo.register_asset(session, "originals/x.png", content_type="image/png")
    repo.update_recipe(session, stew, image_id=photo.id)
    assert repo.list_orphan_assets(session) == []
    session.delete(photo)
    session.flush()
    session.expire_all()
    assert repo.get_recipe(session, stew).image_id is None
