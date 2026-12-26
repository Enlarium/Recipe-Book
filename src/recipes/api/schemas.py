"""Request and response models: the API's public shape, independent of the table layout."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from recipes.storage.files import DISPLAY_TYPES
from recipes.storage.models import (
    ConfigurationIngredientOption,
    ConfigurationIngredientPosition,
    Ingredient,
    Recipe,
    RecipeAsset,
    RecipeConfiguration,
    Tag,
    Unit,
)
from recipes.storage.repository import AssetReference


def asset_url(asset_id: uuid.UUID) -> str:
    return f"/api/assets/{asset_id}"


def thumbnail_url(asset_id: uuid.UUID) -> str:
    return f"/api/assets/{asset_id}/thumbnail"


class TagOut(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    parent_id: uuid.UUID | None = None
    is_archived: bool = False

    @classmethod
    def of(cls, tag: Tag) -> "TagOut":
        return cls(
            id=tag.id, name=tag.name, category=tag.category.name, parent_id=tag.parent_id, is_archived=tag.is_archived
        )


class TagCategoryOut(BaseModel):
    name: str
    description: str | None
    tags: list[TagOut]


class RecipeSummary(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    rating: int | None
    preparation_time_seconds: int | None
    cooking_time_seconds: int | None
    resting_time_seconds: int | None
    tags: list[TagOut]
    image_url: str | None = None
    #: Archived recipes are hidden from search unless asked for (``archived=1``).
    is_archived: bool = False

    @classmethod
    def of(cls, r: Recipe, image_id: uuid.UUID | None = None) -> "RecipeSummary":
        return cls(
            image_url=thumbnail_url(image_id) if image_id else None,
            id=r.id,
            name=r.name,
            description=r.description,
            rating=r.rating,
            preparation_time_seconds=r.preparation_time_seconds,
            cooking_time_seconds=r.cooking_time_seconds,
            resting_time_seconds=r.resting_time_seconds,
            tags=[TagOut.of(t) for t in r.tags],
            is_archived=r.is_archived,
        )


class IngredientOptionOut(BaseModel):
    ingredient: str
    ingredient_id: uuid.UUID
    quantity: Decimal | None
    unit: str | None
    unit_id: uuid.UUID | None
    preparation: str | None
    notes: str | None

    @classmethod
    def of(cls, o: ConfigurationIngredientOption) -> "IngredientOptionOut":
        return cls(
            ingredient=o.ingredient.name,
            ingredient_id=o.ingredient_id,
            quantity=o.quantity,
            unit=o.unit.abbreviation if o.unit else None,
            unit_id=o.unit_id,
            preparation=o.preparation,
            notes=o.notes,
        )


class IngredientLineOut(IngredientOptionOut):
    line_notes: str | None
    substitutions: list[IngredientOptionOut]

    @classmethod
    def of_position(cls, p: ConfigurationIngredientPosition) -> "IngredientLineOut":
        default = IngredientOptionOut.of(p.default_option or p.options[0])
        return cls(
            **default.model_dump(),
            line_notes=p.notes,
            substitutions=[IngredientOptionOut.of(o) for o in p.substitutions],
        )


class ConfigurationOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    servings: Decimal | None
    is_default: bool
    ingredients: list[IngredientLineOut]

    @classmethod
    def of(cls, c: RecipeConfiguration, default_id: uuid.UUID | None) -> "ConfigurationOut":
        return cls(
            id=c.id,
            name=c.name,
            description=c.description,
            servings=c.servings,
            is_default=c.id == default_id,
            ingredients=[IngredientLineOut.of_position(p) for p in c.positions],
        )


class SourceOut(BaseModel):
    id: uuid.UUID
    filename: str | None
    content_type: str | None
    source_type: str | None
    description: str | None
    url: str
    #: The recipe's origin: the document it came from.
    is_origin: bool = False
    #: The recipe's display image, chosen or automatic.
    is_image: bool = False

    @classmethod
    def of(cls, a: RecipeAsset, *, is_origin: bool = False, is_image: bool = False) -> "SourceOut":
        return cls(
            id=a.id,
            filename=a.original_filename,
            content_type=a.content_type,
            source_type=a.source_type,
            description=a.description,
            url=asset_url(a.id),
            is_origin=is_origin,
            is_image=is_image,
        )


class RecipeDetail(RecipeSummary):
    notes: str | None
    configurations: list[ConfigurationOut]
    instructions: list[str]
    sources: list[SourceOut]
    #: The chosen display image; null when it is automatic (the first photo) or there is none.
    image_id: uuid.UUID | None
    #: The display image in full size (``image_url`` is its thumbnail).
    full_image_url: str | None

    @classmethod
    def of(cls, r: Recipe, image_id: uuid.UUID | None = None) -> "RecipeDetail":
        # The recipe's own source document first, then its other files.
        assets = list(r.assets)
        for linked in (r.source, r.image):
            if linked is not None and linked not in assets:
                assets.append(linked)
        assets.sort(key=lambda a: a.id != r.source_id)
        return cls(
            **RecipeSummary.of(r, image_id).model_dump(),
            notes=r.notes,
            configurations=[ConfigurationOut.of(c, r.default_configuration_id) for c in r.configurations],
            instructions=[i.instruction for i in r.instructions],
            sources=[SourceOut.of(a, is_origin=a.id == r.source_id, is_image=a.id == image_id) for a in assets],
            image_id=r.image_id,
            full_image_url=asset_url(image_id) if image_id else None,
        )


class SearchResults(BaseModel):
    total: int
    items: list[RecipeSummary]


class IngredientOut(BaseModel):
    id: uuid.UUID
    name: str
    parent: str | None
    matched_alias: str | None = None

    @classmethod
    def of(cls, i: Ingredient, matched_alias: str | None = None) -> "IngredientOut":
        return cls(id=i.id, name=i.name, parent=i.parent.name if i.parent else None, matched_alias=matched_alias)


class UnitOut(BaseModel):
    id: uuid.UUID
    name: str
    abbreviation: str
    unit_type: str

    @classmethod
    def of(cls, u: Unit) -> "UnitOut":
        return cls(id=u.id, name=u.name, abbreviation=u.abbreviation, unit_type=u.unit_type.value)


# --- Requests -----------------------------------------------------------------


def _strip(value):
    return value.strip() if isinstance(value, str) else value


def _blank_to_none(value):
    value = _strip(value)
    return None if value == "" else value


def _not_blank(value: str) -> str:
    if not value:
        raise ValueError("must not be empty")
    return value


#: Optional free text: surrounding whitespace dropped, blank means none.
OptText = Annotated[str | None, BeforeValidator(_blank_to_none)]
#: Required text that must not be blank.
Name = Annotated[str, BeforeValidator(_strip), AfterValidator(_not_blank)]
Seconds = Annotated[int, Field(ge=0)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewRecipeIn(_In):
    """A new recipe: just its name. Everything else is filled in by editing it."""

    name: Name


class TagNameIn(_In):
    """A tag by category and name: an existing one (ignoring case) is used,
    an archived one is revived, otherwise it is created."""

    category: Name
    name: Name


class RecipePatch(_In):
    """Recipe fields to change; fields left out keep their value."""

    name: Name | None = None
    description: OptText = None
    notes: OptText = None
    rating: Annotated[int, Field(ge=1, le=5)] | None = None
    preparation_time_seconds: Seconds | None = None
    cooking_time_seconds: Seconds | None = None
    resting_time_seconds: Seconds | None = None
    default_configuration_id: uuid.UUID | None = None
    #: The file the recipe came from; null clears it.
    source_id: uuid.UUID | None = None
    #: The display image; null goes back to the automatic choice.
    image_id: uuid.UUID | None = None
    tag_ids: list[uuid.UUID] | None = None
    #: Tags to add by name, alongside ``tag_ids`` (which must then be given).
    new_tags: list[TagNameIn] | None = None
    #: Archive (true) or restore (false) the recipe.
    is_archived: bool | None = None

    @model_validator(mode="after")
    def _required_stay_set(self):
        for name in ("name", "default_configuration_id", "tag_ids", "is_archived"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.new_tags and self.tag_ids is None:
            raise ValueError("new_tags needs tag_ids")
        return self


class InstructionsIn(_In):
    instructions: list[Name]


class OptionIn(_In):
    """One ingredient choice: an existing ingredient by id, or by name (an
    unknown name creates the ingredient)."""

    ingredient_id: uuid.UUID | None = None
    ingredient_name: OptText = None
    quantity: Annotated[Decimal, Field(ge=0)] | None = None
    unit_id: uuid.UUID | None = None
    preparation: OptText = None
    notes: OptText = None

    @model_validator(mode="after")
    def _one_ingredient(self):
        if (self.ingredient_id is None) == (self.ingredient_name is None):
            raise ValueError("give exactly one of ingredient_id and ingredient_name")
        return self


class LineIn(_In):
    """One ingredient line: the default option and its substitutions."""

    option: OptionIn
    substitutions: list[OptionIn] = []
    line_notes: OptText = None


class ConfigurationIn(_In):
    name: Name
    description: OptText = None
    servings: Annotated[Decimal, Field(gt=0)] | None = None
    #: The full ingredient list; left out, the lines stay as they are.
    ingredients: list[LineIn] | None = None
    make_default: bool = False


class NewConfigurationIn(ConfigurationIn):
    #: Copy the ingredient lines of this configuration when ``ingredients`` is left out.
    copy_from: uuid.UUID | None = None


# --- Catalog (the list tabs) ------------------------------------------------------

UnitTypeName = Literal["mass", "volume", "count", "length", "temperature", "other"]


Removal = Literal["delete", "archive"] | None


class IngredientDetailOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    parent_id: uuid.UUID | None
    parent: str | None
    aliases: list[str]
    recipe_count: int
    #: What deleting it from the list does: "delete", "archive" (only archived
    #: recipes or children use it), or null (in use, so it cannot be deleted).
    removal: Removal
    is_archived: bool = False
    #: True when Create New brought back an archived ingredient of that name.
    revived: bool = False

    @classmethod
    def of(
        cls, i: Ingredient, counts: dict[uuid.UUID, int], removals: dict[uuid.UUID, str | None]
    ) -> "IngredientDetailOut":
        return cls(
            id=i.id,
            name=i.name,
            description=i.description,
            parent_id=i.parent_id,
            parent=i.parent.name if i.parent else None,
            aliases=[a.alias for a in i.aliases],
            recipe_count=counts.get(i.id, 0),
            removal=removals.get(i.id),
            is_archived=i.is_archived,
        )


class UnitDetailOut(UnitOut):
    recipe_count: int
    #: "delete", or null when any recipe (archived ones too) uses it.
    removal: Removal


class TagDetailOut(TagOut):
    description: str | None
    recipe_count: int
    #: As for ingredients.
    removal: Removal
    #: True when Create New brought back an archived tag of that name.
    revived: bool = False

    @classmethod
    def of_counted(
        cls, tag: Tag, counts: dict[uuid.UUID, int], removals: dict[uuid.UUID, str | None]
    ) -> "TagDetailOut":
        return cls(
            **TagOut.of(tag).model_dump(),
            description=tag.description,
            recipe_count=counts.get(tag.id, 0),
            removal=removals.get(tag.id),
        )


class IngredientIn(_In):
    name: Name
    description: OptText = None
    parent_id: uuid.UUID | None = None
    aliases: list[str] = []


class MergeIn(_In):
    keep_id: uuid.UUID
    merge_ids: Annotated[list[uuid.UUID], Field(min_length=1)]


class DeleteIn(_In):
    ids: Annotated[list[uuid.UUID], Field(min_length=1)]


class RestoreOut(BaseModel):
    restored: int


class DeleteOut(BaseModel):
    deleted: int
    archived: int


class UnitIn(_In):
    name: Name
    abbreviation: Name
    unit_type: UnitTypeName


class TagIn(_In):
    name: Name
    description: OptText = None
    parent_id: uuid.UUID | None = None


class NewTagIn(TagIn):
    #: The tag category's name, e.g. "Season".
    category: Name


# --- Files --------------------------------------------------------------------------


class FileReferenceOut(BaseModel):
    recipe_id: uuid.UUID
    recipe: str
    is_archived: bool
    role: Literal["attachment", "origin", "image"]


class FileOut(BaseModel):
    """A stored file and every use recipes make of it."""

    id: uuid.UUID
    filename: str | None
    content_type: str | None
    size: int | None
    source_type: str | None
    description: str | None
    created_at: datetime
    url: str
    #: Images a browser can show; null for anything else.
    thumbnail_url: str | None
    references: list[FileReferenceOut]
    #: "delete", or null while any recipe (archived ones too) uses it.
    removal: Removal

    @classmethod
    def of(cls, a: RecipeAsset, references: list[AssetReference]) -> "FileOut":
        return cls(
            id=a.id,
            filename=a.original_filename,
            content_type=a.content_type,
            size=a.file_size_bytes,
            source_type=a.source_type,
            description=a.description,
            created_at=a.created_at,
            url=asset_url(a.id),
            thumbnail_url=thumbnail_url(a.id) if a.content_type in DISPLAY_TYPES else None,
            references=[FileReferenceOut(**vars(r)) for r in references],
            removal=None if references else "delete",
        )


class UploadOut(BaseModel):
    #: The stored file: the new one, or the record of an identical file.
    file: FileOut
    #: False when the file already belongs to another recipe: it stays there, and this
    #: recipe can still use it as its origin or display image (PATCH the recipe).
    attached: bool
    recipe: RecipeDetail
