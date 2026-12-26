"""FastAPI app: the JSON API under ``/api`` plus the web interface at ``/``.

Every data route requires a session cookie (see :mod:`recipes.api.auth`);
with ``auth.public_view`` only the ones that change something do.
The static files are public: they hold no data.

Run with ``recipes-server`` (see :mod:`recipes.server`). In development,
``uv run uvicorn recipes.api.app:app --reload`` also works: settings then come
from ``./recipes.toml``.
"""

import mimetypes
import re
import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

import anyio.to_thread
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from recipes import config
from recipes.storage import files, make_session_factory, repository

from . import auth
from .proxy import ProxyGuard
from .static import BuiltFiles
from .schemas import (
    ConfigurationIn,
    FileOut,
    IngredientDetailOut,
    IngredientIn,
    IngredientOut,
    InstructionsIn,
    LineIn,
    DeleteIn,
    DeleteOut,
    MergeIn,
    RestoreOut,
    NewConfigurationIn,
    NewRecipeIn,
    NewTagIn,
    OptionIn,
    RecipeDetail,
    RecipePatch,
    RecipeSummary,
    SearchResults,
    TagCategoryOut,
    TagDetailOut,
    TagIn,
    TagOut,
    UnitDetailOut,
    UnitIn,
    UnitOut,
    UploadOut,
)

#: The built web interface (frontend/build.mjs writes it).
STATIC_DIR = Path(__file__).parent / "static" / "build"



@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Sync route handlers, and StaticFiles/FileResponse disk reads, all run on
    # AnyIO's default thread pool (40 threads unless told otherwise). On a small
    # machine more threads buy no speed, only memory: use server.threads.
    anyio.to_thread.current_default_thread_limiter().total_tokens = config.get().server.threads
    yield


# Decided at import: recipes-server configures the settings before it imports
# this module. Anything else (tests, `uvicorn recipes.api.app:app`) gets no docs.
_docs = config.is_configured() and config.get().server.api_docs

app = FastAPI(
    title="Recipe Book",
    lifespan=lifespan,
    openapi_url="/openapi.json" if _docs else None,
    docs_url="/docs" if _docs else None,
    redoc_url=None,
)
# Decided at import too: with server.proxy_secret set, only the Worker gets in.
if config.is_configured() and config.get().server.proxy_secret:
    app.add_middleware(ProxyGuard, secret=config.get().server.proxy_secret)


@cache
def _session_factory() -> sessionmaker[Session]:
    return make_session_factory()


def get_session() -> Iterator[Session]:
    with _session_factory()() as session:
        yield session


# A request keeps its connection until its response is sent, and sending it needs a
# worker thread. Were more requests let in than the pool has connections, the next one
# would hold a thread (by default the only one) while it waits for a connection that
# can't come back without that thread: every request hangs until the pool times out.
# Past this limit requests wait without a thread. Decided at import, like _docs.
_db = config.get().database if config.is_configured() else config.DatabaseSettings()
SessionDep = Annotated[Session, Depends(get_session, max_concurrency=_db.pool_size + _db.max_overflow)]
IdList = Annotated[list[uuid.UUID], Query()]

api = APIRouter(prefix="/api", dependencies=[Depends(auth.require_auth)])


def _time_range(raw: str) -> tuple[int | None, int | None]:
    low, sep, high = raw.partition("-")
    try:
        if not sep or not (low or high):
            raise ValueError
        bounds = (int(low) if low else None, int(high) if high else None)
        if any(b is not None and b < 0 for b in bounds):
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=422, detail=f"time: expected minutes as low-high, low- or -high, got {raw!r}") from None
    return bounds


@api.get("/recipes", response_model=SearchResults)
def search_recipes(
    session: SessionDep,
    q: str | None = None,
    tag: IdList = [],
    ingredient: IdList = [],
    exclude_ingredient: IdList = [],
    optional_ingredient: IdList = [],
    min_optional: Annotated[int, Query(ge=0)] = 1,
    max_minutes: Annotated[int | None, Query(ge=0)] = None,
    time: Annotated[list[str], Query()] = [],
    unit: IdList = [],
    sort: Literal["name", "category"] | None = None,
    desc: bool = False,
    seed: Annotated[str | None, Query(max_length=64)] = None,
    archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Recipes matching every filter, sorted by ``sort`` (``desc`` reverses it).
    Without ``sort``, ``seed`` gives a random order that stays the same for
    that seed, so pages don't overlap.

    ``time`` is a total-time range in minutes, ``low-high``, ``low-`` or
    ``-high``; a recipe matches if it falls in any of them. ``archived``
    searches the archived recipes instead of the active ones."""
    criteria = repository.SearchCriteria(
        query=q,
        tag_ids=tag,
        required_ingredients=ingredient,
        rejected_ingredients=exclude_ingredient,
        optional_ingredients=optional_ingredient,
        min_optional=min_optional,
        max_total_minutes=max_minutes,
        time_ranges=[_time_range(t) for t in time],
        unit_ids=unit,
        archived_only=archived,
    )
    recipes = repository.search_recipes(session, criteria, sort=sort, descending=desc, seed=seed, limit=limit, offset=offset)
    total = repository.count_recipes(session, criteria)
    thumbs = repository.recipe_thumbnails(session, (r.id for r in recipes))
    return SearchResults(total=total, items=[RecipeSummary.of(r, thumbs.get(r.id)) for r in recipes])


@api.get("/recipes/{recipe_id}", response_model=RecipeDetail)
def get_recipe(session: SessionDep, recipe_id: uuid.UUID):
    try:
        recipe = repository.get_recipe(session, recipe_id)
    except repository.NotFound:
        raise HTTPException(status_code=404, detail="Recipe not found") from None
    thumbs = repository.recipe_thumbnails(session, [recipe.id])
    return RecipeDetail.of(recipe, thumbs.get(recipe.id))


# --- Editing ------------------------------------------------------------------
# Every write commits and answers with the whole recipe as it now stands.


def _detail(session: Session, recipe_id: uuid.UUID) -> RecipeDetail:
    # A commit doesn't expire what the session has loaded (make_session_factory), so a
    # recipe read before the change would still show its old files.
    session.expire_all()
    recipe = repository.get_recipe(session, recipe_id)
    thumbs = repository.recipe_thumbnails(session, [recipe.id])
    return RecipeDetail.of(recipe, thumbs.get(recipe.id))


#: Unique indexes a person can run into by typing a name that is taken.
_DUPLICATE_MESSAGES = {
    "uq_ingredient_name_lower": "Another ingredient already has that name",
    "uq_ingredient_alias_alias_lower": "One of those names is already an alias of another ingredient",
    "uq_unit_name": "Another unit already has that name",
    "uq_unit_abbreviation": "Another unit already uses that abbreviation",
    "uq_tag_category_id_name_lower": "That name is already taken in this list",
    "uq_recipe_asset_object_key": "The same file was just uploaded; try again",
}


def _integrity_message(exc: IntegrityError) -> str:
    diag = getattr(exc.orig, "diag", None)
    friendly = _DUPLICATE_MESSAGES.get(getattr(diag, "constraint_name", None) or "")
    if friendly:
        return friendly
    message = getattr(diag, "message_primary", None)
    return f"The change was rejected: {message}" if message else "The change was rejected by the database"


def _write(session: Session, recipe_id: uuid.UUID, change) -> RecipeDetail:
    """Run ``change()``, check every constraint, commit, and return the recipe."""
    try:
        change()
        repository.check_constraints(session)
        session.commit()
    except repository.NotFound as exc:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=_integrity_message(exc)) from None
    return _detail(session, recipe_id)


def _recipe(session: Session, recipe_id: uuid.UUID):
    try:
        return repository.get_recipe(session, recipe_id)
    except repository.NotFound:
        raise HTTPException(status_code=404, detail="Recipe not found") from None


def _configuration(session: Session, recipe_id: uuid.UUID, config_id: uuid.UUID):
    _recipe(session, recipe_id)
    try:
        config = repository.get_configuration(session, config_id)
    except repository.NotFound:
        config = None
    if config is None or config.recipe_id != recipe_id:
        raise HTTPException(status_code=404, detail="Configuration not found")
    return config


def _option_spec(session: Session, o: OptionIn, is_default: bool) -> repository.OptionSpec:
    ingredient_id = o.ingredient_id or repository.ingredient_for_name(session, o.ingredient_name).id
    return repository.OptionSpec(
        ingredient_id=ingredient_id,
        quantity=o.quantity,
        unit_id=o.unit_id,
        preparation=o.preparation,
        is_default=is_default,
        notes=o.notes,
    )


def _position_specs(session: Session, lines: list[LineIn]) -> list[repository.PositionSpec]:
    return [
        repository.PositionSpec(
            options=[_option_spec(session, line.option, True)]
            + [_option_spec(session, s, False) for s in line.substitutions],
            notes=line.line_notes,
        )
        for line in lines
    ]


def _copied_positions(config) -> list[repository.PositionSpec]:
    return [
        repository.PositionSpec(
            options=[
                repository.OptionSpec(
                    ingredient_id=o.ingredient_id,
                    quantity=o.quantity,
                    unit_id=o.unit_id,
                    preparation=o.preparation,
                    is_default=o.is_default,
                    notes=o.notes,
                )
                for o in p.options
            ],
            notes=p.notes,
        )
        for p in config.positions
    ]


#: The empty configuration a new recipe starts with, so it always has a default.
NEW_RECIPE_CONFIGURATION = "Original"


@api.post("/recipes", response_model=RecipeDetail, status_code=201)
def create_recipe(session: SessionDep, body: NewRecipeIn):
    spec = repository.RecipeSpec(name=body.name, configurations=[repository.ConfigurationSpec(NEW_RECIPE_CONFIGURATION)])
    try:
        recipe = repository.create_recipe(session, spec)
        repository.check_constraints(session)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=_integrity_message(exc)) from None
    return _detail(session, recipe.id)


@api.patch("/recipes/{recipe_id}", response_model=RecipeDetail)
def edit_recipe(session: SessionDep, recipe_id: uuid.UUID, body: RecipePatch):
    for asset_id, is_image in ((body.source_id, False), (body.image_id, True)):
        if asset_id is not None:
            _check_linkable(session, asset_id, is_image)
    recipe = _recipe(session, recipe_id)
    fields = {k: getattr(body, k) for k in body.model_fields_set if k not in ("tag_ids", "new_tags", "is_archived")}
    default_id = fields.get("default_configuration_id")
    if default_id is not None and default_id not in {c.id for c in recipe.configurations}:
        raise HTTPException(status_code=422, detail="The default configuration must belong to this recipe")

    def change():
        if fields:
            repository.update_recipe(session, recipe_id, **fields)
        if body.tag_ids is not None:
            new = [repository.tag_for_name(session, t.category, t.name).id for t in body.new_tags or ()]
            repository.set_recipe_tags(session, recipe_id, [*body.tag_ids, *new])
        if body.is_archived is not None and body.is_archived != recipe.is_archived:
            if body.is_archived:
                repository.archive_recipe(session, recipe_id)
            else:
                repository.unarchive_recipe(session, recipe_id)

    return _write(session, recipe_id, change)


@api.put("/recipes/{recipe_id}/instructions", response_model=RecipeDetail)
def edit_instructions(session: SessionDep, recipe_id: uuid.UUID, body: InstructionsIn):
    _recipe(session, recipe_id)
    return _write(session, recipe_id, lambda: repository.set_instructions(session, recipe_id, body.instructions))


@api.put("/recipes/{recipe_id}/configurations/{config_id}", response_model=RecipeDetail)
def edit_configuration(session: SessionDep, recipe_id: uuid.UUID, config_id: uuid.UUID, body: ConfigurationIn):
    _configuration(session, recipe_id, config_id)

    def change():
        positions = None if body.ingredients is None else _position_specs(session, body.ingredients)
        repository.update_configuration(
            session,
            config_id,
            name=body.name,
            description=body.description,
            servings=body.servings,
            positions=positions,
        )
        if body.make_default:
            repository.update_recipe(session, recipe_id, default_configuration_id=config_id)

    return _write(session, recipe_id, change)


@api.post("/recipes/{recipe_id}/configurations", response_model=RecipeDetail, status_code=201)
def add_configuration(session: SessionDep, recipe_id: uuid.UUID, body: NewConfigurationIn):
    _recipe(session, recipe_id)
    source = _configuration(session, recipe_id, body.copy_from) if body.copy_from else None

    def change():
        if body.ingredients is not None:
            positions = _position_specs(session, body.ingredients)
        else:
            positions = _copied_positions(source) if source else []
        spec = repository.ConfigurationSpec(
            name=body.name, description=body.description, servings=body.servings, positions=positions
        )
        recipe = repository.get_recipe(session, recipe_id)
        repository.add_configuration(
            session, recipe_id, spec, make_default=body.make_default or recipe.default_configuration_id is None
        )

    return _write(session, recipe_id, change)


@api.delete("/recipes/{recipe_id}/configurations/{config_id}", response_model=RecipeDetail)
def remove_configuration(session: SessionDep, recipe_id: uuid.UUID, config_id: uuid.UUID):
    config = _configuration(session, recipe_id, config_id)
    if len(config.recipe.configurations) < 2:
        raise HTTPException(status_code=409, detail="A recipe needs at least one configuration")
    return _write(session, recipe_id, lambda: repository.delete_configuration(session, config_id))


@api.get("/units", response_model=list[UnitOut])
def list_units(session: SessionDep):
    return [UnitOut.of(u) for u in repository.list_units(session)]


@api.get("/tags", response_model=list[TagCategoryOut])
def list_tags(session: SessionDep, include_archived: bool = False):
    """Every tag by category. Archived tags only with ``include_archived``
    (each says ``is_archived``), for naming them in an archived search."""
    tags = repository.list_tags(session, include_archived=include_archived)
    return [
        TagCategoryOut(
            name=c.name,
            description=c.description,
            tags=[TagOut.of(t) for t in tags if t.category_id == c.id],
        )
        for c in repository.list_tag_categories(session)
    ]


@api.get("/ingredients", response_model=list[IngredientOut])
def find_ingredients(
    session: SessionDep,
    q: str | None = None,
    id: IdList = [],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Autocomplete by name or alias (``q``), or look ingredients up by ``id``."""
    if id:
        return [IngredientOut.of(i) for i in repository.get_ingredients(session, id)]
    return [IngredientOut.of(i, alias) for i, alias in repository.search_ingredients(session, q or "", limit=limit)]


# --- Catalog: the list tabs ---------------------------------------------------
# Every write commits and answers with the item as it now stands.

manage = APIRouter(prefix="/manage")


def _commit(session: Session, change):
    """Run ``change()``, commit, and return its result; bad input becomes a 422."""
    try:
        result = change()
        session.flush()
        session.commit()
    except repository.NotFound as exc:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=_integrity_message(exc)) from None
    return result


def _ingredient_out(session: Session, ingredient_id: uuid.UUID) -> IngredientDetailOut:
    ingredient = repository.get_ingredients(session, [ingredient_id])[0]
    return IngredientDetailOut.of(
        ingredient,
        repository.ingredient_recipe_counts(session, archived=ingredient.is_archived),
        repository.ingredient_removals(session, [ingredient_id]),
    )


@manage.get("/ingredients", response_model=list[IngredientDetailOut])
def manage_ingredients(session: SessionDep, archived: bool = False):
    """The active ingredients, or with ``archived`` the archived ones; their
    ``recipe_count`` then counts archived recipes."""
    counts = repository.ingredient_recipe_counts(session, archived=archived)
    removals = repository.ingredient_removals(session)
    return [IngredientDetailOut.of(i, counts, removals) for i in repository.list_ingredients(session, archived=archived)]


@manage.post("/ingredients", response_model=IngredientDetailOut, status_code=201)
def create_ingredient(session: SessionDep, body: IngredientIn, response: Response):
    """Create an ingredient, or bring back the archived one with that name
    (200, ``revived``)."""
    archived = repository.archived_ingredient_named(session, body.name)
    if archived is not None:
        archived_id = archived.id
        _commit(
            session,
            lambda: repository.revive_ingredient(
                session,
                archived,
                name=body.name,
                description=body.description,
                parent_id=body.parent_id,
                aliases=body.aliases,
            ),
        )
        response.status_code = 200
        return _ingredient_out(session, archived_id).model_copy(update={"revived": True})

    def change():
        ingredient = repository.create_ingredient(session, body.name)
        # The update checks the parent and sets the aliases.
        repository.update_ingredient(
            session,
            ingredient.id,
            name=body.name,
            description=body.description,
            parent_id=body.parent_id,
            aliases=body.aliases,
        )
        return ingredient.id

    return _ingredient_out(session, _commit(session, change))


@manage.patch("/ingredients/{ingredient_id}", response_model=IngredientDetailOut)
def edit_ingredient(session: SessionDep, ingredient_id: uuid.UUID, body: IngredientIn):
    _commit(
        session,
        lambda: repository.update_ingredient(
            session,
            ingredient_id,
            name=body.name,
            description=body.description,
            parent_id=body.parent_id,
            aliases=body.aliases,
        ),
    )
    return _ingredient_out(session, ingredient_id)


@manage.post("/ingredients/merge", response_model=IngredientDetailOut)
def merge_ingredients(session: SessionDep, body: MergeIn):
    _commit(session, lambda: repository.merge_ingredients(session, body.keep_id, body.merge_ids))
    return _ingredient_out(session, body.keep_id)


@manage.post("/ingredients/restore", response_model=RestoreOut)
def restore_ingredients(session: SessionDep, body: DeleteIn):
    """Unarchive ingredients."""
    return RestoreOut(restored=_commit(session, lambda: repository.restore_ingredients(session, body.ids)))


@manage.post("/ingredients/delete", response_model=DeleteOut)
def delete_ingredients(session: SessionDep, body: DeleteIn):
    """Delete unused ingredients; archive those only archived recipes use. All or nothing."""
    return _commit(session, lambda: repository.delete_ingredients(session, body.ids))


def _unit_out(session: Session, unit) -> UnitDetailOut:
    count = repository.unit_recipe_counts(session).get(unit.id, 0)
    removal = repository.unit_removals(session, [unit.id]).get(unit.id)
    return UnitDetailOut(**UnitOut.of(unit).model_dump(), recipe_count=count, removal=removal)


@manage.get("/units", response_model=list[UnitDetailOut])
def manage_units(session: SessionDep):
    counts = repository.unit_recipe_counts(session)
    removals = repository.unit_removals(session)
    return [
        UnitDetailOut(**UnitOut.of(u).model_dump(), recipe_count=counts.get(u.id, 0), removal=removals.get(u.id))
        for u in repository.list_units(session)
    ]


@manage.post("/units", response_model=UnitDetailOut, status_code=201)
def create_unit(session: SessionDep, body: UnitIn):
    unit = _commit(session, lambda: repository.create_unit(session, body.name, body.abbreviation, body.unit_type))
    return _unit_out(session, unit)


@manage.patch("/units/{unit_id}", response_model=UnitDetailOut)
def edit_unit(session: SessionDep, unit_id: uuid.UUID, body: UnitIn):
    unit = _commit(
        session,
        lambda: repository.update_unit(
            session, unit_id, name=body.name, abbreviation=body.abbreviation, unit_type=body.unit_type
        ),
    )
    return _unit_out(session, unit)


@manage.post("/units/delete", response_model=DeleteOut)
def delete_units(session: SessionDep, body: DeleteIn):
    """Delete units no recipe uses, archived recipes included. All or nothing."""
    return _commit(session, lambda: repository.delete_units(session, body.ids))


def _category(session: Session, name: str):
    category = repository.get_tag_category(session, name)
    if category is None:
        raise HTTPException(status_code=404, detail=f"Tag category {name!r} not found")
    return category


def _tag_out(session: Session, tag) -> TagDetailOut:
    return TagDetailOut.of_counted(
        tag, repository.tag_recipe_counts(session, archived=tag.is_archived), repository.tag_removals(session, [tag.id])
    )


@manage.get("/tags", response_model=list[TagDetailOut])
def manage_tags(session: SessionDep, category: str, archived: bool = False):
    """One category's active tags, or with ``archived`` its archived ones."""
    category_id = _category(session, category).id
    counts = repository.tag_recipe_counts(session, archived=archived)
    removals = repository.tag_removals(session)
    return [
        TagDetailOut.of_counted(t, counts, removals)
        for t in repository.list_tags(session, archived_only=archived)
        if t.category_id == category_id
    ]


@manage.post("/tags", response_model=TagDetailOut, status_code=201)
def create_tag(session: SessionDep, body: NewTagIn, response: Response):
    """Create a tag, or bring back the archived one with that name in the
    category (200, ``revived``)."""
    category = _category(session, body.category)
    archived = repository.archived_tag_named(session, category.id, body.name)
    if archived is not None:
        tag = _commit(
            session,
            lambda: repository.revive_tag(
                session, archived, name=body.name, description=body.description, parent_id=body.parent_id
            ),
        )
        response.status_code = 200
        return _tag_out(session, tag).model_copy(update={"revived": True})

    def change():
        tag = repository.create_tag(session, body.name, category.id, description=body.description)
        if body.parent_id is not None:
            repository.update_tag(
                session, tag.id, name=tag.name, description=tag.description, parent_id=body.parent_id
            )
        return tag

    return _tag_out(session, _commit(session, change))


@manage.patch("/tags/{tag_id}", response_model=TagDetailOut)
def edit_tag(session: SessionDep, tag_id: uuid.UUID, body: TagIn):
    tag = _commit(
        session,
        lambda: repository.update_tag(
            session, tag_id, name=body.name, description=body.description, parent_id=body.parent_id
        ),
    )
    return _tag_out(session, tag)


@manage.post("/tags/restore", response_model=RestoreOut)
def restore_tags(session: SessionDep, body: DeleteIn):
    """Unarchive tags."""
    return RestoreOut(restored=_commit(session, lambda: repository.restore_tags(session, body.ids)))


@manage.post("/tags/delete", response_model=DeleteOut)
def delete_tags(session: SessionDep, body: DeleteIn):
    """Delete unused tags; archive those only archived recipes use. All or nothing."""
    return _commit(session, lambda: repository.delete_tags(session, body.ids))


api.include_router(manage)


def _asset_file(session: Session, asset_id: uuid.UUID):
    try:
        asset = repository.get_asset(session, asset_id)
    except repository.NotFound:
        raise HTTPException(status_code=404, detail="File not found") from None
    root = files.asset_dir().resolve()
    path = (root / asset.object_key).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return asset, path


#: Stored files never change (their names are their checksums), so browsers may
#: keep them; "private": they sit behind the login, so shared caches must not.
ASSET_CACHE = "private, max-age=2592000"


def _check_linkable(session: Session, asset_id: uuid.UUID, as_image: bool) -> None:
    try:
        asset = repository.get_asset(session, asset_id)
    except repository.NotFound:
        raise HTTPException(status_code=422, detail="That file no longer exists") from None
    if as_image and asset.content_type not in files.DISPLAY_TYPES:
        raise HTTPException(status_code=422, detail="The display image must be a picture browsers can show")


def _not_modified(request: Request, etag: str | None) -> bool:
    if etag is None:
        return False
    wanted = request.headers.get("if-none-match", "")
    return any(tag.strip().removeprefix("W/") in (etag, "*") for tag in wanted.split(","))


@api.get("/assets/{asset_id}")
def get_asset(request: Request, session: SessionDep, asset_id: uuid.UUID):
    asset, path = _asset_file(session, asset_id)
    etag = f'"{asset.checksum}"' if asset.checksum else None
    headers = {"Cache-Control": ASSET_CACHE, "X-Content-Type-Options": "nosniff"}
    if etag:
        headers["ETag"] = etag
    if _not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    media_type = asset.content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    # Only types a browser can't run as a page open in the tab; the rest download.
    inline = media_type.startswith("image/") and media_type != "image/svg+xml" or media_type == "application/pdf"
    return FileResponse(
        path,
        media_type=media_type,
        filename=asset.original_filename or path.name,
        content_disposition_type="inline" if inline else "attachment",
        headers=headers,
    )


@api.get("/assets/{asset_id}/thumbnail")
def get_asset_thumbnail(request: Request, session: SessionDep, asset_id: uuid.UUID):
    """The small WebP copy of a photo (see ``recipes thumbnails``), or the photo
    itself when no copy has been made."""
    try:
        asset = repository.get_asset(session, asset_id)
    except repository.NotFound:
        raise HTTPException(status_code=404, detail="File not found") from None
    thumb = files.thumbnail_path(asset.checksum)
    if thumb is None:
        return get_asset(request, session, asset_id)
    etag = f'"{asset.checksum}-thumb"'
    headers = {"Cache-Control": ASSET_CACHE, "X-Content-Type-Options": "nosniff", "ETag": etag}
    if _not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    return FileResponse(thumb, media_type="image/webp", headers=headers, content_disposition_type="inline")


# --- Files: uploading, linking, removing ----------------------------------------------

#: The largest upload. The Worker has the same limit (worker/src/limits.ts).
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_THUMBNAIL_BYTES = 200 * 1024
#: Keeps "store this file" and "delete that file" apart when they are the same file.
_file_lock = threading.Lock()


def _clean_filename(raw: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", re.split(r"[/\\]", raw)[-1]).strip()
    if len(name) > 200:  # keep the extension
        stem, dot, ext = name.rpartition(".")
        name = f"{stem[:180]}.{ext}" if dot and len(ext) <= 10 else name[:200]
    return name or "file"


async def _receive(request: Request, write, limit: int, message: str) -> None:
    """Pass the request body to ``write`` in pieces; 413 past ``limit`` bytes."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail=message)
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(status_code=413, detail=message)
        if chunk:
            write(chunk)


def _file_out(session: Session, asset) -> FileOut:
    return FileOut.of(asset, repository.asset_references(session, [asset.id]).get(asset.id, []))


def _keep_upload(session: Session, recipe_id: uuid.UUID, upload: files.Upload, filename: str) -> UploadOut:
    def change():
        asset = repository.asset_with_checksum(session, upload.sha256)
        # Storing it again under its old key also brings back a file that went missing.
        stored = upload.store(filename, key=asset.object_key if asset else None)
        if asset is None:
            asset = repository.register_asset(
                session,
                stored.key,
                original_filename=filename,
                content_type=stored.content_type,
                file_size_bytes=stored.size,
                checksum=stored.sha256,
                source_type=repository.UPLOAD_SOURCE_TYPE,
            )
        if asset.recipe_id is None:
            repository.attach_asset(session, asset.id, recipe_id)
        return asset

    with _file_lock:
        asset = _commit(session, change)
    return UploadOut(
        file=_file_out(session, asset),
        attached=asset.recipe_id == recipe_id,
        recipe=_detail(session, recipe_id),
    )


@api.post("/recipes/{recipe_id}/attachments", response_model=UploadOut, status_code=201)
async def upload_attachment(
    request: Request, session: SessionDep, recipe_id: uuid.UUID, filename: Annotated[str, Query(max_length=1000)]
):
    """Store the request body (the file itself) and attach it to the recipe."""

    def check_recipe():
        _recipe(session, recipe_id)
        session.rollback()  # don't hold a connection while the file arrives

    await run_in_threadpool(check_recipe)
    upload = files.Upload()
    try:
        await _receive(request, upload.write, MAX_UPLOAD_BYTES, "The file is larger than 25 MB")
        if upload.size == 0:
            raise HTTPException(status_code=422, detail="The file is empty")
        return await run_in_threadpool(_keep_upload, session, recipe_id, upload, _clean_filename(filename))
    finally:
        upload.discard()


@api.put("/recipes/{recipe_id}/attachments/{asset_id}", response_model=RecipeDetail)
def attach_file(session: SessionDep, recipe_id: uuid.UUID, asset_id: uuid.UUID):
    """Attach a stored file that belongs to no recipe yet."""
    _recipe(session, recipe_id)

    def change():
        asset = repository.get_asset(session, asset_id)
        if asset.recipe_id not in (None, recipe_id):
            raise ValueError("That file is attached to another recipe; it can still be this one's origin or display image")
        repository.attach_asset(session, asset_id, recipe_id)

    return _write(session, recipe_id, change)


@api.delete("/recipes/{recipe_id}/attachments/{asset_id}", response_model=RecipeDetail)
def remove_file(session: SessionDep, recipe_id: uuid.UUID, asset_id: uuid.UUID):
    """Remove a file from the recipe in every role. The file stays stored."""
    return _write(session, recipe_id, lambda: repository.detach_asset(session, recipe_id, asset_id))


@api.put("/assets/{asset_id}/thumbnail", status_code=204)
async def put_thumbnail(request: Request, session: SessionDep, asset_id: uuid.UUID) -> None:
    """Keep the small WebP copy the browser made of a photo it uploaded. An
    existing one stays: browsers have it cached under the photo's checksum."""
    data = bytearray()
    await _receive(request, data.extend, MAX_THUMBNAIL_BYTES, "The thumbnail is too large")

    def save():
        asset, _ = _asset_file(session, asset_id)
        if asset.content_type not in files.DISPLAY_TYPES or not asset.checksum:
            raise HTTPException(status_code=422, detail="Only pictures have thumbnails")
        if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise HTTPException(status_code=422, detail="The thumbnail must be a WebP image")
        if files.thumbnail_path(asset.checksum) is None:
            files.save_thumbnail(asset.checksum, bytes(data))

    await run_in_threadpool(save)


def _files_out(session: Session, assets) -> list[FileOut]:
    references = repository.asset_references(session)
    return [FileOut.of(a, references.get(a.id, [])) for a in assets]


@api.get("/assets", response_model=list[FileOut])
def find_files(
    session: SessionDep,
    q: str = "",
    unattached: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Stored files by name, newest first, to link to a recipe."""
    return _files_out(session, repository.find_assets(session, q, unattached=unattached, limit=limit))


@api.get("/manage/files", response_model=list[FileOut])
def manage_files(session: SessionDep):
    return _files_out(session, repository.find_assets(session))


@api.post("/manage/files/delete", response_model=DeleteOut)
def delete_files(session: SessionDep, body: DeleteIn):
    """Delete files no recipe uses, from the database and from storage; all or nothing."""
    with _file_lock:
        removed = _commit(session, lambda: repository.delete_assets(session, body.ids))
        for key, checksum in removed:
            files.delete_object(key)
            if checksum and repository.asset_with_checksum(session, checksum) is None:
                files.delete_object(files.thumbnail_key(checksum))
    return DeleteOut(deleted=len(removed), archived=0)


@app.get("/api/health", include_in_schema=False)
def health(session: SessionDep) -> dict[str, str]:
    """Public: 200 when the database answers, 503 when not. For uptime checks."""
    from sqlalchemy import text

    try:
        session.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(api)
app.mount("/", BuiltFiles(STATIC_DIR), name="static")
