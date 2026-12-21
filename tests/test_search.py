import pytest

from recipes.storage import repository as repo
from recipes.storage.repository import RecipeSpec


@pytest.fixture
def tagged(session):
    category = repo.get_tag_category(session, "Recipe category")
    season = repo.get_tag_category(session, "Season")
    soup = repo.create_tag(session, "Soup", category.id)
    stew = repo.create_tag(session, "Stew", category.id, parent_id=soup.id)
    winter = repo.create_tag(session, "Winter", season.id)
    tags = dict(soup=soup, stew=stew, winter=winter)

    def make(name, *tag_names, **kw):
        return repo.create_recipe(
            session, RecipeSpec(name=name, tag_ids=[tags[t].id for t in tag_names], **kw)
        )

    recipes = dict(
        tomato=make("Tomato Soup", "soup"),
        beef=make("Beef Stew", "stew", "winter"),
        chili=make("Winter Chili", "winter"),
        pct=make("100% Rye Bread"),
        under=make("Rye_Bread"),
    )
    return tags, recipes


def names(rs):
    return [r.name for r in rs]


def test_no_filters_lists_all_sorted(session, tagged):
    assert names(repo.search_recipes(session)) == [
        "100% Rye Bread", "Beef Stew", "Rye_Bread", "Tomato Soup", "Winter Chili"
    ]


def test_name_substring_is_case_insensitive(session, tagged):
    assert names(repo.search_recipes(session, query="  sTeW ")) == ["Beef Stew"]
    assert names(repo.search_recipes(session, query="")) == names(repo.search_recipes(session))


def test_like_wildcards_are_literal(session, tagged):
    assert names(repo.search_recipes(session, query="%")) == ["100% Rye Bread"]
    assert names(repo.search_recipes(session, query="_")) == ["Rye_Bread"]
    assert names(repo.search_recipes(session, query="\\")) == []


def test_parent_tag_matches_children(session, tagged):
    tags, _ = tagged
    assert names(repo.search_recipes(session, tag_ids=[tags["soup"].id])) == [
        "Beef Stew", "Tomato Soup"
    ]
    assert names(repo.search_recipes(session, tag_ids=[tags["stew"].id])) == ["Beef Stew"]


def test_all_tags_required(session, tagged):
    tags, _ = tagged
    ids = [tags["soup"].id, tags["winter"].id]
    assert names(repo.search_recipes(session, tag_ids=ids)) == ["Beef Stew"]


def test_query_and_tags_combined(session, tagged):
    tags, _ = tagged
    assert names(repo.search_recipes(session, query="winter", tag_ids=[tags["winter"].id])) == [
        "Winter Chili"
    ]
    assert repo.search_recipes(session, query="tomato", tag_ids=[tags["winter"].id]) == []


def test_archived_excluded(session, tagged):
    _, recipes = tagged
    repo.archive_recipe(session, recipes["beef"].id)
    assert "Beef Stew" not in names(repo.search_recipes(session))
    assert "Beef Stew" in names(repo.search_recipes(session, include_archived=True))


def test_limit_and_offset(session, tagged):
    assert names(repo.search_recipes(session, limit=2, offset=1)) == ["Beef Stew", "Rye_Bread"]


def test_list_tags(session, tagged):
    tags, _ = tagged
    repo.archive_tag(session, tags["winter"].id)
    assert [(t.category.name, t.name) for t in repo.list_tags(session)] == [
        ("Recipe category", "Soup"), ("Recipe category", "Stew")
    ]
