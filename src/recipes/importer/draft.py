"""Draft models: the reviewable JSON between extraction and loading.

Every extractor (deterministic or Claude) produces ``RecipeDraft`` objects.
Drafts are plain JSON on disk so a reviewer can edit them by hand before they
are loaded into the database.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

TagCategoryName = Literal[
    "Season", "Preparation time", "Cooking time", "Equipment", "Recipe category"
]


class TagRef(BaseModel):
    category: str
    name: str


class OptionDraft(BaseModel):
    """One ingredient that can fill a position."""

    ingredient: str
    quantity: Decimal | None = None
    unit: str | None = None  # canonical unit abbreviation (see normalize.UNIT_ALIASES)
    preparation: str | None = None
    notes: str | None = None
    #: The ingredient text as it appeared in the source, when it differs.
    ingredient_raw: str | None = None
    #: How ``ingredient`` was chosen: existing, alias, fuzzy, new.
    match: str | None = None


class PositionDraft(BaseModel):
    """One ingredient line: the first option is the default, the rest are substitutions."""

    options: list[OptionDraft]
    notes: str | None = None
    raw: str | None = None


class ConfigurationDraft(BaseModel):
    name: str
    description: str | None = None
    servings: Decimal | None = None
    is_default: bool = False
    positions: list[PositionDraft] = Field(default_factory=list)
    #: Where this configuration came from, e.g. "Sheet1!C3:G14".
    origin: str | None = None


class RecipeDraft(BaseModel):
    name: str
    description: str | None = None
    notes: str | None = None
    preparation_time_seconds: int | None = None
    cooking_time_seconds: int | None = None
    resting_time_seconds: int | None = None
    configurations: list[ConfigurationDraft] = Field(default_factory=list)
    instructions: list[str] = Field(default_factory=list)
    tags: list[TagRef] = Field(default_factory=list)
    archived: bool = False
    #: sha256 of every source file this recipe was built from.
    sources: list[str] = Field(default_factory=list)


class Issue(BaseModel):
    """A validation finding. ``error`` blocks loading, ``review`` needs a human
    look, ``info`` is just reported."""

    level: Literal["error", "review", "info"]
    message: str
    recipe: str | None = None


class FileExtraction(BaseModel):
    """What one extraction attempt produced for one file (or a set of page files)."""

    sha256s: list[str]
    tier: Literal["deterministic", "llm", "agent", "none"]
    is_recipe: bool = True
    recipes: list[RecipeDraft] = Field(default_factory=list)
    confidence: float = 1.0
    problems: list[str] = Field(default_factory=list)
    needs_human: bool = False


GroupStatus = Literal["ready", "review", "manual", "not_recipe", "approved", "rejected", "loaded"]


class GroupDraft(BaseModel):
    """The unit of review and loading: every file that shares a normalized title."""

    group: str
    status: GroupStatus
    files: list[str]  # sha256
    file_names: list[str]
    recipes: list[RecipeDraft] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    #: Filled in by the loader.
    loaded_recipe_ids: list[str] = Field(default_factory=list)
