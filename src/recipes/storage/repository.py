"""Data-access functions for the recipe store.

Every function takes a SQLAlchemy ``Session`` and leaves transaction control
(commit / rollback) to the caller. Several constraints are deferred to commit
time; call :func:`check_constraints` to validate them earlier.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from .models import (
    ConfigurationIngredientOption,
    ConfigurationIngredientPosition,
    Ingredient,
    IngredientAlias,
    Recipe,
    RecipeAsset,
    RecipeConfiguration,
    RecipeInstruction,
    Tag,
    TagCategory,
    Unit,
    recipe_tag,
)


class NotFound(LookupError):
    pass


def check_constraints(session: Session) -> None:
    """Flush and evaluate all deferred constraints now instead of at commit."""
    session.flush()
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    session.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _get(session: Session, model, id_: uuid.UUID):
    obj = session.get(model, id_)
    if obj is None:
        raise NotFound(f"{model.__name__} {id_} not found")
    return obj


# --- Recipe input specs -----------------------------------------------------


@dataclass
class OptionSpec:
    ingredient_id: uuid.UUID
    quantity: Decimal | int | float | str | None = None
    unit_id: uuid.UUID | None = None
    preparation: str | None = None
    is_default: bool = False
    notes: str | None = None


@dataclass
class PositionSpec:
    """One ingredient line: the default option followed by any substitutions.

    If no option is flagged ``is_default``, the first one becomes the default.
    """

    options: Sequence[OptionSpec]
    notes: str | None = None


@dataclass
class ConfigurationSpec:
    name: str
    positions: Sequence[PositionSpec] = ()
    description: str | None = None
    servings: Decimal | int | float | str | None = None


@dataclass
class InstructionSpec:
    instruction: str
    notes: str | None = None


@dataclass
class RecipeSpec:
    name: str
    description: str | None = None
    notes: str | None = None
    preparation_time_seconds: int | None = None
    cooking_time_seconds: int | None = None
    resting_time_seconds: int | None = None
    rating: int | None = None
    source_id: uuid.UUID | None = None
    configurations: Sequence[ConfigurationSpec] = ()
    #: Index into ``configurations``; defaults to the first one if any exist.
    default_configuration: int | None = 0
    instructions: Sequence[InstructionSpec | str] = ()
    tag_ids: Sequence[uuid.UUID] = field(default_factory=tuple)


def _quantity(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _build_position(sort_order: int, spec: PositionSpec) -> ConfigurationIngredientPosition:
    if not spec.options:
        raise ValueError("An ingredient position needs at least one option")
    has_default = any(o.is_default for o in spec.options)
    return ConfigurationIngredientPosition(
        sort_order=sort_order,
        notes=spec.notes,
        options=[
            ConfigurationIngredientOption(
                ingredient_id=o.ingredient_id,
                quantity=_quantity(o.quantity),
                unit_id=o.unit_id,
                preparation=o.preparation,
                is_default=o.is_default or (not has_default and i == 0),
                notes=o.notes,
            )
            for i, o in enumerate(spec.options)
        ],
    )


def _build_configuration(spec: ConfigurationSpec) -> RecipeConfiguration:
    return RecipeConfiguration(
        name=spec.name,
        description=spec.description,
        servings=_quantity(spec.servings),
        positions=[_build_position(i, p) for i, p in enumerate(spec.positions)],
    )


# --- Recipes ----------------------------------------------------------------


def create_recipe(session: Session, spec: RecipeSpec) -> Recipe:
    """Create a recipe with its configurations, instructions and tags."""
    recipe = Recipe(
        name=spec.name,
        description=spec.description,
        notes=spec.notes,
        preparation_time_seconds=spec.preparation_time_seconds,
        cooking_time_seconds=spec.cooking_time_seconds,
        resting_time_seconds=spec.resting_time_seconds,
        rating=spec.rating,
        source_id=spec.source_id,
        configurations=[_build_configuration(c) for c in spec.configurations],
        instructions=[
            RecipeInstruction(
                sort_order=i,
                instruction=ins if isinstance(ins, str) else ins.instruction,
                notes=None if isinstance(ins, str) else ins.notes,
            )
            for i, ins in enumerate(spec.instructions)
        ],
    )
    if spec.tag_ids:
        recipe.tags = list(
            session.scalars(select(Tag).where(Tag.id.in_(spec.tag_ids)))
        )
        missing = set(spec.tag_ids) - {t.id for t in recipe.tags}
        if missing:
            raise NotFound(f"Tags not found: {sorted(map(str, missing))}")
    session.add(recipe)
    session.flush()  # assigns server-generated ids

    if spec.configurations and spec.default_configuration is not None:
        recipe.default_configuration_id = recipe.configurations[
            spec.default_configuration
        ].id
        session.flush()
    if spec.source_id is not None:
        attach_asset(session, spec.source_id, recipe.id)
    return recipe


def add_configuration(
    session: Session, recipe_id: uuid.UUID, spec: ConfigurationSpec, *, make_default: bool = False
) -> RecipeConfiguration:
    recipe = _get(session, Recipe, recipe_id)
    config = _build_configuration(spec)
    recipe.configurations.append(config)
    session.flush()
    if make_default:
        recipe.default_configuration_id = config.id
        session.flush()
    return config


def get_recipe(session: Session, recipe_id: uuid.UUID) -> Recipe:
    """Load a recipe with everything needed to display it."""
    stmt = (
        select(Recipe)
        .where(Recipe.id == recipe_id)
        .options(
            selectinload(Recipe.configurations)
            .selectinload(RecipeConfiguration.positions)
            .selectinload(ConfigurationIngredientPosition.options)
            .options(
                selectinload(ConfigurationIngredientOption.ingredient),
                selectinload(ConfigurationIngredientOption.unit),
            ),
            selectinload(Recipe.instructions),
            selectinload(Recipe.tags).selectinload(Tag.category),
            selectinload(Recipe.assets),
        )
    )
    recipe = session.scalars(stmt).one_or_none()
    if recipe is None:
        raise NotFound(f"Recipe {recipe_id} not found")
    return recipe


def list_recipes(
    session: Session, *, include_archived: bool = False, limit: int | None = None, offset: int = 0
) -> list[Recipe]:
    stmt = select(Recipe).order_by(func.lower(Recipe.name), Recipe.id).offset(offset)
    if not include_archived:
        stmt = stmt.where(Recipe.is_archived.is_(False))
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


def find_recipes_by_name(session: Session, name: str) -> list[Recipe]:
    """Case-insensitive exact name lookup among active recipes."""
    return list(
        session.scalars(
            select(Recipe).where(
                func.lower(Recipe.name) == name.lower(), Recipe.is_archived.is_(False)
            )
        )
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_recipes(
    session: Session,
    *,
    query: str | None = None,
    tag_ids: Sequence[uuid.UUID] = (),
    include_archived: bool = False,
    limit: int | None = 50,
    offset: int = 0,
) -> list[Recipe]:
    """Recipes whose name contains ``query`` (ignoring case) and that carry
    every tag in ``tag_ids`` or a descendant of it."""
    stmt = (
        select(Recipe)
        .options(selectinload(Recipe.tags).selectinload(Tag.category))
        .order_by(func.lower(Recipe.name), Recipe.id)
        .offset(offset)
    )
    if query and query.strip():
        pattern = f"%{_escape_like(query.strip())}%"
        stmt = stmt.where(Recipe.name.ilike(pattern, escape="\\"))
    for tag_id in dict.fromkeys(tag_ids):
        stmt = stmt.where(
            exists().where(
                recipe_tag.c.recipe_id == Recipe.id,
                recipe_tag.c.tag_id.in_(_descendant_ids(Tag, tag_id)),
            )
        )
    if not include_archived:
        stmt = stmt.where(Recipe.is_archived.is_(False))
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


_UPDATABLE_RECIPE_FIELDS = frozenset(
    {
        "name",
        "description",
        "notes",
        "preparation_time_seconds",
        "cooking_time_seconds",
        "resting_time_seconds",
        "rating",
        "default_configuration_id",
        "source_id",
    }
)


def update_recipe(session: Session, recipe_id: uuid.UUID, **fields) -> Recipe:
    unknown = set(fields) - _UPDATABLE_RECIPE_FIELDS
    if unknown:
        raise ValueError(f"Cannot update recipe fields: {sorted(unknown)}")
    recipe = _get(session, Recipe, recipe_id)
    for key, value in fields.items():
        setattr(recipe, key, value)
    session.flush()
    return recipe


def set_instructions(
    session: Session, recipe_id: uuid.UUID, instructions: Sequence[InstructionSpec | str]
) -> Recipe:
    """Replace a recipe's instructions with a new ordered list."""
    recipe = _get(session, Recipe, recipe_id)
    recipe.instructions = [
        RecipeInstruction(
            sort_order=i,
            instruction=ins if isinstance(ins, str) else ins.instruction,
            notes=None if isinstance(ins, str) else ins.notes,
        )
        for i, ins in enumerate(instructions)
    ]
    session.flush()
    return recipe


def archive_recipe(session: Session, recipe_id: uuid.UUID) -> Recipe:
    return update_archived(session, Recipe, recipe_id, True)


def unarchive_recipe(session: Session, recipe_id: uuid.UUID) -> Recipe:
    return update_archived(session, Recipe, recipe_id, False)


def update_archived(session: Session, model, id_: uuid.UUID, archived: bool):
    obj = _get(session, model, id_)
    obj.is_archived = archived
    session.flush()
    return obj


# --- Ingredients ------------------------------------------------------------


def create_ingredient(
    session: Session,
    name: str,
    *,
    description: str | None = None,
    parent_id: uuid.UUID | None = None,
    aliases: Iterable[str] = (),
) -> Ingredient:
    ingredient = Ingredient(
        name=name,
        description=description,
        parent_id=parent_id,
        aliases=[IngredientAlias(alias=a) for a in aliases],
    )
    session.add(ingredient)
    session.flush()
    return ingredient


def add_alias(session: Session, ingredient_id: uuid.UUID, alias: str) -> IngredientAlias:
    _get(session, Ingredient, ingredient_id)
    row = IngredientAlias(ingredient_id=ingredient_id, alias=alias)
    session.add(row)
    session.flush()
    return row


def resolve_ingredient(session: Session, name: str) -> Ingredient | None:
    """Find an ingredient by canonical name or alias, ignoring case."""
    key = name.strip().lower()
    stmt = (
        select(Ingredient)
        .outerjoin(IngredientAlias)
        .where(or_(func.lower(Ingredient.name) == key, func.lower(IngredientAlias.alias) == key))
        # Prefer a canonical-name match over an alias match.
        .order_by((func.lower(Ingredient.name) != key))
        .limit(1)
    )
    return session.scalars(stmt).first()


def _descendant_ids(model, root_id: uuid.UUID):
    """A subquery of ``root_id`` and the ids of all its (transitive) children."""
    tree = select(model.id).where(model.id == root_id).cte(recursive=True)
    tree = tree.union(select(model.id).where(model.parent_id == tree.c.id))
    return select(tree.c.id)


def _descendants(session: Session, model, root_id: uuid.UUID, include_self: bool, include_archived: bool):
    stmt = select(model).where(model.id.in_(_descendant_ids(model, root_id))).order_by(model.name)
    if not include_self:
        stmt = stmt.where(model.id != root_id)
    if not include_archived:
        stmt = stmt.where(model.is_archived.is_(False))
    return list(session.scalars(stmt))


def ingredient_descendants(
    session: Session,
    ingredient_id: uuid.UUID,
    *,
    include_self: bool = True,
    include_archived: bool = False,
) -> list[Ingredient]:
    """The ingredient and all of its (transitive) children."""
    return _descendants(session, Ingredient, ingredient_id, include_self, include_archived)


def archive_ingredient(session: Session, ingredient_id: uuid.UUID) -> Ingredient:
    return update_archived(session, Ingredient, ingredient_id, True)


# --- Units ------------------------------------------------------------------


def get_unit(session: Session, name_or_abbreviation: str) -> Unit | None:
    key = name_or_abbreviation.strip().lower()
    stmt = select(Unit).where(
        or_(func.lower(Unit.name) == key, func.lower(Unit.abbreviation) == key)
    )
    return session.scalars(stmt).first()


def list_units(session: Session) -> list[Unit]:
    return list(session.scalars(select(Unit).order_by(Unit.unit_type, Unit.name)))


# --- Tags -------------------------------------------------------------------


def get_tag_category(session: Session, name: str) -> TagCategory | None:
    return session.scalars(
        select(TagCategory).where(func.lower(TagCategory.name) == name.lower())
    ).first()


def list_tag_categories(session: Session) -> list[TagCategory]:
    return list(session.scalars(select(TagCategory).order_by(TagCategory.name)))


def list_tags(session: Session, *, include_archived: bool = False) -> list[Tag]:
    """All tags, ordered by category name then tag name."""
    stmt = (
        select(Tag)
        .join(Tag.category)
        .options(selectinload(Tag.category))
        .order_by(TagCategory.name, func.lower(Tag.name))
    )
    if not include_archived:
        stmt = stmt.where(Tag.is_archived.is_(False))
    return list(session.scalars(stmt))


def create_tag(
    session: Session,
    name: str,
    category_id: uuid.UUID,
    *,
    description: str | None = None,
    parent_id: uuid.UUID | None = None,
) -> Tag:
    tag = Tag(name=name, category_id=category_id, description=description, parent_id=parent_id)
    session.add(tag)
    session.flush()
    return tag


def tag_descendants(
    session: Session,
    tag_id: uuid.UUID,
    *,
    include_self: bool = True,
    include_archived: bool = False,
) -> list[Tag]:
    return _descendants(session, Tag, tag_id, include_self, include_archived)


def tag_recipe(session: Session, recipe_id: uuid.UUID, tag_id: uuid.UUID) -> None:
    """Attach a tag to a recipe (no-op if already attached)."""
    recipe = _get(session, Recipe, recipe_id)
    tag = _get(session, Tag, tag_id)
    if tag not in recipe.tags:
        recipe.tags.append(tag)
    session.flush()


def untag_recipe(session: Session, recipe_id: uuid.UUID, tag_id: uuid.UUID) -> None:
    session.execute(
        recipe_tag.delete().where(
            recipe_tag.c.recipe_id == recipe_id, recipe_tag.c.tag_id == tag_id
        )
    )
    recipe = session.get(Recipe, recipe_id)
    if recipe is not None:
        session.expire(recipe, ["tags"])


def archive_tag(session: Session, tag_id: uuid.UUID) -> Tag:
    return update_archived(session, Tag, tag_id, True)


# --- Assets -----------------------------------------------------------------


def register_asset(
    session: Session,
    object_key: str,
    *,
    recipe_id: uuid.UUID | None = None,
    original_filename: str | None = None,
    content_type: str | None = None,
    file_size_bytes: int | None = None,
    checksum: str | None = None,
    source_type: str | None = None,
    description: str | None = None,
) -> RecipeAsset:
    """Record metadata for a file that has already been uploaded to object storage."""
    asset = RecipeAsset(
        object_key=object_key,
        recipe_id=recipe_id,
        original_filename=original_filename,
        content_type=content_type,
        file_size_bytes=file_size_bytes,
        checksum=checksum,
        source_type=source_type,
        description=description,
    )
    session.add(asset)
    session.flush()
    return asset


def attach_asset(session: Session, asset_id: uuid.UUID, recipe_id: uuid.UUID | None) -> RecipeAsset:
    asset = _get(session, RecipeAsset, asset_id)
    if recipe_id is not None:
        _get(session, Recipe, recipe_id)
    asset.recipe_id = recipe_id
    session.flush()
    return asset


def list_orphan_assets(session: Session) -> list[RecipeAsset]:
    """Assets not attached to (or the source of) any recipe, oldest first.

    Intended for an administrative cleanup process; nothing is deleted here.
    """
    referenced_as_source = exists().where(Recipe.source_id == RecipeAsset.id)
    return list(
        session.scalars(
            select(RecipeAsset)
            .where(RecipeAsset.recipe_id.is_(None), ~referenced_as_source)
            .order_by(RecipeAsset.created_at, RecipeAsset.id)
        )
    )
