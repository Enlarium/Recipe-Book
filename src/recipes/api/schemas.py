"""Response models: the API's public shape, independent of the table layout."""

import uuid
from decimal import Decimal

from pydantic import BaseModel

from recipes.storage.models import (
    ConfigurationIngredientOption,
    ConfigurationIngredientPosition,
    Recipe,
    RecipeConfiguration,
    Tag,
)


class TagOut(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    parent_id: uuid.UUID | None = None

    @classmethod
    def of(cls, tag: Tag) -> "TagOut":
        return cls(id=tag.id, name=tag.name, category=tag.category.name, parent_id=tag.parent_id)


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

    @classmethod
    def of(cls, r: Recipe) -> "RecipeSummary":
        return cls(
            id=r.id,
            name=r.name,
            description=r.description,
            rating=r.rating,
            preparation_time_seconds=r.preparation_time_seconds,
            cooking_time_seconds=r.cooking_time_seconds,
            resting_time_seconds=r.resting_time_seconds,
            tags=[TagOut.of(t) for t in r.tags],
        )


class IngredientOptionOut(BaseModel):
    ingredient: str
    quantity: Decimal | None
    unit: str | None
    preparation: str | None
    notes: str | None

    @classmethod
    def of(cls, o: ConfigurationIngredientOption) -> "IngredientOptionOut":
        return cls(
            ingredient=o.ingredient.name,
            quantity=o.quantity,
            unit=o.unit.abbreviation if o.unit else None,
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
    name: str
    description: str | None
    servings: Decimal | None
    is_default: bool
    ingredients: list[IngredientLineOut]

    @classmethod
    def of(cls, c: RecipeConfiguration, default_id: uuid.UUID | None) -> "ConfigurationOut":
        return cls(
            name=c.name,
            description=c.description,
            servings=c.servings,
            is_default=c.id == default_id,
            ingredients=[IngredientLineOut.of_position(p) for p in c.positions],
        )


class RecipeDetail(RecipeSummary):
    notes: str | None
    configurations: list[ConfigurationOut]
    instructions: list[str]

    @classmethod
    def of(cls, r: Recipe) -> "RecipeDetail":
        return cls(
            **RecipeSummary.of(r).model_dump(),
            notes=r.notes,
            configurations=[ConfigurationOut.of(c, r.default_configuration_id) for c in r.configurations],
            instructions=[i.instruction for i in r.instructions],
        )
