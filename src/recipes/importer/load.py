"""Load reviewed drafts into the database through ``recipes.storage.repository``.

One transaction per group. Loading is idempotent: originals are matched by
checksum, and a recipe is skipped when one with the same name already has
that original attached.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from recipes.storage import files, repository as repo
from recipes.storage.models import Ingredient, IngredientAlias, Recipe, RecipeAsset, Tag
from recipes.storage.repository import (
    ConfigurationSpec,
    InstructionSpec,
    OptionSpec,
    PositionSpec,
    RecipeSpec,
)

from .draft import GroupDraft, RecipeDraft
from .normalize import ingredient_key
from .workspace import ManifestEntry, Workspace


@dataclass
class LoadReport:
    loaded: list[str] = field(default_factory=list)  # group ids
    recipes: int = 0
    skipped_existing: int = 0
    assets: int = 0
    new_ingredients: int = 0
    new_tags: int = 0
    failed: dict[str, str] = field(default_factory=dict)


def known_checksums(session: Session) -> set[str]:
    """Files the importer has already loaded. Those only uploaded in the web interface
    don't count: nothing has read a recipe from them yet."""
    return set(session.scalars(
        select(RecipeAsset.checksum).where(
            RecipeAsset.checksum.is_not(None),
            RecipeAsset.source_type.is_distinct_from(repo.UPLOAD_SOURCE_TYPE),
        )
    ))


def known_ingredients(session: Session) -> dict[str, str]:
    """name or alias -> canonical name, for the resolver."""
    out = {i.name: i.name for i in session.scalars(select(Ingredient))}
    for alias, name in session.execute(
        select(IngredientAlias.alias, Ingredient.name).join(Ingredient, IngredientAlias.ingredient_id == Ingredient.id)
    ):
        out[alias] = name
    return out


def existing_tag_names(session: Session) -> list[str]:
    return [f"{t.category.name}: {t.name}" for t in repo.list_tags(session)]


class Loader:
    def __init__(self, session: Session, ws: Workspace):
        self.s = session
        self.ws = ws
        self.report = LoadReport()
        self._units = {u.abbreviation.lower(): u.id for u in repo.list_units(session)}

    # --- lookups that create on demand ---------------------------------------------

    def asset_for(self, entry: ManifestEntry, *, source_type: str = "original document") -> RecipeAsset:
        existing = self.s.scalars(select(RecipeAsset).where(RecipeAsset.checksum == entry.sha256)).first()
        if existing is not None:
            if existing.source_type == repo.UPLOAD_SOURCE_TYPE:
                existing.source_type = source_type  # imported now: see known_checksums
            return existing
        stored = files.put(Path(entry.path), sha256=entry.sha256)
        self.report.assets += 1
        if stored.content_type in files.THUMBNAIL_TYPES:
            files.make_thumbnail(stored.key, stored.sha256)
        return repo.register_asset(
            self.s,
            stored.key,
            original_filename=entry.source_path,
            content_type=stored.content_type,
            file_size_bytes=stored.size,
            checksum=entry.sha256,
            source_type=source_type,
            description=f"Imported from batch '{entry.batch}'",
        )

    def ingredient_id(self, name: str, raw: str | None) -> uuid.UUID:
        ing = repo.resolve_ingredient(self.s, name)
        if ing is None:
            ing = repo.create_ingredient(self.s, name)
            self.report.new_ingredients += 1
        if raw and ingredient_key(raw) != ingredient_key(ing.name) and repo.resolve_ingredient(self.s, raw) is None:
            repo.add_alias(self.s, ing.id, raw.strip())
        return ing.id

    def unit_id(self, abbreviation: str | None) -> uuid.UUID | None:
        return self._units.get(abbreviation.lower()) if abbreviation else None

    def tag_id(self, category: str, name: str) -> uuid.UUID:
        cat = repo.get_tag_category(self.s, category)
        if cat is None:
            raise ValueError(f"unknown tag category {category!r}")
        tag = self.s.scalars(
            select(Tag).where(Tag.category_id == cat.id, func.lower(Tag.name) == name.strip().lower())
        ).first()
        if tag is None:
            tag = repo.create_tag(self.s, name.strip(), cat.id)
            self.report.new_tags += 1
        return tag.id

    # --- loading -------------------------------------------------------------------

    def _recipe_spec(self, r: RecipeDraft, source_id: uuid.UUID | None) -> RecipeSpec:
        configs = []
        default_index = 0
        for i, c in enumerate(r.configurations):
            if c.is_default:
                default_index = i
            positions = []
            for p in c.positions:
                options = [
                    OptionSpec(
                        ingredient_id=self.ingredient_id(o.ingredient, o.ingredient_raw),
                        quantity=o.quantity,
                        unit_id=self.unit_id(o.unit),
                        preparation=o.preparation,
                        notes=o.notes,
                        is_default=j == 0,
                    )
                    for j, o in enumerate(p.options)
                ]
                if options:
                    positions.append(PositionSpec(options, notes=p.notes or None))
            configs.append(
                ConfigurationSpec(name=c.name, positions=positions, description=c.description, servings=c.servings)
            )
        return RecipeSpec(
            name=r.name,
            description=r.description,
            notes=r.notes,
            preparation_time_seconds=r.preparation_time_seconds,
            cooking_time_seconds=r.cooking_time_seconds,
            resting_time_seconds=r.resting_time_seconds,
            source_id=source_id,
            configurations=configs,
            default_configuration=default_index,
            instructions=[InstructionSpec(s) for s in r.instructions],
            tag_ids=list(dict.fromkeys(self.tag_id(t.category, t.name) for t in r.tags)),
        )

    def load_group(self, draft: GroupDraft) -> list[uuid.UUID]:
        entries = {sha: self.ws.entries[sha] for sha in draft.files if sha in self.ws.entries}
        assets = {sha: self.asset_for(e) for sha, e in entries.items()}
        ids = []
        for r in draft.recipes:
            source_shas = [s for s in r.sources if s in assets] or list(assets)
            primary = assets[source_shas[0]] if source_shas else None
            if primary is not None and self._already_loaded(r.name, [assets[s].id for s in source_shas]):
                self.report.skipped_existing += 1
                continue
            spec = self._recipe_spec(r, None)
            recipe = repo.create_recipe(self.s, spec)
            # A file can be the source of several recipes (two recipes in one
            # sheet): each recipe points at it, and the asset row is attached
            # to the first one.
            if primary is not None:
                recipe.source_id = primary.id
            for sha in source_shas:
                if assets[sha].recipe_id is None:
                    repo.attach_asset(self.s, assets[sha].id, recipe.id)
            self.s.flush()
            if r.archived:
                repo.archive_recipe(self.s, recipe.id)
            ids.append(recipe.id)
            self.report.recipes += 1
        repo.check_constraints(self.s)
        return ids

    def _already_loaded(self, name: str, asset_ids: list[uuid.UUID]) -> bool:
        stmt = (
            select(Recipe.id)
            .join(RecipeAsset, RecipeAsset.recipe_id == Recipe.id)
            .where(RecipeAsset.id.in_(asset_ids), func.lower(Recipe.name) == name.lower())
        )
        if self.s.scalars(stmt).first() is not None:
            return True
        stmt = select(Recipe.id).where(Recipe.source_id.in_(asset_ids), func.lower(Recipe.name) == name.lower())
        return self.s.scalars(stmt).first() is not None

    def register_manual(self, draft: GroupDraft) -> None:
        """Keep the originals of files a person still has to extract."""
        for sha in draft.files:
            e = self.ws.entries.get(sha)
            if e is not None:
                self.asset_for(e, source_type="original document (awaiting manual extraction)")


def load_drafts(
    session_factory,
    ws: Workspace,
    *,
    statuses: tuple[str, ...] = ("approved", "ready"),
    groups: set[str] | None = None,
    register_manual: bool = True,
    progress=print,
) -> LoadReport:
    report = LoadReport()
    for draft in ws.iter_drafts():
        if groups is not None and draft.group not in groups:
            continue
        wanted = draft.status in statuses
        manual = register_manual and draft.status == "manual" and not draft.recipes
        if not (wanted or manual):
            continue
        with session_factory() as session:
            loader = Loader(session, ws)
            try:
                if manual:
                    loader.register_manual(draft)
                    session.commit()
                    progress(f"  registered originals of {draft.group} (manual)")
                else:
                    ids = loader.load_group(draft)
                    session.commit()
                    draft.status = "loaded"
                    draft.loaded_recipe_ids = [str(i) for i in ids]
                    ws.save_draft(draft)
                    report.loaded.append(draft.group)
                    progress(f"  loaded {draft.group}: {len(ids)} recipe(s)")
            except Exception as exc:
                session.rollback()
                report.failed[draft.group] = f"{type(exc).__name__}: {exc}"[:500]
                progress(f"  FAILED {draft.group}: {report.failed[draft.group]}")
                continue
            for k in ("recipes", "skipped_existing", "assets", "new_ingredients", "new_tags"):
                setattr(report, k, getattr(report, k) + getattr(loader.report, k))
    return report
