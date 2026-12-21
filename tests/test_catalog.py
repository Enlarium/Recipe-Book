"""Counts, edits and merges behind the list tabs (ingredients, units, tags)."""

import pytest
from sqlalchemy.exc import IntegrityError

from recipes.storage import repository as repo
from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, RecipeSpec

from test_search import pantry, search, tagged  # noqa: F401  (fixtures)


def test_ingredient_counts_roll_up_to_parents(session, pantry):
    counts = repo.ingredient_recipe_counts(session)
    assert counts[pantry["rice"].id] == 4
    assert counts[pantry["beef"].id] == 2  # Chili, and Plain Rice's other configuration
    assert counts[pantry["meat"].id] == 4  # each recipe counted once
    assert counts[pantry["tofu"].id] == 1  # a substitution counts
    for ingredient in ("meat", "beef", "rice", "tofu"):
        assert counts[pantry[ingredient].id] == len(search(session, required_ingredients=[pantry[ingredient].id]))


def test_counts_skip_archived_recipes(session, pantry):
    chili = repo.find_recipes_by_name(session, "Chili")[0]
    repo.archive_recipe(session, chili.id)
    assert repo.ingredient_recipe_counts(session)[pantry["beef"].id] == 1


def test_tag_counts_roll_up(session, tagged):
    tags, _ = tagged
    counts = repo.tag_recipe_counts(session)
    assert counts[tags["soup"].id] == 2  # Tomato Soup, and Beef Stew via Stew
    assert counts[tags["stew"].id] == 1
    assert counts[tags["winter"].id] == 2


def test_unit_counts(session, pantry):
    g = repo.get_unit(session, "g")
    for name in ("A", "B"):
        repo.create_recipe(
            session,
            RecipeSpec(name=name, configurations=[
                ConfigurationSpec("Main", positions=[
                    PositionSpec([OptionSpec(pantry["rice"].id, 1, g.id)]),
                    PositionSpec([OptionSpec(pantry["beans"].id, 2, g.id)]),
                ])
            ]),
        )
    assert repo.unit_recipe_counts(session)[g.id] == 2


def test_update_ingredient_and_aliases(session, pantry):
    beans = pantry["beans"]
    repo.add_alias(session, beans.id, "frijoles")
    repo.update_ingredient(
        session, beans.id, name="Black beans", description="Dried", parent_id=None,
        aliases=["Frijoles", "black beans", " turtle beans ", "", "Turtle Beans"],
    )
    assert beans.name == "Black beans"
    assert [a.alias for a in beans.aliases] == ["Frijoles", "turtle beans"]
    assert repo.resolve_ingredient(session, "turtle beans") is beans


def test_update_ingredient_rejects_cycles(session, pantry):
    with pytest.raises(ValueError):
        repo.update_ingredient(session, pantry["meat"].id, name="Meat", description=None,
                               parent_id=pantry["beef"].id, aliases=[])
    with pytest.raises(ValueError):
        repo.update_ingredient(session, pantry["meat"].id, name="Meat", description=None,
                               parent_id=pantry["meat"].id, aliases=[])


def test_merge_ingredients(session, pantry):
    chicken, tofu, beef = pantry["chicken"], pantry["tofu"], pantry["beef"]
    ground = repo.create_ingredient(session, "Ground beef", parent_id=beef.id)
    repo.add_alias(session, tofu.id, "bean curd")
    tofu_id, beef_id = tofu.id, beef.id

    repo.merge_ingredients(session, chicken.id, [tofu.id, beef.id])
    repo.check_constraints(session)
    session.expire_all()

    assert repo.get_ingredients(session, [tofu_id, beef_id]) == []
    assert sorted((a.alias for a in chicken.aliases), key=str.lower) == ["bean curd", "Beef", "Tofu"]
    assert repo.resolve_ingredient(session, "tofu") == chicken
    assert ground.parent_id == chicken.id
    # Stir Fry offered chicken or tofu: now just chicken, once.
    stir_fry = repo.find_recipes_by_name(session, "Stir Fry")[0]
    options = stir_fry.configurations[0].positions[0].options
    assert [o.ingredient_id for o in options] == [chicken.id]
    assert search(session, required_ingredients=[chicken.id]) == ["Chicken and Rice", "Chili", "Plain Rice", "Stir Fry"]


def test_merge_parent_into_child(session, pantry):
    meat, beef, chicken = pantry["meat"], pantry["beef"], pantry["chicken"]
    repo.merge_ingredients(session, beef.id, [meat.id])
    session.flush()
    session.expire_all()
    assert beef.parent_id is None
    assert chicken.parent_id == beef.id
    assert [a.alias for a in beef.aliases] == ["Meat"]


def test_merge_rejects_bad_input(session, pantry):
    import uuid

    with pytest.raises(ValueError):
        repo.merge_ingredients(session, pantry["rice"].id, [pantry["rice"].id])
    with pytest.raises(ValueError):
        repo.merge_ingredients(session, pantry["rice"].id, [])
    with pytest.raises(repo.NotFound):
        repo.merge_ingredients(session, pantry["rice"].id, [uuid.uuid4()])


def test_update_tag(session, tagged):
    tags, _ = tagged
    season = repo.get_tag_category(session, "Season")
    repo.update_tag(session, tags["stew"].id, name="Stews", description="Slow", parent_id=None)
    assert tags["stew"].name == "Stews" and tags["stew"].parent_id is None
    with pytest.raises(ValueError):
        repo.update_tag(session, tags["soup"].id, name="Soup", description=None, parent_id=tags["winter"].id)
    repo.update_tag(session, tags["stew"].id, name="Stews", description=None, parent_id=tags["soup"].id)
    with pytest.raises(ValueError):
        repo.update_tag(session, tags["soup"].id, name="Soup", description=None, parent_id=tags["stew"].id)
    assert season.id != tags["soup"].category_id


def test_units_create_and_update(session):
    unit = repo.create_unit(session, "smidgen", "smg", "count")
    repo.update_unit(session, unit.id, name="smidgen", abbreviation="smdg", unit_type="other")
    assert repo.get_unit(session, "smdg").unit_type.value == "other"
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            repo.create_unit(session, "gram again", "g", "mass")
