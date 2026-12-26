"""Data-access functions for the recipe store.

Every function takes a SQLAlchemy ``Session`` and leaves transaction control
(commit / rollback) to the caller. Several constraints are deferred to commit
time; call :func:`check_constraints` to validate them earlier.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import Text, and_, case, cast, delete, exists, func, or_, select, text, true, update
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
    UnitType,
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


def get_configuration(session: Session, config_id: uuid.UUID) -> RecipeConfiguration:
    return _get(session, RecipeConfiguration, config_id)


def update_configuration(
    session: Session,
    config_id: uuid.UUID,
    *,
    positions: Sequence[PositionSpec] | None = None,
    **fields,
) -> RecipeConfiguration:
    """Change a configuration's ``name``, ``description`` or ``servings``, and,
    when ``positions`` is given, replace its ingredient lines with them."""
    unknown = set(fields) - {"name", "description", "servings"}
    if unknown:
        raise ValueError(f"Cannot update configuration fields: {sorted(unknown)}")
    config = _get(session, RecipeConfiguration, config_id)
    for key, value in fields.items():
        setattr(config, key, _quantity(value) if key == "servings" else value)
    if positions is not None:
        new = [_build_position(i, p) for i, p in enumerate(positions)]
        config.positions = []
        session.flush()  # delete the old lines before their sort orders are reused
        config.positions = new
    session.flush()
    return config


def delete_configuration(session: Session, config_id: uuid.UUID) -> Recipe:
    """Delete a configuration. A recipe keeps at least one; when the default
    is deleted, the first remaining configuration (by name) becomes the default."""
    config = _get(session, RecipeConfiguration, config_id)
    recipe = config.recipe
    remaining = [c for c in recipe.configurations if c.id != config.id]
    if not remaining:
        raise ValueError("A recipe needs at least one configuration")
    if recipe.default_configuration_id == config.id:
        recipe.default_configuration_id = remaining[0].id
    recipe.configurations.remove(config)
    session.flush()
    return recipe


def set_recipe_tags(session: Session, recipe_id: uuid.UUID, tag_ids: Iterable[uuid.UUID]) -> Recipe:
    """Replace a recipe's tags."""
    recipe = _get(session, Recipe, recipe_id)
    ids = set(tag_ids)
    tags = list(session.scalars(select(Tag).where(Tag.id.in_(ids)))) if ids else []
    missing = ids - {t.id for t in tags}
    if missing:
        raise NotFound(f"Tags not found: {sorted(map(str, missing))}")
    recipe.tags = tags
    session.flush()
    return recipe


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
            selectinload(Recipe.source),
            selectinload(Recipe.image),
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


@dataclass
class SearchCriteria:
    """What a recipe search filters on. Every field is optional.

    - ``query``: words that must all appear in the recipe name, ignoring case,
      accents and order. A word matches as a substring of the name, or, from four
      letters on, as a whole name word with a typo or two (see
      :func:`_name_matches`): "thai bique" finds "Thai Shrimp Bisque".
    - ``tag_ids``: grouped by tag category. A recipe must carry, in every
      category that has a selected tag, at least one of that category's tags
      or a descendant of one (OR within a category, AND across categories).
    - ``required_ingredients``: the recipe uses each of them (or a child), as
      any option (default or substitution) in any configuration.
    - ``rejected_ingredients``: the recipe uses none of them (or a child) as a
      *default* option in any configuration. A substitution alone is fine.
    - ``optional_ingredients``/``min_optional``: the recipe uses at least
      ``min_optional`` of them, matched like required ingredients.
    - ``max_total_minutes``: preparation + cooking + resting time is at most
      this. Recipes without any time are excluded while this is set.
    - ``time_ranges``: ``(low, high)`` minute bounds, either one ``None`` for
      open-ended. The total time must fall in at least one range (OR), with
      ``low < total <= high`` (a ``None`` low means from 0). Recipes without
      any time are excluded while this is set.
    - ``unit_ids``: the recipe uses at least one of these units (OR).

    Tags therefore OR within a category (seasons, categories, equipment…)
    and AND across categories; required ingredients AND together.
    """

    query: str | None = None
    tag_ids: Sequence[uuid.UUID] = ()
    required_ingredients: Sequence[uuid.UUID] = ()
    rejected_ingredients: Sequence[uuid.UUID] = ()
    optional_ingredients: Sequence[uuid.UUID] = ()
    min_optional: int = 1
    max_total_minutes: int | None = None
    time_ranges: Sequence[tuple[int | None, int | None]] = ()
    unit_ids: Sequence[uuid.UUID] = ()
    include_archived: bool = False
    #: Only archived recipes (overrides ``include_archived``).
    archived_only: bool = False


def _uses_ingredient(ingredient_id: uuid.UUID, *, default_only: bool = False):
    """True when the outer ``Recipe`` uses the ingredient or one of its children."""
    conditions = [
        RecipeConfiguration.recipe_id == Recipe.id,
        ConfigurationIngredientPosition.configuration_id == RecipeConfiguration.id,
        ConfigurationIngredientOption.position_id == ConfigurationIngredientPosition.id,
        ConfigurationIngredientOption.ingredient_id.in_(_descendant_ids(Ingredient, ingredient_id)),
    ]
    if default_only:
        conditions.append(ConfigurationIngredientOption.is_default.is_(True))
    return exists().where(*conditions)


def _allowed_typos(word: str) -> int:
    """Edits (Levenshtein distance) a query word may be from a name word."""
    n = len(word)
    return 0 if n < 4 else 1 if n < 8 else 2


def _name_matches(word: str):
    """True when the outer ``Recipe``'s name contains ``word``, or has a word
    within :func:`_allowed_typos` edits of it. Both sides are lower-cased and
    stripped of accents first, so "gulyas" finds "Gulyás"."""
    name = func.unaccent(func.lower(Recipe.name))
    folded = func.unaccent(word.lower())
    substring = name.like(func.concat("%", func.unaccent(_escape_like(word.lower())), "%"), escape="\\")
    typos = _allowed_typos(word)
    if not typos:
        return substring
    name_words = (
        func.regexp_split_to_table(name, "[^[:alnum:]]+")
        .table_valued("w")
        .render_derived()
    )
    near = exists(
        select(1)
        .select_from(name_words)
        .where(func.levenshtein_less_equal(name_words.c.w, folded, typos) <= typos)
    )
    return or_(substring, near)


def _search_filters(session: Session, c: SearchCriteria) -> list:
    filters = []
    for word in dict.fromkeys((c.query or "").split()):
        filters.append(_name_matches(word))

    tag_ids = list(dict.fromkeys(c.tag_ids))
    if tag_ids:
        category_of = dict(session.execute(select(Tag.id, Tag.category_id).where(Tag.id.in_(tag_ids))).all())
        groups: dict[object, list[uuid.UUID]] = {}
        for tag_id in tag_ids:
            # An unknown tag forms its own group, which nothing matches.
            groups.setdefault(category_of.get(tag_id, tag_id), []).append(tag_id)
        for group in groups.values():
            filters.append(
                exists().where(
                    recipe_tag.c.recipe_id == Recipe.id,
                    or_(*(recipe_tag.c.tag_id.in_(_descendant_ids(Tag, t)) for t in group)),
                )
            )

    for ingredient_id in dict.fromkeys(c.required_ingredients):
        filters.append(_uses_ingredient(ingredient_id))
    for ingredient_id in dict.fromkeys(c.rejected_ingredients):
        filters.append(~_uses_ingredient(ingredient_id, default_only=True))
    optional = list(dict.fromkeys(c.optional_ingredients))
    if optional and c.min_optional > 0:
        matched = sum(case((_uses_ingredient(i), 1), else_=0) for i in optional)
        filters.append(matched >= c.min_optional)

    times = (Recipe.preparation_time_seconds, Recipe.cooking_time_seconds, Recipe.resting_time_seconds)
    total = sum(func.coalesce(t, 0) for t in times)
    if c.max_total_minutes is not None or c.time_ranges:
        filters.append(or_(*(t.is_not(None) for t in times)))
    if c.max_total_minutes is not None:
        filters.append(total <= c.max_total_minutes * 60)
    if c.time_ranges:
        ranges = []
        for low, high in c.time_ranges:
            bounds = []
            if low is not None:
                bounds.append(total > low * 60)
            if high is not None:
                bounds.append(total <= high * 60)
            ranges.append(and_(true(), *bounds))
        filters.append(or_(*ranges))

    unit_ids = list(dict.fromkeys(c.unit_ids))
    if unit_ids:
        filters.append(
            exists().where(
                RecipeConfiguration.recipe_id == Recipe.id,
                ConfigurationIngredientPosition.configuration_id == RecipeConfiguration.id,
                ConfigurationIngredientOption.position_id == ConfigurationIngredientPosition.id,
                ConfigurationIngredientOption.unit_id.in_(unit_ids),
            )
        )

    if c.archived_only:
        filters.append(Recipe.is_archived.is_(True))
    elif not c.include_archived:
        filters.append(Recipe.is_archived.is_(False))
    return filters


def _first_category():
    """The alphabetically first of a recipe's categories, or NULL."""
    return (
        select(func.min(func.lower(Tag.name)))
        .join(recipe_tag, recipe_tag.c.tag_id == Tag.id)
        .join(TagCategory, TagCategory.id == Tag.category_id)
        .where(recipe_tag.c.recipe_id == Recipe.id, TagCategory.name == "Recipe category")
        .correlate(Recipe)
        .scalar_subquery()
    )


def search_recipes(
    session: Session,
    criteria: SearchCriteria | None = None,
    *,
    sort: str | None = None,
    descending: bool = False,
    seed: str | None = None,
    limit: int | None = 50,
    offset: int = 0,
    **criteria_fields,
) -> list[Recipe]:
    """Recipes matching ``criteria`` (or the same fields given as keywords).

    ``sort`` is "name", or "category": the recipe's first category
    alphabetically, then the name; recipes without one come last either way.
    ``descending`` reverses the sort (within a category, names stay A to Z).
    Without ``sort`` the order is by name, or, when ``seed`` is given, random
    but stable for that seed. Paging neither repeats nor skips recipes.
    """
    criteria = criteria or SearchCriteria(**criteria_fields)
    name = func.lower(Recipe.name)
    if sort == "category":
        category = _first_category()
        order = ((category.desc() if descending else category.asc()).nulls_last(), name, Recipe.id)
    elif sort not in (None, "name"):
        raise ValueError(f"Unknown sort: {sort}")
    elif sort is None and seed is not None:
        order = (func.md5(func.concat(cast(Recipe.id, Text), seed)), Recipe.id)
    else:
        order = (name.desc() if descending else name, Recipe.id)
    stmt = (
        select(Recipe)
        .where(*_search_filters(session, criteria))
        .options(selectinload(Recipe.tags).selectinload(Tag.category))
        .order_by(*order)
        .offset(offset)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


def count_recipes(session: Session, criteria: SearchCriteria | None = None, **criteria_fields) -> int:
    """How many recipes :func:`search_recipes` would return without a limit."""
    criteria = criteria or SearchCriteria(**criteria_fields)
    stmt = select(func.count()).select_from(Recipe).where(*_search_filters(session, criteria))
    return session.scalar(stmt)


PHOTO_SOURCE_TYPE = "photo"


def recipe_thumbnails(session: Session, recipe_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """For each recipe that has one, the id of its display image: the chosen one
    (``image_id``), else its first photo asset (an image whose ``source_type`` is
    ``photo``). Scans of recipe pages don't count."""
    ids = list(recipe_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(RecipeAsset.recipe_id, RecipeAsset.id)
        .where(
            RecipeAsset.recipe_id.in_(ids),
            RecipeAsset.source_type == PHOTO_SOURCE_TYPE,
            RecipeAsset.content_type.like("image/%"),
        )
        .order_by(RecipeAsset.recipe_id, RecipeAsset.created_at, RecipeAsset.id)
    )
    chosen = select(Recipe.id, Recipe.image_id).where(Recipe.id.in_(ids), Recipe.image_id.is_not(None))
    thumbs: dict[uuid.UUID, uuid.UUID] = {r: a for r, a in session.execute(chosen)}
    for recipe_id, asset_id in rows:
        thumbs.setdefault(recipe_id, asset_id)
    return thumbs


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
        "image_id",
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
    """Restore a recipe, and with it any archived ingredient or tag it uses:
    they are in active use again, so they belong back on the lists. (Archiving
    a recipe, the other way round, leaves its ingredients and tags alone.)"""
    recipe = update_archived(session, Recipe, recipe_id, False)
    ingredient_ids = select(ConfigurationIngredientOption.ingredient_id).join(
        ConfigurationIngredientPosition, ConfigurationIngredientPosition.id == ConfigurationIngredientOption.position_id
    ).join(
        RecipeConfiguration, RecipeConfiguration.id == ConfigurationIngredientPosition.configuration_id
    ).where(RecipeConfiguration.recipe_id == recipe_id)
    session.execute(
        update(Ingredient)
        .where(Ingredient.id.in_(ingredient_ids), Ingredient.is_archived.is_(True))
        .values(is_archived=False)
    )
    tag_ids = select(recipe_tag.c.tag_id).where(recipe_tag.c.recipe_id == recipe_id)
    session.execute(update(Tag).where(Tag.id.in_(tag_ids), Tag.is_archived.is_(True)).values(is_archived=False))
    session.flush()
    return recipe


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


def ingredient_for_name(session: Session, name: str) -> Ingredient:
    """The ingredient with this name or alias, created if there is none."""
    name = name.strip()
    if not name:
        raise ValueError("An ingredient needs a name")
    found = resolve_ingredient(session, name)
    if found is None:
        return create_ingredient(session, name)
    if found.is_archived:  # deleted from the list earlier; in use again, so show it again
        found.is_archived = False
        session.flush()
    return found


def search_ingredients(
    session: Session, query: str, *, limit: int = 20
) -> list[tuple[Ingredient, str | None]]:
    """Active ingredients whose name or an alias contains ``query`` (ignoring
    case), as ``(ingredient, matched alias or None)``. Names that start with
    the query come first."""
    key = query.strip().lower()
    if not key:
        return []
    pattern = f"%{_escape_like(key)}%"
    alias = func.lower(IngredientAlias.alias)
    name = func.lower(Ingredient.name)
    name_hit = name.like(pattern, escape="\\")
    stmt = (
        select(Ingredient, case((name_hit, None), else_=IngredientAlias.alias))
        .outerjoin(IngredientAlias)
        .where(Ingredient.is_archived.is_(False), or_(name_hit, alias.like(pattern, escape="\\")))
        .options(selectinload(Ingredient.parent))
        .order_by(
            ~name.startswith(key, autoescape=True),
            ~name_hit,
            func.length(Ingredient.name),
            name,
        )
        .limit(limit * 4)
    )
    seen: dict[uuid.UUID, tuple[Ingredient, str | None]] = {}
    for ingredient, matched_alias in session.execute(stmt):
        if ingredient.id not in seen:
            seen[ingredient.id] = (ingredient, matched_alias)
    return list(seen.values())[:limit]


def get_ingredients(session: Session, ingredient_ids: Iterable[uuid.UUID]) -> list[Ingredient]:
    ids = list(ingredient_ids)
    if not ids:
        return []
    stmt = select(Ingredient).where(Ingredient.id.in_(ids)).options(selectinload(Ingredient.parent))
    return list(session.scalars(stmt.order_by(Ingredient.name)))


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


def list_tags(session: Session, *, include_archived: bool = False, archived_only: bool = False) -> list[Tag]:
    """All tags, ordered by category name then tag name. Archived ones are
    left out, unless ``include_archived``; ``archived_only`` lists just them."""
    stmt = (
        select(Tag)
        .join(Tag.category)
        .options(selectinload(Tag.category))
        .order_by(TagCategory.name, func.lower(Tag.name))
    )
    if archived_only:
        stmt = stmt.where(Tag.is_archived.is_(True))
    elif not include_archived:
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


# --- Catalog: counts, edits, merges -----------------------------------------


def _rolled_up(pairs: Iterable[tuple[uuid.UUID, uuid.UUID]], parent_of: dict) -> dict[uuid.UUID, int]:
    """Distinct recipes per item, each recipe also counting for every ancestor
    of the item it uses. ``pairs`` are ``(recipe_id, item_id)``."""
    recipes: dict[uuid.UUID, set[uuid.UUID]] = {}
    for recipe_id, item_id in pairs:
        seen = set()
        node = item_id
        while node is not None and node not in seen:  # stops on a cycle
            seen.add(node)
            recipes.setdefault(node, set()).add(recipe_id)
            node = parent_of.get(node)
    return {item: len(ids) for item, ids in recipes.items()}


def _recipe_option_pairs(column, archived: bool):
    return (
        select(RecipeConfiguration.recipe_id, column)
        .join(Recipe, Recipe.id == RecipeConfiguration.recipe_id)
        .join(ConfigurationIngredientPosition, ConfigurationIngredientPosition.configuration_id == RecipeConfiguration.id)
        .join(ConfigurationIngredientOption, ConfigurationIngredientOption.position_id == ConfigurationIngredientPosition.id)
        .where(Recipe.is_archived.is_(archived), column.is_not(None))
        .distinct()
    )


def ingredient_recipe_counts(session: Session, *, archived: bool = False) -> dict[uuid.UUID, int]:
    """Active (or, with ``archived``, archived) recipes using each ingredient
    or one of its children, as any option (the same rule as a
    required-ingredient search)."""
    parent_of = dict(session.execute(select(Ingredient.id, Ingredient.parent_id)).all())
    pairs = session.execute(_recipe_option_pairs(ConfigurationIngredientOption.ingredient_id, archived)).all()
    return _rolled_up(pairs, parent_of)


def unit_recipe_counts(session: Session, *, archived: bool = False) -> dict[uuid.UUID, int]:
    """Active (or archived) recipes using each unit somewhere in their ingredient lists."""
    counts: dict[uuid.UUID, int] = {}
    for _, unit_id in session.execute(_recipe_option_pairs(ConfigurationIngredientOption.unit_id, archived)):
        counts[unit_id] = counts.get(unit_id, 0) + 1
    return counts


def tag_recipe_counts(session: Session, *, archived: bool = False) -> dict[uuid.UUID, int]:
    """Active (or archived) recipes carrying each tag or one of its descendants."""
    parent_of = dict(session.execute(select(Tag.id, Tag.parent_id)).all())
    pairs = session.execute(
        select(recipe_tag.c.recipe_id, recipe_tag.c.tag_id)
        .join(Recipe, Recipe.id == recipe_tag.c.recipe_id)
        .where(Recipe.is_archived.is_(archived))
    ).all()
    return _rolled_up(pairs, parent_of)


def list_ingredients(session: Session, *, archived: bool = False) -> list[Ingredient]:
    """Every active (or, with ``archived``, every archived) ingredient with
    its parent and aliases loaded."""
    stmt = (
        select(Ingredient)
        .where(Ingredient.is_archived.is_(archived))
        .options(selectinload(Ingredient.parent), selectinload(Ingredient.aliases))
        .order_by(func.lower(Ingredient.name))
    )
    return list(session.scalars(stmt))


def _check_parent(session: Session, model, item_id: uuid.UUID, parent_id: uuid.UUID | None) -> None:
    if parent_id is None:
        return
    _get(session, model, parent_id)
    if parent_id in set(session.scalars(_descendant_ids(model, item_id))):
        raise ValueError("An item cannot be its own parent or sit under one of its own children")


def _clean_aliases(name: str, aliases: Iterable[str]) -> list[str]:
    out: dict[str, str] = {}
    for alias in aliases:
        alias = alias.strip()
        if alias and alias.lower() != name.strip().lower():
            out.setdefault(alias.lower(), alias)
    return list(out.values())


def set_aliases(session: Session, ingredient: Ingredient, aliases: Iterable[str]) -> None:
    """Make ``aliases`` the ingredient's whole alias list. Rows whose text
    stays (ignoring case) are kept, so the unique index never sees a clash."""
    session.flush()
    session.expire(ingredient, ["aliases"])  # rows added elsewhere (add_alias) must be seen
    wanted = {a.lower(): a for a in _clean_aliases(ingredient.name, aliases)}
    for row in list(ingredient.aliases):
        if row.alias.lower() in wanted:
            row.alias = wanted.pop(row.alias.lower())
        else:
            ingredient.aliases.remove(row)
    session.flush()  # deletes go out before the inserts below
    for alias in wanted.values():
        ingredient.aliases.append(IngredientAlias(alias=alias))
    session.flush()


def update_ingredient(
    session: Session,
    ingredient_id: uuid.UUID,
    *,
    name: str,
    description: str | None,
    parent_id: uuid.UUID | None,
    aliases: Iterable[str],
) -> Ingredient:
    ingredient = _get(session, Ingredient, ingredient_id)
    _check_parent(session, Ingredient, ingredient_id, parent_id)
    ingredient.name = name
    ingredient.description = description
    ingredient.parent_id = parent_id
    session.flush()
    set_aliases(session, ingredient, aliases)
    session.expire(ingredient, ["parent"])
    return ingredient


def merge_ingredients(session: Session, keep_id: uuid.UUID, merge_ids: Iterable[uuid.UUID]) -> Ingredient:
    """Fold ``merge_ids`` into ``keep_id``: every recipe line, child and alias
    moves to the kept ingredient, the merged names become its aliases, and
    the merged ingredients are deleted.

    A position that ends up offering the same ingredient twice keeps only the
    first (the default, then substitutions in order)."""
    merged = list(dict.fromkeys(merge_ids))
    if not merged:
        raise ValueError("Choose at least one ingredient to merge")
    if keep_id in merged:
        raise ValueError("The ingredient you keep cannot also be merged away")
    keep = _get(session, Ingredient, keep_id)
    gone = [_get(session, Ingredient, i) for i in merged]
    merged_set = set(merged)
    session.flush()
    for g in gone:
        session.expire(g, ["aliases"])
    names = [g.name for g in gone]
    moved_aliases = [a.alias for g in gone for a in g.aliases]

    # 1. Recipe lines.
    positions = session.scalars(
        select(ConfigurationIngredientPosition)
        .where(
            ConfigurationIngredientPosition.id.in_(
                select(ConfigurationIngredientOption.position_id).where(
                    ConfigurationIngredientOption.ingredient_id.in_(merged)
                )
            )
        )
        .options(selectinload(ConfigurationIngredientPosition.options))
    ).all()
    for position in positions:
        for option in position.options:
            if option.ingredient_id in merged_set:
                option.ingredient_id = keep_id
                session.expire(option, ["ingredient"])
        seen = {o.ingredient_id for o in position.options if o.is_default}
        for option in [o for o in position.options if not o.is_default]:
            if option.ingredient_id in seen:
                position.options.remove(option)
            else:
                seen.add(option.ingredient_id)
    session.flush()

    # 2. Children, and the kept ingredient's own parent if it was merged away.
    parent = keep.parent_id
    while parent in merged_set:
        parent = session.get(Ingredient, parent).parent_id
    keep.parent_id = parent
    session.execute(
        update(Ingredient)
        .where(Ingredient.parent_id.in_(merged), Ingredient.id != keep_id)
        .values(parent_id=keep_id)
    )
    session.flush()

    # 3-5. Delete the merged ingredients (and their alias rows), then give
    # their names and aliases to the kept one.
    for g in gone:
        session.expire(g, ["children"])  # already moved: nothing to null out
        session.delete(g)
    session.flush()
    session.expire(keep)
    set_aliases(session, keep, [a.alias for a in keep.aliases] + names + moved_aliases)
    return keep


def create_unit(session: Session, name: str, abbreviation: str, unit_type) -> Unit:
    unit = Unit(name=name, abbreviation=abbreviation, unit_type=UnitType(unit_type))
    session.add(unit)
    session.flush()
    return unit


def update_unit(session: Session, unit_id: uuid.UUID, *, name: str, abbreviation: str, unit_type) -> Unit:
    unit = _get(session, Unit, unit_id)
    unit.name = name
    unit.abbreviation = abbreviation
    unit.unit_type = UnitType(unit_type)
    session.flush()
    return unit


def update_tag(
    session: Session,
    tag_id: uuid.UUID,
    *,
    name: str,
    description: str | None,
    parent_id: uuid.UUID | None,
) -> Tag:
    tag = _get(session, Tag, tag_id)
    _check_parent(session, Tag, tag_id, parent_id)
    if parent_id is not None and session.get(Tag, parent_id).category_id != tag.category_id:
        raise ValueError("A tag's parent must be in the same category")
    tag.name = name
    tag.description = description
    tag.parent_id = parent_id
    session.flush()
    return tag


# --- Catalog: reviving and restoring -----------------------------------------


def archived_ingredient_named(session: Session, name: str) -> Ingredient | None:
    """The archived ingredient with this name (ignoring case), if any."""
    return session.scalars(
        select(Ingredient).where(func.lower(Ingredient.name) == name.strip().lower(), Ingredient.is_archived.is_(True))
    ).first()


def archived_tag_named(session: Session, category_id: uuid.UUID, name: str) -> Tag | None:
    """The archived tag in this category with this name (ignoring case), if any."""
    return session.scalars(
        select(Tag).where(
            Tag.category_id == category_id,
            func.lower(Tag.name) == name.strip().lower(),
            Tag.is_archived.is_(True),
        )
    ).first()


def tag_for_name(session: Session, category_name: str, name: str) -> Tag:
    """The tag with this name (ignoring case) in the named category: an
    archived one is brought back, a missing one is created."""
    category = get_tag_category(session, category_name)
    if category is None:
        raise ValueError(f"Tag category {category_name!r} not found")
    name = name.strip()
    tag = session.scalars(
        select(Tag).where(Tag.category_id == category.id, func.lower(Tag.name) == name.lower())
    ).first()
    if tag is None:
        return create_tag(session, name, category.id)
    if tag.is_archived:
        tag.is_archived = False
        session.flush()
    return tag


def revive_ingredient(
    session: Session,
    ingredient: Ingredient,
    *,
    name: str,
    description: str | None,
    parent_id: uuid.UUID | None,
    aliases: Iterable[str],
) -> Ingredient:
    """Bring an archived ingredient back, as Create New does for its name.
    What was given fills in or replaces its fields; blank ones keep the old
    values, and the aliases are added to the ones it had."""
    session.flush()
    session.expire(ingredient, ["aliases"])
    ingredient.is_archived = False
    update_ingredient(
        session,
        ingredient.id,
        name=name,
        description=description or ingredient.description,
        parent_id=parent_id or ingredient.parent_id,
        aliases=[a.alias for a in ingredient.aliases] + list(aliases),
    )
    return ingredient


def revive_tag(
    session: Session, tag: Tag, *, name: str, description: str | None, parent_id: uuid.UUID | None
) -> Tag:
    """Like :func:`revive_ingredient`, for a tag."""
    tag.is_archived = False
    return update_tag(
        session,
        tag.id,
        name=name,
        description=description or tag.description,
        parent_id=parent_id or tag.parent_id,
    )


def _restore(session: Session, model, ids: Iterable[uuid.UUID]) -> int:
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        raise ValueError("Choose at least one item to restore")
    items = [_get(session, model, i) for i in wanted]
    for item in items:
        item.is_archived = False
    session.flush()
    return len(items)


def restore_ingredients(session: Session, ids: Iterable[uuid.UUID]) -> int:
    """Unarchive ingredients (not their archived parents). Returns how many."""
    return _restore(session, Ingredient, ids)


def restore_tags(session: Session, ids: Iterable[uuid.UUID]) -> int:
    """Unarchive tags (not their archived parents). Returns how many."""
    return _restore(session, Tag, ids)


# --- Catalog: deleting ------------------------------------------------------
#
# Deleting from a list tab only removes what nothing needs. An ingredient or
# tag still used by archived recipes (or with only archived children) is
# archived instead, so those recipes stay whole; anything an active recipe or
# an active child uses is refused. Units cannot be archived, so any use at
# all keeps them. Archiving only happens here, when asked: archiving a recipe
# leaves its ingredients and tags alone.

DELETE = "delete"
ARCHIVE = "archive"


def _removals(
    session: Session, model, uses, ids: Iterable[uuid.UUID] | None = None
) -> dict[uuid.UUID, str | None]:
    """What deleting each item would do: DELETE, ARCHIVE or None (in use).
    ``uses`` selects ``(item_id, recipe_is_archived)`` for every recipe use."""
    items = select(model.id)
    if ids is not None:
        items = items.where(model.id.in_(list(ids)))
    active: set[uuid.UUID] = set()
    archived: set[uuid.UUID] = set()
    for item_id, recipe_archived in session.execute(uses):
        (archived if recipe_archived else active).add(item_id)
    if hasattr(model, "parent_id"):
        children = select(model.parent_id, model.is_archived).where(model.parent_id.is_not(None))
        for parent_id, child_archived in session.execute(children):
            (archived if child_archived else active).add(parent_id)
    out: dict[uuid.UUID, str | None] = {}
    for item_id in session.scalars(items):
        if item_id in active:
            out[item_id] = None
        elif item_id in archived:
            out[item_id] = ARCHIVE if hasattr(model, "is_archived") else None
        else:
            out[item_id] = DELETE
    return out


def _option_uses(column):
    return (
        select(column, Recipe.is_archived)
        .join(ConfigurationIngredientPosition, ConfigurationIngredientPosition.id == ConfigurationIngredientOption.position_id)
        .join(RecipeConfiguration, RecipeConfiguration.id == ConfigurationIngredientPosition.configuration_id)
        .join(Recipe, Recipe.id == RecipeConfiguration.recipe_id)
        .where(column.is_not(None))
        .distinct()
    )


def ingredient_removals(session: Session, ids: Iterable[uuid.UUID] | None = None) -> dict[uuid.UUID, str | None]:
    return _removals(session, Ingredient, _option_uses(ConfigurationIngredientOption.ingredient_id), ids)


def unit_removals(session: Session, ids: Iterable[uuid.UUID] | None = None) -> dict[uuid.UUID, str | None]:
    return _removals(session, Unit, _option_uses(ConfigurationIngredientOption.unit_id), ids)


def tag_removals(session: Session, ids: Iterable[uuid.UUID] | None = None) -> dict[uuid.UUID, str | None]:
    uses = (
        select(recipe_tag.c.tag_id, Recipe.is_archived)
        .join(Recipe, Recipe.id == recipe_tag.c.recipe_id)
        .distinct()
    )
    return _removals(session, Tag, uses, ids)


def _delete_items(session: Session, model, removals, ids: Iterable[uuid.UUID]) -> dict[str, int]:
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        raise ValueError("Choose at least one item to delete")
    items = [_get(session, model, i) for i in wanted]
    plan = removals(session, wanted)
    in_use = [item.name for item in items if plan[item.id] is None]
    if in_use:
        raise ValueError(f"Still in use, so nothing was deleted: {', '.join(sorted(in_use, key=str.lower))}")
    # An item with any child is never deleted (an active child refuses it, an
    # archived one archives it), so the deletions below have no children.
    done = {DELETE: 0, ARCHIVE: 0}
    for item in items:
        if plan[item.id] == ARCHIVE:
            item.is_archived = True
        else:
            if hasattr(model, "children"):
                session.expire(item, ["children"])  # none: nothing to null out
            session.delete(item)
        done[plan[item.id]] += 1
    session.flush()
    return {"deleted": done[DELETE], "archived": done[ARCHIVE]}


def delete_ingredients(session: Session, ids: Iterable[uuid.UUID]) -> dict[str, int]:
    """Delete unused ingredients (with their aliases) and archive those only
    archived recipes or archived children use. Refuses the whole batch, and
    changes nothing, if any of them is still in active use."""
    return _delete_items(session, Ingredient, ingredient_removals, ids)


def delete_units(session: Session, ids: Iterable[uuid.UUID]) -> dict[str, int]:
    """Delete units no recipe uses, archived ones included; all or nothing."""
    return _delete_items(session, Unit, unit_removals, ids)


def delete_tags(session: Session, ids: Iterable[uuid.UUID]) -> dict[str, int]:
    """Like ``delete_ingredients``, for tags (seasons, categories, equipment)."""
    return _delete_items(session, Tag, tag_removals, ids)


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


def get_asset(session: Session, asset_id: uuid.UUID) -> RecipeAsset:
    return _get(session, RecipeAsset, asset_id)


def list_orphan_assets(session: Session) -> list[RecipeAsset]:
    """Assets not attached to (or the source or image of) any recipe, oldest first.

    Intended for an administrative cleanup process; nothing is deleted here.
    """
    referenced = exists().where(or_(Recipe.source_id == RecipeAsset.id, Recipe.image_id == RecipeAsset.id))
    return list(
        session.scalars(
            select(RecipeAsset)
            .where(RecipeAsset.recipe_id.is_(None), ~referenced)
            .order_by(RecipeAsset.created_at, RecipeAsset.id)
        )
    )


#: ``source_type`` of files added in the web interface. The importer has not read them.
UPLOAD_SOURCE_TYPE = "attachment"


def asset_with_checksum(session: Session, checksum: str) -> RecipeAsset | None:
    return session.scalars(
        select(RecipeAsset).where(RecipeAsset.checksum == checksum).order_by(RecipeAsset.created_at).limit(1)
    ).first()


def find_assets(
    session: Session, query: str = "", *, unattached: bool = False, limit: int | None = None
) -> list[RecipeAsset]:
    """Stored files whose name contains ``query``, newest first; with
    ``unattached``, only those not attached to a recipe."""
    stmt = select(RecipeAsset).order_by(RecipeAsset.created_at.desc(), RecipeAsset.id)
    if query.strip():
        pattern = f"%{_escape_like(query.strip())}%"
        stmt = stmt.where(
            or_(RecipeAsset.original_filename.ilike(pattern), RecipeAsset.description.ilike(pattern))
        )
    if unattached:
        stmt = stmt.where(RecipeAsset.recipe_id.is_(None))
    return list(session.scalars(stmt.limit(limit)))


@dataclass
class AssetReference:
    """One use of a file by a recipe."""

    recipe_id: uuid.UUID
    recipe: str
    is_archived: bool
    #: "attachment" (in the recipe's file list), "origin" or "image" (its chosen display image).
    role: str


def asset_references(
    session: Session, asset_ids: Iterable[uuid.UUID] | None = None
) -> dict[uuid.UUID, list[AssetReference]]:
    """Every use of each file, by recipe name. Files nothing uses are left out."""
    ids = None if asset_ids is None else list(asset_ids)
    attached = select(RecipeAsset.id, Recipe.id, Recipe.name, Recipe.is_archived).join(
        Recipe, Recipe.id == RecipeAsset.recipe_id
    )
    if ids is not None:
        attached = attached.where(RecipeAsset.id.in_(ids))
    queries = [("attachment", attached)]
    for role, column in (("origin", Recipe.source_id), ("image", Recipe.image_id)):
        stmt = select(column, Recipe.id, Recipe.name, Recipe.is_archived).where(column.is_not(None))
        queries.append((role, stmt if ids is None else stmt.where(column.in_(ids))))
    out: dict[uuid.UUID, list[AssetReference]] = {}
    for role, stmt in queries:
        for asset_id, recipe_id, name, archived in session.execute(stmt):
            out.setdefault(asset_id, []).append(AssetReference(recipe_id, name, archived, role))
    for refs in out.values():
        refs.sort(key=lambda r: (r.recipe.lower(), str(r.recipe_id)))  # stable: roles keep their order
    return out


def detach_asset(session: Session, recipe_id: uuid.UUID, asset_id: uuid.UUID) -> None:
    """Remove a file from a recipe in every role. The file itself is kept."""
    recipe = _get(session, Recipe, recipe_id)
    asset = _get(session, RecipeAsset, asset_id)
    if recipe_id != asset.recipe_id and asset_id not in (recipe.source_id, recipe.image_id):
        raise NotFound("That file doesn't belong to this recipe")
    if asset.recipe_id == recipe_id:
        asset.recipe_id = None
    if recipe.source_id == asset_id:
        recipe.source_id = None
    if recipe.image_id == asset_id:
        recipe.image_id = None
    session.flush()


def delete_assets(session: Session, ids: Iterable[uuid.UUID]) -> list[tuple[str, str | None]]:
    """Delete the records of files no recipe uses, archived recipes included; all
    or nothing. Returns ``(object_key, checksum)`` of each: the caller deletes the
    stored files, after committing."""
    wanted = list(dict.fromkeys(ids))
    # Locking the rows keeps a recipe from linking one between the check and the delete.
    assets = list(session.scalars(
        select(RecipeAsset).where(RecipeAsset.id.in_(wanted)).order_by(RecipeAsset.id).with_for_update()
    ))
    if len(assets) != len(wanted):
        raise NotFound("One of those files no longer exists")
    used = asset_references(session, wanted)
    in_use = [a.original_filename or a.object_key for a in assets if a.id in used]
    if in_use:
        raise ValueError(f"Still in use, so nothing was deleted: {', '.join(sorted(in_use, key=str.lower))}")
    removed = [(a.object_key, a.checksum) for a in assets]
    for asset in assets:
        session.delete(asset)
    session.flush()
    return removed
