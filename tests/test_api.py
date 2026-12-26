import gzip
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_PASSWORD

from recipes.api.app import app, get_session
from recipes.storage import repository as repo
from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, RecipeSpec


@pytest.fixture
def client(session, auth_env):
    app.dependency_overrides[get_session] = lambda: session
    c = TestClient(app)
    assert c.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 204
    yield c
    app.dependency_overrides.clear()


@pytest.fixture
def data(session):
    category = repo.get_tag_category(session, "Recipe category")
    season = repo.get_tag_category(session, "Season")
    soup = repo.create_tag(session, "Soup", category.id)
    stew = repo.create_tag(session, "Stew", category.id, parent_id=soup.id)
    winter = repo.create_tag(session, "Winter", season.id)
    beef = repo.create_ingredient(session, "Beef")
    pork = repo.create_ingredient(session, "Pork")
    lb = repo.get_unit(session, "lb")
    stew_recipe = repo.create_recipe(
        session,
        RecipeSpec(
            name="Beef Stew",
            rating=4,
            configurations=[
                ConfigurationSpec(
                    "6 servings",
                    servings=6,
                    positions=[
                        PositionSpec([OptionSpec(beef.id, 2, lb.id, "cubed"), OptionSpec(pork.id, 2, lb.id)])
                    ],
                )
            ],
            instructions=["Brown.", "Braise."],
            tag_ids=[stew.id, winter.id],
        ),
    )
    repo.create_recipe(session, RecipeSpec(name="Tomato Soup", tag_ids=[soup.id]))
    # Committed (to the test's savepoint) so that a rejected write rolling back keeps it.
    session.commit()
    return dict(soup=soup, stew=stew, winter=winter, recipe=stew_recipe)


def test_search(client, data):
    r = client.get("/api/recipes", params={"q": "stew"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    [hit] = body["items"]
    assert hit["image_url"] is None
    assert hit["name"] == "Beef Stew"
    assert {(t["category"], t["name"]) for t in hit["tags"]} == {("Recipe category", "Stew"), ("Season", "Winter")}


def test_search_repeated_tags(client, data):
    def search(*tags):
        r = client.get("/api/recipes", params=[("tag", str(t.id)) for t in tags])
        return [x["name"] for x in r.json()["items"]]

    assert search(data["soup"]) == ["Beef Stew", "Tomato Soup"]
    assert search(data["soup"], data["winter"]) == ["Beef Stew"]


def test_search_rejects_bad_tag(client, data):
    assert client.get("/api/recipes", params={"tag": "nope"}).status_code == 422


def test_recipe_detail(client, data):
    r = client.get(f"/api/recipes/{data['recipe'].id}")
    assert r.status_code == 200
    body = r.json()
    assert body["instructions"] == ["Brown.", "Braise."]
    [config] = body["configurations"]
    assert config["is_default"] is True
    assert config["id"] == str(data["recipe"].default_configuration_id)
    assert body["sources"] == []
    [line] = config["ingredients"]
    assert (line["ingredient"], line["unit"], line["preparation"]) == ("Beef", "lb", "cubed")
    assert [s["ingredient"] for s in line["substitutions"]] == ["Pork"]


def test_recipe_not_found(client, data):
    assert client.get(f"/api/recipes/{uuid.uuid4()}").status_code == 404


def test_tags_grouped_by_category(client, data):
    body = client.get("/api/tags").json()
    by_cat = {c["name"]: [t["name"] for t in c["tags"]] for c in body}
    assert by_cat["Recipe category"] == ["Soup", "Stew"]
    assert by_cat["Season"] == ["Winter"]
    assert by_cat["Equipment"] == []
    stew = next(t for c in body for t in c["tags"] if t["name"] == "Stew")
    assert stew["parent_id"] == str(data["soup"].id)


def test_index_page_served(client):
    # Needs the built web interface (cd frontend && npm run build).
    r = client.get("/", headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200
    assert re.search(r'src="app-[A-Z0-9]{8}\.js"', r.text)
    assert r.headers["cache-control"] == "no-cache"


def test_built_files_are_cached_and_precompressed(tmp_path):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient as PlainClient

    from recipes.api.static import BuiltFiles

    (tmp_path / "index.html").write_text("<html>page</html>")
    (tmp_path / "index.html.br").write_bytes(b"brotli bytes")
    (tmp_path / "index.html.gz").write_bytes(gzip.compress(b"<html>from gzip</html>"))
    (tmp_path / "app-ABCD1234.js").write_text("js")
    (tmp_path / "app-ABCD1234.js.gz").write_bytes(gzip.compress(b"js"))
    client = PlainClient(Starlette())
    client.app.mount("/", BuiltFiles(tmp_path))

    r = client.get("/", headers={"Accept-Encoding": "identity"})
    assert (r.text, r.headers["cache-control"], r.headers["vary"]) == ("<html>page</html>", "no-cache", "Accept-Encoding")
    assert "content-encoding" not in r.headers
    r = client.get("/", headers={"Accept-Encoding": "gzip, br"})
    assert r.headers["content-encoding"] == "br" and r.headers["content-type"].startswith("text/html")
    assert r.headers["content-length"] == str(len(b"brotli bytes"))
    r = client.get("/", headers={"Accept-Encoding": "gzip, br;q=0"})
    assert r.headers["content-encoding"] == "gzip" and r.text == "<html>from gzip</html>"
    r = client.get("/app-ABCD1234.js", headers={"Accept-Encoding": "br"})  # no .br copy: plain
    assert r.text == "js" and r.headers["cache-control"] == "public, max-age=31536000, immutable"
    again = client.get("/app-ABCD1234.js", headers={"Accept-Encoding": "br", "If-None-Match": r.headers["etag"]})
    assert again.status_code == 304


def test_search_ingredient_filters(client, session, data):
    beef = repo.resolve_ingredient(session, "Beef")

    def names(**params):
        r = client.get("/api/recipes", params=params)
        assert r.status_code == 200, r.text
        return sorted(x["name"] for x in r.json()["items"])

    assert names(ingredient=str(beef.id)) == ["Beef Stew"]
    assert names(exclude_ingredient=str(beef.id)) == ["Tomato Soup"]
    assert names(optional_ingredient=str(beef.id), min_optional=0) == ["Beef Stew", "Tomato Soup"]


def test_search_sort_parameters(client, data):
    def names(**params):
        return [x["name"] for x in client.get("/api/recipes", params=params).json()["items"]]

    assert names(sort="name") == ["Beef Stew", "Tomato Soup"]
    assert names(sort="name", desc=1, seed="abc") == ["Tomato Soup", "Beef Stew"]
    assert names(sort="category", desc=1) == names(sort="category")[::-1]
    assert client.get("/api/recipes", params={"sort": "rating"}).status_code == 422


def test_search_seeded_order_pages(client, data):
    def page(offset):
        r = client.get("/api/recipes", params={"seed": "abc", "limit": 1, "offset": offset})
        return r.json()

    first, second = page(0), page(1)
    assert first["total"] == second["total"] == 2
    assert {first["items"][0]["name"], second["items"][0]["name"]} == {"Beef Stew", "Tomato Soup"}
    assert page(0) == first


def test_ingredient_autocomplete(client, session, data):
    beef = repo.resolve_ingredient(session, "Beef")
    repo.add_alias(session, beef.id, "Chuck roast")
    ground = repo.create_ingredient(session, "Ground beef", parent_id=beef.id)
    body = client.get("/api/ingredients", params={"q": "beef"}).json()
    assert [(i["name"], i["parent"]) for i in body] == [("Beef", None), ("Ground beef", "Beef")]
    [hit] = client.get("/api/ingredients", params={"q": "chuck"}).json()
    assert (hit["name"], hit["matched_alias"]) == ("Beef", "Chuck roast")
    by_id = client.get("/api/ingredients", params=[("id", str(ground.id))]).json()
    assert [i["name"] for i in by_id] == ["Ground beef"]
    assert client.get("/api/ingredients", params={"q": "  "}).json() == []


def test_assets(client, session, data, tmp_path, set_config):
    set_config(storage={"asset_dir": tmp_path})
    (tmp_path / "originals").mkdir()
    (tmp_path / "originals" / "a.pdf").write_bytes(b"%PDF-1.4 test")
    (tmp_path / "originals" / "p.jpg").write_bytes(b"\xff\xd8 jpeg")
    (tmp_path / "originals" / "x.html").write_bytes(b"<script>")
    recipe = data["recipe"]
    doc = repo.register_asset(session, "originals/a.pdf", recipe_id=recipe.id, original_filename="Stew.pdf",
                              content_type="application/pdf", source_type="original document")
    photo = repo.register_asset(session, "originals/p.jpg", recipe_id=recipe.id, content_type="image/jpeg",
                                source_type="photo")
    page = repo.register_asset(session, "originals/x.html", content_type="text/html")
    missing = repo.register_asset(session, "originals/gone.pdf", content_type="application/pdf")
    escape = repo.register_asset(session, "../outside.txt", content_type="text/plain")
    (tmp_path.parent / "outside.txt").write_text("secret")
    repo.update_recipe(session, recipe.id, source_id=doc.id)
    session.expire_all()

    body = client.get(f"/api/recipes/{recipe.id}").json()
    assert [s["filename"] for s in body["sources"]] == ["Stew.pdf", None]
    assert body["sources"][0]["url"] == f"/api/assets/{doc.id}"
    assert body["image_url"] == f"/api/assets/{photo.id}/thumbnail"
    [hit] = client.get("/api/recipes", params={"q": "stew"}).json()["items"]
    assert hit["image_url"] == f"/api/assets/{photo.id}/thumbnail"

    r = client.get(f"/api/assets/{doc.id}")
    assert r.status_code == 200
    assert r.content == b"%PDF-1.4 test"
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    assert client.get(f"/api/assets/{page.id}").headers["content-disposition"].startswith("attachment")
    assert client.get(f"/api/assets/{missing.id}").status_code == 404
    assert client.get(f"/api/assets/{escape.id}").status_code == 404
    assert client.get(f"/api/assets/{uuid.uuid4()}").status_code == 404
    client.post("/api/logout")
    assert client.get(f"/api/assets/{doc.id}").status_code == 401


def test_asset_caching(client, session, tmp_path, set_config):
    set_config(storage={"asset_dir": tmp_path})
    (tmp_path / "originals").mkdir()
    (tmp_path / "originals" / "a.pdf").write_bytes(b"%PDF-1.4 test")
    doc = repo.register_asset(session, "originals/a.pdf", content_type="application/pdf", checksum="abc123")
    r = client.get(f"/api/assets/{doc.id}")
    assert (r.headers["etag"], r.headers["cache-control"]) == ('"abc123"', "private, max-age=2592000")
    again = client.get(f"/api/assets/{doc.id}", headers={"If-None-Match": '"abc123"'})
    assert again.status_code == 304 and again.content == b""
    assert client.get(f"/api/assets/{doc.id}", headers={"If-None-Match": '"other"'}).status_code == 200


def test_asset_thumbnail(client, session, tmp_path, set_config):
    from PIL import Image

    from recipes.storage import files

    set_config(storage={"asset_dir": tmp_path})
    (tmp_path / "originals").mkdir()
    Image.new("RGB", (1600, 1200), "orange").save(tmp_path / "originals" / "p.jpg")
    photo = repo.register_asset(session, "originals/p.jpg", content_type="image/jpeg", checksum="feed")

    r = client.get(f"/api/assets/{photo.id}/thumbnail")  # none made yet: the photo itself
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == (tmp_path / "originals" / "p.jpg").read_bytes()

    assert files.make_thumbnail("originals/p.jpg", "feed")
    r = client.get(f"/api/assets/{photo.id}/thumbnail")
    assert (r.status_code, r.headers["content-type"], r.headers["etag"]) == (200, "image/webp", '"feed-thumb"')
    with Image.open(files.thumbnail_path("feed")) as im:
        assert im.size == (320, 240)
    assert client.get(f"/api/assets/{photo.id}/thumbnail", headers={"If-None-Match": '"feed-thumb"'}).status_code == 304
    assert client.get(f"/api/assets/{uuid.uuid4()}/thumbnail").status_code == 404
    (tmp_path / "originals" / "bad.jpg").write_bytes(b"not an image")
    assert files.make_thumbnail("originals/bad.jpg", "bad") is False
    # The preview endpoint is gone: the browser makes previews itself now.
    assert client.get(f"/api/assets/{photo.id}/preview").status_code == 404


def test_thread_limit_and_docs(session, auth_env, set_config):
    import anyio.to_thread

    from recipes.api import app as app_module

    set_config(server={"threads": 3})
    with TestClient(app_module.app) as c:  # runs the lifespan
        assert c.portal.call(lambda: anyio.to_thread.current_default_thread_limiter().total_tokens) == 3
        # recipes-server turns the API docs on only with server.api_docs.
        assert c.get("/openapi.json").status_code == 404
        assert c.get("/docs").status_code == 404


# --- Editing -----------------------------------------------------------------------


def _config(body, config_id=None):
    configs = body["configurations"]
    return next(c for c in configs if c["id"] == config_id) if config_id else next(c for c in configs if c["is_default"])


def _lines(config):
    """A configuration's lines as an editing request would send them back."""
    def option(o):
        return {k: o[k] for k in ("ingredient_id", "quantity", "unit_id", "preparation", "notes")}

    return [
        {"option": option(line), "substitutions": [option(s) for s in line["substitutions"]],
         "line_notes": line["line_notes"]}
        for line in config["ingredients"]
    ]


def test_patch_recipe_fields_and_tags(client, data):
    rid = data["recipe"].id
    r = client.patch(f"/api/recipes/{rid}", json={
        "name": "  Hearty Stew ", "description": "", "notes": "Better the next day.", "rating": 5,
        "cooking_time_seconds": 7200, "tag_ids": [str(data["soup"].id)],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["name"], body["description"], body["notes"], body["rating"]) == (
        "Hearty Stew", None, "Better the next day.", 5)
    assert body["cooking_time_seconds"] == 7200
    assert [t["name"] for t in body["tags"]] == ["Soup"]
    # Fields left out keep their value.
    body = client.patch(f"/api/recipes/{rid}", json={"rating": None}).json()
    assert (body["name"], body["rating"], body["notes"]) == ("Hearty Stew", None, "Better the next day.")
    assert client.get(f"/api/recipes/{rid}").json()["name"] == "Hearty Stew"


def test_patch_recipe_new_tags(client, session, data):
    rid = data["recipe"].id
    season = repo.get_tag_category(session, "Season")
    summer = repo.create_tag(session, "Summer", season.id)
    summer.is_archived = True
    session.commit()
    keep = [str(data["stew"].id)]
    r = client.patch(f"/api/recipes/{rid}", json={"tag_ids": keep, "new_tags": [
        {"category": "Equipment", "name": " Dutch oven "},
        {"category": "Season", "name": "WINTER"},  # an existing tag, any case
        {"category": "season", "name": "summer"},  # an archived one comes back
    ]})
    assert r.status_code == 200, r.text
    tags = {(t["category"], t["name"]) for t in r.json()["tags"]}
    assert tags == {("Recipe category", "Stew"), ("Equipment", "Dutch oven"), ("Season", "Winter"), ("Season", "Summer")}
    assert not any(t["is_archived"] for t in r.json()["tags"])
    equipment = next(c for c in client.get("/api/tags").json() if c["name"] == "Equipment")
    assert [t["name"] for t in equipment["tags"]] == ["Dutch oven"]
    # Asking again reuses the tag rather than making a second one.
    r = client.patch(f"/api/recipes/{rid}", json={"tag_ids": [], "new_tags": [{"category": "Equipment", "name": "dutch OVEN"}]})
    assert [t["name"] for t in r.json()["tags"]] == ["Dutch oven"]
    equipment = next(c for c in client.get("/api/tags").json() if c["name"] == "Equipment")
    assert len(equipment["tags"]) == 1


def test_patch_recipe_new_tags_rejects_bad_input(client, data):
    rid = data["recipe"].id
    url = f"/api/recipes/{rid}"
    assert client.patch(url, json={"tag_ids": [], "new_tags": [{"category": "Nope", "name": "x"}]}).status_code == 422
    assert client.patch(url, json={"new_tags": [{"category": "Season", "name": "x"}]}).status_code == 422
    assert client.patch(url, json={"tag_ids": [], "new_tags": [{"category": "Season", "name": " "}]}).status_code == 422
    # Nothing was created or changed.
    assert {t["name"] for t in client.get(url).json()["tags"]} == {"Stew", "Winter"}


def test_patch_recipe_rejects_bad_input(client, data):
    rid = data["recipe"].id
    assert client.patch(f"/api/recipes/{rid}", json={"name": "  "}).status_code == 422
    assert client.patch(f"/api/recipes/{rid}", json={"name": None}).status_code == 422
    assert client.patch(f"/api/recipes/{rid}", json={"rating": 6}).status_code == 422
    assert client.patch(f"/api/recipes/{rid}", json={"cooking_time_seconds": -1}).status_code == 422
    assert client.patch(f"/api/recipes/{rid}", json={"is_archived": None}).status_code == 422
    assert client.patch(f"/api/recipes/{rid}", json={"tag_ids": [str(uuid.uuid4())]}).status_code == 404
    other = client.get("/api/recipes", params={"q": "tomato"}).json()["items"][0]["id"]
    other_config = _config(client.get(f"/api/recipes/{rid}").json())["id"]
    assert client.patch(f"/api/recipes/{other}", json={"default_configuration_id": other_config}).status_code == 422
    assert client.patch(f"/api/recipes/{uuid.uuid4()}", json={"rating": 3}).status_code == 404
    assert client.get(f"/api/recipes/{rid}").json()["name"] == "Beef Stew"


def test_put_instructions(client, data):
    rid = data["recipe"].id
    r = client.put(f"/api/recipes/{rid}/instructions", json={"instructions": ["Braise.", " Serve. ", "Brown."]})
    assert r.status_code == 200, r.text
    assert r.json()["instructions"] == ["Braise.", "Serve.", "Brown."]
    r = client.put(f"/api/recipes/{rid}/instructions", json={"instructions": ["Serve."]})
    assert r.json()["instructions"] == ["Serve."]
    assert client.put(f"/api/recipes/{rid}/instructions", json={"instructions": [""]}).status_code == 422


def test_put_configuration_lines(client, session, data):
    rid = data["recipe"].id
    beef = repo.resolve_ingredient(session, "Beef")
    repo.add_alias(session, beef.id, "Chuck")
    config = _config(client.get(f"/api/recipes/{rid}").json())
    lines = _lines(config)
    lines[0]["option"]["quantity"] = "2.5"
    lines.append({"option": {"ingredient_name": "chuck", "quantity": 1}, "substitutions": []})
    lines.append({
        "option": {"ingredient_name": "Smoked paprika", "preparation": "sweet"},
        "substitutions": [{"ingredient_name": "Paprika", "notes": "less smoky"}],
        "line_notes": "to taste",
    })
    r = client.put(f"/api/recipes/{rid}/configurations/{config['id']}", json={
        "name": "Big pot", "servings": 8, "ingredients": lines,
    })
    assert r.status_code == 200, r.text
    new = _config(r.json(), config["id"])
    assert (new["name"], float(new["servings"]), new["is_default"]) == ("Big pot", 8, True)
    got = [(i["ingredient"], i["quantity"], i["preparation"], i["line_notes"]) for i in new["ingredients"]]
    assert got == [("Beef", "2.5", "cubed", None), ("Beef", "1", None, None),
                   ("Smoked paprika", None, "sweet", "to taste")]
    assert [s["ingredient"] for s in new["ingredients"][0]["substitutions"]] == ["Pork"]
    assert [(s["ingredient"], s["notes"]) for s in new["ingredients"][2]["substitutions"]] == [("Paprika", "less smoky")]
    assert repo.resolve_ingredient(session, "smoked paprika") is not None

    # Without "ingredients" the lines stay; a reordered list is stored in order.
    r = client.put(f"/api/recipes/{rid}/configurations/{config['id']}", json={"name": "Big pot", "servings": 8})
    assert len(_config(r.json())["ingredients"]) == 3
    reordered = _lines(_config(r.json()))[::-1]
    r = client.put(f"/api/recipes/{rid}/configurations/{config['id']}", json={"name": "Big pot", "ingredients": reordered})
    assert [i["ingredient"] for i in _config(r.json())["ingredients"]] == ["Smoked paprika", "Beef", "Beef"]
    assert _config(r.json())["servings"] is None


def test_put_configuration_rejects_bad_input(client, data):
    rid = data["recipe"].id
    config = _config(client.get(f"/api/recipes/{rid}").json())
    url = f"/api/recipes/{rid}/configurations/{config['id']}"
    both = {"ingredient_id": config["ingredients"][0]["ingredient_id"], "ingredient_name": "x"}
    assert client.put(url, json={"name": "x", "ingredients": [{"option": both}]}).status_code == 422
    assert client.put(url, json={"name": "x", "ingredients": [{"option": {}}]}).status_code == 422
    assert client.put(url, json={"name": "x", "servings": 0}).status_code == 422
    assert client.put(url, json={"name": ""}).status_code == 422
    bad_unit = {"option": {"ingredient_name": "Beef", "unit_id": str(uuid.uuid4())}}
    r = client.put(url, json={"name": "x", "ingredients": [bad_unit]})
    assert r.status_code == 422 and "rejected" in r.json()["detail"]
    other = client.get("/api/recipes", params={"q": "tomato"}).json()["items"][0]["id"]
    assert client.put(f"/api/recipes/{other}/configurations/{config['id']}", json={"name": "x"}).status_code == 404
    assert client.put(f"/api/recipes/{rid}/configurations/{uuid.uuid4()}", json={"name": "x"}).status_code == 404
    assert _config(client.get(f"/api/recipes/{rid}").json())["name"] == "6 servings"


def test_add_and_delete_configurations(client, data):
    rid = data["recipe"].id
    first = _config(client.get(f"/api/recipes/{rid}").json())
    r = client.post(f"/api/recipes/{rid}/configurations",
                    json={"name": "12 servings", "servings": 12, "copy_from": first["id"]})
    assert r.status_code == 201, r.text
    added = next(c for c in r.json()["configurations"] if c["id"] != first["id"])
    assert not added["is_default"]
    assert [(i["ingredient"], [s["ingredient"] for s in i["substitutions"]]) for i in added["ingredients"]] == [
        ("Beef", ["Pork"])]

    r = client.post(f"/api/recipes/{rid}/configurations", json={"name": "Empty", "make_default": True})
    empty = _config(r.json())
    assert (empty["name"], empty["ingredients"]) == ("Empty", [])

    # Deleting the default moves it to the first remaining configuration by name.
    r = client.delete(f"/api/recipes/{rid}/configurations/{empty['id']}")
    assert r.status_code == 200, r.text
    assert _config(r.json())["name"] == "12 servings"
    client.delete(f"/api/recipes/{rid}/configurations/{added['id']}")
    r = client.delete(f"/api/recipes/{rid}/configurations/{first['id']}")
    assert r.status_code == 409
    assert [c["id"] for c in client.get(f"/api/recipes/{rid}").json()["configurations"]] == [first["id"]]


def test_add_configuration_to_recipe_without_one(client, data):
    other = client.get("/api/recipes", params={"q": "tomato"}).json()["items"][0]["id"]
    r = client.post(f"/api/recipes/{other}/configurations", json={
        "name": "4 bowls", "servings": 4, "ingredients": [{"option": {"ingredient_name": "Tomato", "quantity": 6}}],
    })
    assert r.status_code == 201, r.text
    config = _config(r.json())
    assert config["is_default"] and config["ingredients"][0]["ingredient"] == "Tomato"


def test_create_recipe(client, data):
    r = client.post("/api/recipes", json={"name": "  Lentil Soup "})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["name"] == "Lentil Soup"
    [config] = body["configurations"]
    assert config["is_default"] and config["name"] == "Original" and config["ingredients"] == []
    assert body["instructions"] == [] and body["tags"] == []
    assert client.get(f"/api/recipes/{body['id']}").json() == body
    found = client.get("/api/recipes", params={"q": "lentil"}).json()["items"]
    assert [x["id"] for x in found] == [body["id"]]


def test_create_recipe_allows_a_taken_name(client, data):
    r = client.post("/api/recipes", json={"name": "Beef Stew"})
    assert r.status_code == 201, r.text
    assert r.json()["id"] != str(data["recipe"].id)
    assert client.get("/api/recipes", params={"q": "beef stew"}).json()["total"] == 2


def test_create_recipe_needs_a_name(client, data):
    for body in ({}, {"name": ""}, {"name": "   "}, {"name": "Soup", "rating": 3}):
        assert client.post("/api/recipes", json=body).status_code == 422, body


def test_units(client):
    units = client.get("/api/units").json()
    lb = next(u for u in units if u["abbreviation"] == "lb")
    assert lb["unit_type"] == "mass"


def test_edits_require_login(client, data):
    client.post("/api/logout")
    rid = data["recipe"].id
    assert client.patch(f"/api/recipes/{rid}", json={"rating": 1}).status_code == 401
    assert client.put(f"/api/recipes/{rid}/instructions", json={"instructions": []}).status_code == 401
    assert client.post("/api/recipes", json={"name": "Sneaky"}).status_code == 401
    assert client.get("/api/units").status_code == 401
    assert client.get("/api/manage/ingredients").status_code == 401
    assert client.post("/api/manage/ingredients/merge", json={"keep_id": str(rid), "merge_ids": [str(rid)]}).status_code == 401
    assert client.patch(f"/api/manage/tags/{data['soup'].id}", json={"name": "x"}).status_code == 401
    for path in ("ingredients", "units", "tags"):
        assert client.post(f"/api/manage/{path}/delete", json={"ids": [str(rid)]}).status_code == 401
        if path != "units":
            assert client.post(f"/api/manage/{path}/restore", json={"ids": [str(rid)]}).status_code == 401


def test_search_time_ranges(client, session, data):
    repo.update_recipe(session, data["recipe"].id, cooking_time_seconds=3 * 3600)
    session.commit()
    names = lambda *t: [r["name"] for r in client.get("/api/recipes", params=[("time", x) for x in t]).json()["items"]]
    assert names("-30", "120-240") == ["Beef Stew"]
    assert names("240-") == []
    for bad in ("abc", "-", "30", "5-x", "-5-10"):
        assert client.get("/api/recipes", params={"time": bad}).status_code == 422, bad


def test_search_unit_filter(client, session, data):
    lb = repo.get_unit(session, "lb")
    g = repo.get_unit(session, "g")
    found = lambda u: [r["name"] for r in client.get("/api/recipes", params={"unit": str(u.id)}).json()["items"]]
    assert found(lb) == ["Beef Stew"]
    assert found(g) == []


def test_manage_ingredients(client, session, data):
    listed = {i["name"]: i for i in client.get("/api/manage/ingredients").json()}
    assert listed["Beef"]["recipe_count"] == 1 and listed["Pork"]["recipe_count"] == 1

    r = client.post("/api/manage/ingredients", json={"name": " Meat ", "aliases": ["flesh"]})
    assert r.status_code == 201, r.text
    meat = r.json()
    assert meat["name"] == "Meat" and meat["aliases"] == ["flesh"] and meat["recipe_count"] == 0
    r = client.post("/api/manage/ingredients", json={"name": "beef"})  # duplicate name
    assert r.status_code == 422 and r.json()["detail"] == "Another ingredient already has that name"
    assert client.post("/api/manage/ingredients", json={"name": "  "}).status_code == 422

    beef_id = listed["Beef"]["id"]
    r = client.patch(f"/api/manage/ingredients/{beef_id}",
                     json={"name": "Beef", "description": "Cow", "parent_id": meat["id"], "aliases": ["steak"]})
    assert r.status_code == 200, r.text
    assert r.json()["parent"] == "Meat" and r.json()["aliases"] == ["steak"]
    assert next(i for i in client.get("/api/manage/ingredients").json() if i["name"] == "Meat")["recipe_count"] == 1
    # Cycles are refused.
    r = client.patch(f"/api/manage/ingredients/{meat['id']}", json={"name": "Meat", "parent_id": beef_id})
    assert r.status_code == 422
    assert client.patch(f"/api/manage/ingredients/{uuid.uuid4()}", json={"name": "X"}).status_code == 404


def test_manage_merge(client, data):
    listed = {i["name"]: i for i in client.get("/api/manage/ingredients").json()}
    beef, pork = listed["Beef"]["id"], listed["Pork"]["id"]
    r = client.post("/api/manage/ingredients/merge", json={"keep_id": beef, "merge_ids": [pork]})
    assert r.status_code == 200, r.text
    assert r.json()["aliases"] == ["Pork"]
    detail = client.get(f"/api/recipes/{data['recipe'].id}").json()
    line = detail["configurations"][0]["ingredients"][0]
    assert line["ingredient"] == "Beef" and line["substitutions"] == []  # pork was beef's substitution
    assert client.post("/api/manage/ingredients/merge", json={"keep_id": beef, "merge_ids": [beef]}).status_code == 422
    assert client.post("/api/manage/ingredients/merge", json={"keep_id": beef, "merge_ids": []}).status_code == 422


def test_manage_units(client):
    units = client.get("/api/manage/units").json()
    assert all("recipe_count" in u for u in units)
    r = client.post("/api/manage/units", json={"name": "smidgen", "abbreviation": "smg", "unit_type": "other"})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    r = client.patch(f"/api/manage/units/{uid}", json={"name": "smidgen", "abbreviation": "smdg", "unit_type": "count"})
    assert r.json()["abbreviation"] == "smdg" and r.json()["unit_type"] == "count"
    assert client.post("/api/manage/units", json={"name": "x", "abbreviation": "g", "unit_type": "mass"}).status_code == 422
    assert client.post("/api/manage/units", json={"name": "x", "abbreviation": "x", "unit_type": "bogus"}).status_code == 422


def test_manage_tags(client, data):
    cats = {t["name"]: t for t in client.get("/api/manage/tags", params={"category": "Recipe category"}).json()}
    assert cats["Soup"]["recipe_count"] == 2 and cats["Stew"]["recipe_count"] == 1
    assert client.get("/api/manage/tags", params={"category": "Nope"}).status_code == 404

    r = client.post("/api/manage/tags", json={"category": "Season", "name": "Spring", "description": "March–May"})
    assert r.status_code == 201, r.text
    assert r.json()["category"] == "Season" and r.json()["recipe_count"] == 0
    assert client.post("/api/manage/tags", json={"category": "Season", "name": "winter"}).status_code == 422
    # A parent from another category is refused.
    r = client.post("/api/manage/tags", json={"category": "Season", "name": "Late", "parent_id": cats["Soup"]["id"]})
    assert r.status_code == 422

    r = client.patch(f"/api/manage/tags/{cats['Stew']['id']}", json={"name": "Stews", "description": "Slow"})
    assert r.status_code == 200 and r.json()["name"] == "Stews" and r.json()["parent_id"] is None


def test_manage_delete(client, session, data):
    listed = {i["name"]: i for i in client.get("/api/manage/ingredients").json()}
    assert listed["Beef"]["removal"] is None
    spare = client.post("/api/manage/ingredients", json={"name": "Saffron"}).json()
    assert spare["removal"] == "delete"
    r = client.post("/api/manage/ingredients/delete", json={"ids": [spare["id"], listed["Beef"]["id"]]})
    assert r.status_code == 422 and "Beef" in r.json()["detail"]
    assert any(i["name"] == "Saffron" for i in client.get("/api/manage/ingredients").json())
    r = client.post("/api/manage/ingredients/delete", json={"ids": [spare["id"]]})
    assert r.status_code == 200 and r.json() == {"deleted": 1, "archived": 0}
    assert client.post("/api/manage/ingredients/delete", json={"ids": []}).status_code == 422
    assert client.post("/api/manage/ingredients/delete", json={"ids": [str(uuid.uuid4())]}).status_code == 404

    # Only an archived recipe uses Pork and the Winter tag: they are archived.
    repo.archive_recipe(session, data["recipe"].id)
    session.commit()
    pork = next(i for i in client.get("/api/manage/ingredients").json() if i["name"] == "Pork")
    assert pork["removal"] == "archive"
    r = client.post("/api/manage/ingredients/delete", json={"ids": [pork["id"]]})
    assert r.json() == {"deleted": 0, "archived": 1}
    assert all(i["name"] != "Pork" for i in client.get("/api/manage/ingredients").json())

    seasons = {t["name"]: t for t in client.get("/api/manage/tags", params={"category": "Season"}).json()}
    assert seasons["Winter"]["removal"] == "archive"
    r = client.post("/api/manage/tags/delete", json={"ids": [seasons["Winter"]["id"]]})
    assert r.json() == {"deleted": 0, "archived": 1}
    cats = {t["name"]: t for t in client.get("/api/manage/tags", params={"category": "Recipe category"}).json()}
    assert cats["Soup"]["removal"] is None  # Tomato Soup is active
    assert client.post("/api/manage/tags/delete", json={"ids": [cats["Soup"]["id"]]}).status_code == 422

    units = {u["abbreviation"]: u for u in client.get("/api/manage/units").json()}
    assert units["lb"]["removal"] is None  # the archived recipe still uses it
    assert units["g"]["removal"] == "delete"
    assert client.post("/api/manage/units/delete", json={"ids": [units["lb"]["id"]]}).status_code == 422
    r = client.post("/api/manage/units/delete", json={"ids": [units["g"]["id"]]})
    assert r.json() == {"deleted": 1, "archived": 0}


def test_archive_and_restore_recipe(client, data):
    rid = data["recipe"].id
    assert client.get(f"/api/recipes/{rid}").json()["is_archived"] is False
    r = client.patch(f"/api/recipes/{rid}", json={"is_archived": True})
    assert r.status_code == 200 and r.json()["is_archived"] is True
    names = lambda **p: [x["name"] for x in client.get("/api/recipes", params=p).json()["items"]]
    assert "Beef Stew" not in names()
    found = client.get("/api/recipes", params={"archived": "1"}).json()
    assert [x["name"] for x in found["items"]] == ["Beef Stew"] and found["items"][0]["is_archived"] is True
    assert names(archived="1", q="soup") == []
    # Archived recipes still open, and their counts move to the archived view.
    assert client.get(f"/api/recipes/{rid}").status_code == 200
    seasons = client.get("/api/manage/tags", params={"category": "Season"}).json()
    assert next(t for t in seasons if t["name"] == "Winter")["recipe_count"] == 0
    r = client.patch(f"/api/recipes/{rid}", json={"is_archived": False})
    assert r.json()["is_archived"] is False and "Beef Stew" in names()
    client.post("/api/logout")
    assert client.patch(f"/api/recipes/{rid}", json={"is_archived": True}).status_code == 401


def test_manage_archived_revive_and_restore(client, session, data):
    repo.archive_recipe(session, data["recipe"].id)
    session.commit()
    pork = next(i for i in client.get("/api/manage/ingredients").json() if i["name"] == "Pork")
    client.post("/api/manage/ingredients/delete", json={"ids": [pork["id"]]})

    archived = client.get("/api/manage/ingredients", params={"archived": "1"}).json()
    assert [(i["name"], i["recipe_count"], i["is_archived"], i["removal"]) for i in archived] == [
        ("Pork", 1, True, "archive")]
    # Create New with its name brings it back, same id.
    r = client.post("/api/manage/ingredients", json={"name": "pork", "description": "Pig"})
    assert r.status_code == 200, r.text
    assert r.json()["revived"] is True and r.json()["id"] == pork["id"] and r.json()["description"] == "Pig"
    assert client.get("/api/manage/ingredients", params={"archived": "1"}).json() == []
    # An active duplicate is still refused, and a new name is still a 201.
    assert client.post("/api/manage/ingredients", json={"name": "Pork"}).status_code == 422
    r = client.post("/api/manage/ingredients", json={"name": "Lamb"})
    assert r.status_code == 201 and r.json()["revived"] is False

    client.post("/api/manage/ingredients/delete", json={"ids": [pork["id"]]})
    r = client.post("/api/manage/ingredients/restore", json={"ids": [pork["id"]]})
    assert r.status_code == 200 and r.json() == {"restored": 1}
    assert client.post("/api/manage/ingredients/restore", json={"ids": [str(uuid.uuid4())]}).status_code == 404

    winter = next(t for t in client.get("/api/manage/tags", params={"category": "Season"}).json() if t["name"] == "Winter")
    client.post("/api/manage/tags/delete", json={"ids": [winter["id"]]})
    listed = client.get("/api/manage/tags", params={"category": "Season", "archived": "1"}).json()
    assert [(t["name"], t["recipe_count"], t["is_archived"]) for t in listed] == [("Winter", 1, True)]
    every = client.get("/api/tags", params={"include_archived": "1"}).json()
    assert any(t["name"] == "Winter" and t["is_archived"] for c in every for t in c["tags"])
    assert not any(t["name"] == "Winter" for c in client.get("/api/tags").json() for t in c["tags"])
    r = client.post("/api/manage/tags", json={"category": "Season", "name": "WINTER"})
    assert r.status_code == 200 and r.json()["revived"] and r.json()["id"] == winter["id"]
    client.post("/api/manage/tags/delete", json={"ids": [winter["id"]]})
    assert client.post("/api/manage/tags/restore", json={"ids": [winter["id"]]}).json() == {"restored": 1}
    for path in ("ingredients", "tags"):
        assert client.post(f"/api/manage/{path}/restore", json={"ids": []}).status_code == 422
