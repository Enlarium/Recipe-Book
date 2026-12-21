from decimal import Decimal

import pytest
from sqlalchemy import text

from recipes.storage import repository as repo
from recipes.storage.repository import (
    ConfigurationSpec,
    InstructionSpec,
    OptionSpec,
    PositionSpec,
    RecipeSpec,
)


@pytest.fixture
def ingredients(session):
    flour = repo.create_ingredient(session, "Flour", aliases=["plain flour"])
    bread_flour = repo.create_ingredient(session, "Bread flour", parent_id=flour.id)
    whole_wheat = repo.create_ingredient(
        session, "Whole wheat bread flour", parent_id=bread_flour.id
    )
    butter = repo.create_ingredient(session, "Butter")
    margarine = repo.create_ingredient(session, "Margarine")
    return dict(
        flour=flour,
        bread_flour=bread_flour,
        whole_wheat=whole_wheat,
        butter=butter,
        margarine=margarine,
    )


def _cookies(session, ing, **overrides):
    cup = repo.get_unit(session, "cup")
    tbsp = repo.get_unit(session, "tbsp")
    season = repo.get_tag_category(session, "Season")
    winter = repo.create_tag(session, "Winter", season.id)
    spec = RecipeSpec(
        name="Shortbread",
        description="Three-ingredient cookies",
        preparation_time_seconds=900,
        cooking_time_seconds=1200,
        rating=5,
        configurations=[
            ConfigurationSpec(
                "12 cookies",
                servings=12,
                positions=[
                    PositionSpec([OptionSpec(ing["flour"].id, 2, cup.id)]),
                    PositionSpec(
                        [
                            OptionSpec(ing["butter"].id, 1, cup.id, "softened"),
                            OptionSpec(ing["margarine"].id, 1, cup.id, notes="less rich"),
                        ]
                    ),
                ],
            ),
            # Not proportionally scaled: 24 cookies needs only 1.5x the butter.
            ConfigurationSpec(
                "24 cookies",
                servings=24,
                positions=[
                    PositionSpec([OptionSpec(ing["flour"].id, 4, cup.id)]),
                    PositionSpec([OptionSpec(ing["butter"].id, 24, tbsp.id)]),
                ],
            ),
        ],
        default_configuration=1,
        instructions=["Cream butter.", InstructionSpec("Add flour.", notes="Do not overmix")],
        tag_ids=[winter.id],
    )
    for key, value in overrides.items():
        setattr(spec, key, value)
    recipe = repo.create_recipe(session, spec)
    repo.check_constraints(session)
    return recipe


def test_create_and_read_back_nested_recipe(session, ingredients):
    recipe_id = _cookies(session, ingredients).id
    session.expunge_all()

    recipe = repo.get_recipe(session, recipe_id)
    assert recipe.name == "Shortbread"
    assert recipe.rating == 5
    assert recipe.default_configuration.name == "24 cookies"
    assert [c.name for c in recipe.configurations] == ["12 cookies", "24 cookies"]

    twelve = recipe.configurations[0]
    assert twelve.servings == Decimal(12)
    flour_line, butter_line = twelve.positions
    assert flour_line.default_option.ingredient.name == "Flour"
    assert flour_line.default_option.unit.abbreviation == "c"
    assert butter_line.default_option.preparation == "softened"
    assert [o.ingredient.name for o in butter_line.substitutions] == ["Margarine"]

    assert [i.instruction for i in recipe.instructions] == ["Cream butter.", "Add flour."]
    assert recipe.instructions[1].notes == "Do not overmix"
    assert [(t.name, t.category.name) for t in recipe.tags] == [("Winter", "Season")]


def test_update_recipe_sets_updated_at(session, ingredients):
    recipe = _cookies(session, ingredients)
    # Backdate the row; the trigger overrides any explicit value with now().
    session.execute(
        text("UPDATE recipe SET updated_at = '2000-01-01' WHERE id = :id"), {"id": recipe.id}
    )
    repo.update_recipe(session, recipe.id, name="Scottish shortbread", rating=4)
    session.refresh(recipe)
    assert recipe.name == "Scottish shortbread"
    assert recipe.updated_at.year > 2000
    with pytest.raises(ValueError):
        repo.update_recipe(session, recipe.id, created_at=None)


def test_archive_hides_recipe_from_list(session, ingredients):
    recipe = _cookies(session, ingredients)
    other = repo.create_recipe(session, RecipeSpec(name="Apple pie"))
    assert [r.name for r in repo.list_recipes(session)] == ["Apple pie", "Shortbread"]

    repo.archive_recipe(session, recipe.id)
    assert repo.list_recipes(session) == [other]
    assert len(repo.list_recipes(session, include_archived=True)) == 2
    assert repo.find_recipes_by_name(session, "SHORTBREAD") == []

    repo.unarchive_recipe(session, recipe.id)
    assert repo.find_recipes_by_name(session, "shortbread") == [recipe]


def test_resolve_ingredient_by_name_or_alias(session, ingredients):
    assert repo.resolve_ingredient(session, "flour") == ingredients["flour"]
    assert repo.resolve_ingredient(session, "  Plain Flour ") == ingredients["flour"]
    assert repo.resolve_ingredient(session, "rye") is None


def test_ingredient_descendants(session, ingredients):
    names = [i.name for i in repo.ingredient_descendants(session, ingredients["flour"].id)]
    assert names == ["Bread flour", "Flour", "Whole wheat bread flour"]

    repo.archive_ingredient(session, ingredients["whole_wheat"].id)
    names = [
        i.name
        for i in repo.ingredient_descendants(
            session, ingredients["flour"].id, include_self=False
        )
    ]
    assert names == ["Bread flour"]


def test_tag_descendants_and_tagging(session):
    category = repo.get_tag_category(session, "Recipe category")
    dessert = repo.create_tag(session, "Dessert", category.id)
    cookie = repo.create_tag(session, "Cookie", category.id, parent_id=dessert.id)
    assert [t.name for t in repo.tag_descendants(session, dessert.id)] == ["Cookie", "Dessert"]

    recipe = repo.create_recipe(session, RecipeSpec(name="Snickerdoodles"))
    repo.tag_recipe(session, recipe.id, cookie.id)
    repo.tag_recipe(session, recipe.id, cookie.id)  # idempotent
    assert recipe.tags == [cookie]
    repo.untag_recipe(session, recipe.id, cookie.id)
    assert recipe.tags == []


def test_create_recipe_with_unknown_tag(session):
    import uuid

    with pytest.raises(repo.NotFound):
        repo.create_recipe(session, RecipeSpec(name="x", tag_ids=[uuid.uuid4()]))


def test_assets_and_orphans(session):
    scan = repo.register_asset(
        session,
        "originals/grandma-scan.jpg",
        original_filename="scan.jpg",
        content_type="image/jpeg",
        file_size_bytes=12345,
        source_type="original document",
    )
    photo = repo.register_asset(session, "photos/pie.jpg", source_type="photograph")
    assert {a.object_key for a in repo.list_orphan_assets(session)} >= {
        scan.object_key,
        photo.object_key,
    }

    recipe = repo.create_recipe(session, RecipeSpec(name="Pie", source_id=scan.id))
    repo.attach_asset(session, photo.id, recipe.id)
    assert repo.list_orphan_assets(session) == []

    session.expunge_all()
    loaded = repo.get_recipe(session, recipe.id)
    assert loaded.source.object_key == "originals/grandma-scan.jpg"
    assert {a.object_key for a in loaded.assets} == {scan.object_key, photo.object_key}

    repo.archive_recipe(session, recipe.id)
    assert len(repo.get_recipe(session, recipe.id).assets) == 2  # never auto-deleted


def test_update_configuration_replaces_lines(session, ingredients):
    recipe = _cookies(session, ingredients)
    config = next(c for c in recipe.configurations if c.name == "12 cookies")
    repo.update_configuration(
        session,
        config.id,
        name="Dozen",
        servings="12",
        positions=[
            PositionSpec([OptionSpec(ingredients["butter"].id, 1)]),
            PositionSpec([OptionSpec(ingredients["flour"].id, 2), OptionSpec(ingredients["bread_flour"].id, 2)]),
        ],
    )
    repo.check_constraints(session)
    session.expire_all()
    config = repo.get_configuration(session, config.id)
    assert config.name == "Dozen"
    assert [p.default_option.ingredient.name for p in config.positions] == ["Butter", "Flour"]
    assert [o.ingredient.name for o in config.positions[1].substitutions] == ["Bread flour"]
    with pytest.raises(ValueError):
        repo.update_configuration(session, config.id, recipe_id=None)


def test_delete_configuration_moves_default(session, ingredients):
    recipe = _cookies(session, ingredients)
    default = recipe.default_configuration_id
    other = next(c.id for c in recipe.configurations if c.id != default)
    repo.delete_configuration(session, default)
    repo.check_constraints(session)
    assert recipe.default_configuration_id == other
    with pytest.raises(ValueError):
        repo.delete_configuration(session, other)


def test_set_recipe_tags(session, ingredients):
    recipe = _cookies(session, ingredients)
    category = repo.get_tag_category(session, "Recipe category")
    cookie = repo.create_tag(session, "Cookie", category.id)
    repo.set_recipe_tags(session, recipe.id, [cookie.id])
    assert [t.name for t in recipe.tags] == ["Cookie"]
    with pytest.raises(repo.NotFound):
        repo.set_recipe_tags(session, recipe.id, [recipe.id])
    repo.set_recipe_tags(session, recipe.id, [])
    assert recipe.tags == []


def test_ingredient_for_name(session, ingredients):
    assert repo.ingredient_for_name(session, " plain flour ").id == ingredients["flour"].id
    created = repo.ingredient_for_name(session, "Rice flour")
    assert created.name == "Rice flour" and repo.resolve_ingredient(session, "rice FLOUR").id == created.id
    with pytest.raises(ValueError):
        repo.ingredient_for_name(session, "  ")
