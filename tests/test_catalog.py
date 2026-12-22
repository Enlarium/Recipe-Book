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


# --- Deleting from the list tabs ----------------------------------------------


def test_delete_unused_ingredient_with_aliases(session, pantry):
    spare = repo.create_ingredient(session, "Saffron", aliases=["azafran"])
    assert repo.ingredient_removals(session)[spare.id] == repo.DELETE
    assert repo.delete_ingredients(session, [spare.id]) == {"deleted": 1, "archived": 0}
    repo.check_constraints(session)
    assert repo.resolve_ingredient(session, "azafran") is None


def test_ingredient_used_only_by_archived_recipes_is_archived(session, pantry):
    tofu = pantry["tofu"]
    stir_fry = repo.find_recipes_by_name(session, "Stir Fry")[0]
    assert repo.ingredient_removals(session)[tofu.id] is None
    repo.archive_recipe(session, stir_fry.id)
    # Archiving the recipe alone leaves the ingredient as it was.
    assert tofu.is_archived is False
    assert repo.ingredient_removals(session)[tofu.id] == repo.ARCHIVE

    assert repo.delete_ingredients(session, [tofu.id]) == {"deleted": 0, "archived": 1}
    session.expire_all()
    assert tofu.is_archived is True
    assert tofu not in repo.list_ingredients(session)
    options = repo.get_recipe(session, stir_fry.id).configurations[0].positions[0].options
    assert [o.ingredient_id for o in options] == [pantry["chicken"].id, tofu.id]


def test_reusing_an_archived_ingredient_brings_it_back(session, pantry):
    tofu = pantry["tofu"]
    repo.archive_ingredient(session, tofu.id)
    assert repo.ingredient_for_name(session, "Tofu") is tofu
    assert tofu.is_archived is False


def test_delete_ingredient_refused_when_in_use(session, pantry):
    meat, beans = pantry["meat"], pantry["beans"]
    removals = repo.ingredient_removals(session)
    assert removals[beans.id] is None  # used by active recipes
    assert removals[meat.id] is None  # no recipe of its own, but active children
    # Only an archived child: the parent is archived rather than deleted.
    game = repo.create_ingredient(session, "Game")
    venison = repo.create_ingredient(session, "Venison", parent_id=game.id)
    assert repo.ingredient_removals(session)[game.id] is None
    repo.archive_ingredient(session, venison.id)
    assert repo.ingredient_removals(session)[game.id] == repo.ARCHIVE


def test_delete_batch_is_all_or_nothing(session, pantry):
    spare = repo.create_ingredient(session, "Saffron")
    with pytest.raises(ValueError, match="Beans"):
        repo.delete_ingredients(session, [spare.id, pantry["beans"].id])
    assert repo.get_ingredients(session, [spare.id]) == [spare]
    with pytest.raises(ValueError):
        repo.delete_ingredients(session, [])


def test_delete_units(session, pantry):
    g = repo.get_unit(session, "g")
    repo.create_recipe(session, RecipeSpec(name="A", configurations=[
        ConfigurationSpec("Main", positions=[PositionSpec([OptionSpec(pantry["rice"].id, 1, g.id)])])
    ]))
    spare = repo.create_unit(session, "smidgen", "smdg", "other")
    removals = repo.unit_removals(session)
    assert removals[g.id] is None and removals[spare.id] == repo.DELETE
    # An archived recipe still keeps a unit: units cannot be archived.
    repo.archive_recipe(session, repo.find_recipes_by_name(session, "A")[0].id)
    assert repo.unit_removals(session)[g.id] is None
    with pytest.raises(ValueError, match="gram"):
        repo.delete_units(session, [g.id])
    assert repo.delete_units(session, [spare.id]) == {"deleted": 1, "archived": 0}
    assert repo.get_unit(session, "smdg") is None


def test_delete_tags(session, tagged):
    tags, recipes = tagged
    soup, stew, winter = tags["soup"], tags["stew"], tags["winter"]
    category = repo.get_tag_category(session, "Recipe category")
    spare = repo.create_tag(session, "Bread", category.id)
    removals = repo.tag_removals(session)
    assert removals[spare.id] == repo.DELETE
    assert removals[soup.id] is None and removals[stew.id] is None

    # Beef Stew is Stew's only recipe: archived, Stew can be archived (not
    # deleted, so the recipe keeps it), and Soup still has Tomato Soup.
    repo.archive_recipe(session, recipes["beef"].id)
    assert stew.is_archived is False
    removals = repo.tag_removals(session)
    assert removals[stew.id] == repo.ARCHIVE and removals[soup.id] is None
    assert repo.delete_tags(session, [spare.id, stew.id]) == {"deleted": 1, "archived": 1}
    session.expire_all()
    assert stew.is_archived is True
    assert stew in repo.get_recipe(session, recipes["beef"].id).tags
    assert winter in repo.get_recipe(session, recipes["beef"].id).tags
    # Soup's child is archived now, but Tomato Soup still uses it.
    with pytest.raises(ValueError, match="Soup"):
        repo.delete_tags(session, [soup.id])


# --- Archived items and recipes ---------------------------------------------------


def test_archived_listing_and_counts(session, pantry):
    tofu = pantry["tofu"]
    stir_fry = repo.find_recipes_by_name(session, "Stir Fry")[0]
    repo.archive_recipe(session, stir_fry.id)
    repo.delete_ingredients(session, [tofu.id])  # archived: only Stir Fry used it
    assert repo.list_ingredients(session, archived=True) == [tofu]
    assert tofu not in repo.list_ingredients(session)
    assert repo.ingredient_recipe_counts(session, archived=True)[tofu.id] == 1
    assert tofu.id not in repo.ingredient_recipe_counts(session)
    assert search(session, required_ingredients=[tofu.id], archived_only=True) == ["Stir Fry"]
    assert search(session, required_ingredients=[tofu.id]) == []


def test_search_archived_only(session, tagged):
    tags, recipes = tagged
    repo.archive_recipe(session, recipes["beef"].id)
    found = lambda **kw: sorted(r.name for r in repo.search_recipes(session, **kw))
    assert found(archived_only=True) == ["Beef Stew"]
    assert found(archived_only=True, tag_ids=[tags["soup"].id]) == ["Beef Stew"]
    assert found(archived_only=True, query="chili") == []
    assert "Beef Stew" not in found()
    assert repo.count_recipes(session, archived_only=True) == 1


def test_revive_ingredient_merges_fields(session, pantry):
    tofu, meat = pantry["tofu"], pantry["meat"]
    repo.update_ingredient(session, tofu.id, name="Tofu", description="Firm", parent_id=None, aliases=["bean curd"])
    repo.archive_ingredient(session, tofu.id)
    assert repo.archived_ingredient_named(session, " TOFU ") is tofu
    assert repo.archived_ingredient_named(session, "Rice") is None  # active
    repo.revive_ingredient(session, tofu, name="tofu", description=None, parent_id=meat.id, aliases=["dofu"])
    assert tofu.is_archived is False
    assert (tofu.name, tofu.description, tofu.parent_id) == ("tofu", "Firm", meat.id)
    assert sorted(a.alias for a in tofu.aliases) == ["bean curd", "dofu"]
    # Its recipe still points at the same row.
    stir_fry = repo.find_recipes_by_name(session, "Stir Fry")[0]
    assert tofu.id in [o.ingredient_id for o in stir_fry.configurations[0].positions[0].options]


def test_revive_tag_and_restore(session, tagged):
    tags, _ = tagged
    category = repo.get_tag_category(session, "Recipe category")
    bread = repo.create_tag(session, "Bread", category.id, description="Loaves")
    repo.archive_tag(session, bread.id)
    assert repo.list_tags(session, archived_only=True) == [bread]
    assert repo.archived_tag_named(session, category.id, "bread") is bread
    season = repo.get_tag_category(session, "Season")
    assert repo.archived_tag_named(session, season.id, "bread") is None
    repo.revive_tag(session, bread, name="Bread", description=None, parent_id=None)
    assert bread.is_archived is False and bread.description == "Loaves"

    repo.archive_tag(session, bread.id)
    repo.archive_tag(session, tags["winter"].id)
    assert repo.restore_tags(session, [bread.id, tags["winter"].id]) == 2
    assert repo.list_tags(session, archived_only=True) == []
    with pytest.raises(ValueError):
        repo.restore_tags(session, [])


def test_restore_child_leaves_parent_archived(session, pantry):
    meat, beef = pantry["meat"], pantry["beef"]
    repo.archive_ingredient(session, meat.id)
    repo.archive_ingredient(session, beef.id)
    assert repo.restore_ingredients(session, [beef.id]) == 1
    assert beef.is_archived is False and meat.is_archived is True and beef.parent_id == meat.id


def test_restoring_a_recipe_restores_its_archived_items(session, tagged, pantry):
    tags, recipes = tagged
    chili = repo.find_recipes_by_name(session, "Chili")[0]
    beef_stew = recipes["beef"]
    repo.archive_recipe(session, chili.id)
    repo.archive_recipe(session, beef_stew.id)
    # Archiving recipes leaves their ingredients and tags alone.
    assert pantry["beans"].is_archived is False and tags["stew"].is_archived is False
    repo.archive_ingredient(session, pantry["beans"].id)
    repo.archive_tag(session, tags["stew"].id)
    repo.archive_tag(session, tags["soup"].id)  # not on Chili or Beef Stew directly

    repo.unarchive_recipe(session, chili.id)
    repo.unarchive_recipe(session, beef_stew.id)
    session.expire_all()
    assert pantry["beans"].is_archived is False
    assert tags["stew"].is_archived is False
    assert tags["soup"].is_archived is True
