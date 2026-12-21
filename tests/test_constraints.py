"""Each database constraint listed in docs/database.md rejects invalid data."""

from contextlib import contextmanager

import pytest
from sqlalchemy.exc import IntegrityError

from recipes.storage import repository as repo
from recipes.storage.models import (
    ConfigurationIngredientOption,
    ConfigurationIngredientPosition,
    Ingredient,
    Recipe,
    RecipeAsset,
    RecipeConfiguration,
    RecipeInstruction,
    Tag,
    Unit,
    UnitType,
)


@contextmanager
def rejected(session):
    """Assert the block's writes violate a constraint (deferred ones included)."""
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            yield
            repo.check_constraints(session)


def accepted(session):
    repo.check_constraints(session)


@pytest.fixture
def flour(session):
    return repo.create_ingredient(session, "Flour")


@pytest.fixture
def recipe(session):
    return repo.create_recipe(session, repo.RecipeSpec(name="Bread"))


# --- recipe -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "   "])
def test_recipe_name_not_empty(session, name):
    with rejected(session):
        session.add(Recipe(name=name))


@pytest.mark.parametrize(
    "column", ["preparation_time_seconds", "cooking_time_seconds", "resting_time_seconds"]
)
def test_recipe_times_not_negative(session, column):
    with rejected(session):
        session.add(Recipe(name="x", **{column: -1}))
    session.add(Recipe(name="x", **{column: 0}))
    accepted(session)


@pytest.mark.parametrize("rating", [0, 6])
def test_recipe_rating_range(session, rating):
    with rejected(session):
        session.add(Recipe(name="x", rating=rating))


def test_default_configuration_must_belong_to_recipe(session):
    a = repo.create_recipe(
        session, repo.RecipeSpec(name="A", configurations=[repo.ConfigurationSpec("4 servings")])
    )
    b = repo.create_recipe(session, repo.RecipeSpec(name="B"))
    accepted(session)
    with rejected(session):
        b.default_configuration_id = a.default_configuration_id


# --- ingredient / alias / unit ------------------------------------------------


def test_ingredient_cannot_be_own_parent(session, flour):
    with rejected(session):
        flour.parent_id = flour.id


def test_ingredient_name_unique_case_insensitive(session, flour):
    with rejected(session):
        session.add(Ingredient(name="FLOUR"))


def test_alias_unique_case_insensitive(session, flour):
    repo.add_alias(session, flour.id, "all-purpose flour")
    other = repo.create_ingredient(session, "Cake flour")
    with rejected(session):
        repo.add_alias(session, other.id, "All-Purpose Flour")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": "gram", "abbreviation": "gr"},
        {"name": "grams", "abbreviation": "g"},
    ],
)
def test_unit_name_and_abbreviation_unique(session, kwargs):
    with rejected(session):
        session.add(Unit(unit_type=UnitType.MASS, **kwargs))


# --- configuration / positions / options --------------------------------------


def test_configuration_requires_recipe(session):
    import uuid

    with rejected(session):
        session.add(RecipeConfiguration(recipe_id=uuid.uuid4(), name="x"))


@pytest.mark.parametrize("servings", [0, -2])
def test_configuration_servings_positive(session, recipe, servings):
    with rejected(session):
        session.add(RecipeConfiguration(recipe_id=recipe.id, name="x", servings=servings))


def _position(session, recipe, flour, *, sort_order=0, defaults=(True,)):
    config = RecipeConfiguration(recipe_id=recipe.id, name=f"c{sort_order}")
    session.add(config)
    session.flush()
    pos = ConfigurationIngredientPosition(
        configuration_id=config.id,
        sort_order=sort_order,
        options=[
            ConfigurationIngredientOption(ingredient_id=flour.id, is_default=d)
            for d in defaults
        ],
    )
    session.add(pos)
    return pos


def test_position_sort_order_non_negative(session, recipe, flour):
    with rejected(session):
        _position(session, recipe, flour, sort_order=-1)


def test_position_sort_order_unique_within_configuration(session, recipe, flour):
    pos = _position(session, recipe, flour)
    session.flush()
    with rejected(session):
        session.add(
            ConfigurationIngredientPosition(
                configuration_id=pos.configuration_id,
                sort_order=0,
                options=[ConfigurationIngredientOption(ingredient_id=flour.id, is_default=True)],
            )
        )


def test_position_sort_order_can_be_swapped(session, recipe, flour):
    config = repo.add_configuration(
        session,
        recipe.id,
        repo.ConfigurationSpec(
            "c",
            positions=[
                repo.PositionSpec([repo.OptionSpec(flour.id)]),
                repo.PositionSpec([repo.OptionSpec(flour.id)]),
            ],
        ),
    )
    first, second = config.positions
    first.sort_order, second.sort_order = 1, 0
    accepted(session)


def test_option_quantity_non_negative(session, recipe, flour):
    with rejected(session):
        pos = _position(session, recipe, flour)
        pos.options[0].quantity = -1


def test_position_needs_a_default_option(session, recipe, flour):
    with rejected(session):
        _position(session, recipe, flour, defaults=(False, False))


def test_position_rejects_two_default_options(session, recipe, flour):
    with rejected(session):
        _position(session, recipe, flour, defaults=(True, True))


def test_deleting_the_default_option_is_rejected(session, recipe, flour):
    pos = _position(session, recipe, flour, defaults=(True, False))
    accepted(session)
    with rejected(session):
        session.delete(pos.default_option)


def test_deleting_a_position_with_its_options_is_allowed(session, recipe, flour):
    pos = _position(session, recipe, flour, defaults=(True, False))
    accepted(session)
    session.delete(pos)
    accepted(session)


def test_instruction_sort_order_unique(session, recipe):
    session.add(RecipeInstruction(recipe_id=recipe.id, sort_order=0, instruction="Mix"))
    session.flush()
    with rejected(session):
        session.add(RecipeInstruction(recipe_id=recipe.id, sort_order=0, instruction="Bake"))


# --- tags / assets --------------------------------------------------------------


@pytest.fixture
def season(session):
    return repo.get_tag_category(session, "Season")


def test_tag_cannot_be_own_parent(session, season):
    tag = repo.create_tag(session, "Summer", season.id)
    with rejected(session):
        tag.parent_id = tag.id


def test_tag_name_unique_within_category(session, season):
    repo.create_tag(session, "Summer", season.id)
    with rejected(session):
        session.add(Tag(name="summer", category_id=season.id))
    other = repo.get_tag_category(session, "Recipe category")
    repo.create_tag(session, "Summer", other.id)
    accepted(session)


def test_recipe_tag_unique(session, recipe, season):
    from recipes.storage.models import recipe_tag

    tag = repo.create_tag(session, "Summer", season.id)
    repo.tag_recipe(session, recipe.id, tag.id)
    with rejected(session):
        session.execute(recipe_tag.insert().values(recipe_id=recipe.id, tag_id=tag.id))


def test_asset_object_key_unique(session):
    repo.register_asset(session, "originals/a.pdf")
    with rejected(session):
        session.add(RecipeAsset(object_key="originals/a.pdf"))


def test_deleting_recipe_keeps_assets(session, recipe):
    asset = repo.register_asset(session, "originals/b.pdf", recipe_id=recipe.id)
    session.delete(recipe)
    accepted(session)
    session.refresh(asset)
    assert asset.recipe_id is None
