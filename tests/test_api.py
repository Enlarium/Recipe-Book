import uuid

import pytest
from fastapi.testclient import TestClient

from recipes.api.app import app, get_session
from recipes.storage import repository as repo
from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, RecipeSpec


@pytest.fixture
def client(session):
    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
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
    return dict(soup=soup, stew=stew, winter=winter, recipe=stew_recipe)


def test_search(client, data):
    r = client.get("/api/recipes", params={"q": "stew"})
    assert r.status_code == 200
    [hit] = r.json()
    assert hit["name"] == "Beef Stew"
    assert {(t["category"], t["name"]) for t in hit["tags"]} == {("Recipe category", "Stew"), ("Season", "Winter")}


def test_search_repeated_tags(client, data):
    def search(*tags):
        r = client.get("/api/recipes", params=[("tag", str(t.id)) for t in tags])
        return [x["name"] for x in r.json()]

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
    r = client.get("/")
    assert r.status_code == 200
    assert "app.js" in r.text
