"""SQLAlchemy models for the recipe store.

The schema itself is owned by the Alembic migrations in ``recipes/migrations/``; these
models mirror it (``alembic check`` verifies that they agree). Database-side
behaviour that SQLAlchemy cannot express (triggers) lives only in migrations.
"""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _archived() -> Mapped[bool]:
    return mapped_column(Boolean, nullable=False, server_default=text("false"))


class UnitType(enum.Enum):
    MASS = "mass"
    VOLUME = "volume"
    COUNT = "count"
    LENGTH = "length"
    TEMPERATURE = "temperature"
    OTHER = "other"


recipe_tag = Table(
    "recipe_tag",
    Base.metadata,
    Column(
        "recipe_id",
        UUID(as_uuid=True),
        ForeignKey("recipe.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "tag_id",
        UUID(as_uuid=True),
        ForeignKey("tag.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # The composite PK already serves (recipe_id, tag_id) lookups.
    Index("ix_recipe_tag_tag_id", "tag_id"),
)


class Recipe(Base):
    __tablename__ = "recipe"
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_not_empty"),
        CheckConstraint(
            "preparation_time_seconds >= 0", name="preparation_time_non_negative"
        ),
        CheckConstraint("cooking_time_seconds >= 0", name="cooking_time_non_negative"),
        CheckConstraint("resting_time_seconds >= 0", name="resting_time_non_negative"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="rating_range"),
        # The default configuration must belong to this recipe.
        ForeignKeyConstraint(
            ["default_configuration_id", "id"],
            ["recipe_configuration.id", "recipe_configuration.recipe_id"],
            name="fk_recipe_default_configuration",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_recipe_name_lower", func.lower(text("name"))),
        Index(
            "ix_recipe_active",
            "is_archived",
            postgresql_where=text("NOT is_archived"),
        ),
        Index("ix_recipe_default_configuration_id", "default_configuration_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    preparation_time_seconds: Mapped[int | None] = mapped_column(Integer)
    cooking_time_seconds: Mapped[int | None] = mapped_column(Integer)
    resting_time_seconds: Mapped[int | None] = mapped_column(Integer)
    default_configuration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "recipe_asset.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_recipe_source_id",
        ),
    )
    #: The chosen display image; empty: the first attached photo, if any.
    image_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "recipe_asset.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_recipe_image_id",
        ),
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        server_onupdate=FetchedValue(),  # maintained by a trigger
    )
    is_archived: Mapped[bool] = _archived()
    rating: Mapped[int | None] = mapped_column(SmallInteger)

    configurations: Mapped[list["RecipeConfiguration"]] = relationship(
        back_populates="recipe",
        foreign_keys="RecipeConfiguration.recipe_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RecipeConfiguration.name",
    )
    default_configuration: Mapped["RecipeConfiguration | None"] = relationship(
        primaryjoin="Recipe.default_configuration_id == RecipeConfiguration.id",
        foreign_keys=[default_configuration_id],
        viewonly=True,
    )
    instructions: Mapped[list["RecipeInstruction"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RecipeInstruction.sort_order",
    )
    tags: Mapped[list["Tag"]] = relationship(
        secondary=recipe_tag, passive_deletes=True, order_by="Tag.name"
    )
    source: Mapped["RecipeAsset | None"] = relationship(
        foreign_keys=[source_id], viewonly=True
    )
    image: Mapped["RecipeAsset | None"] = relationship(
        foreign_keys=[image_id], viewonly=True
    )
    assets: Mapped[list["RecipeAsset"]] = relationship(
        foreign_keys="RecipeAsset.recipe_id",
        viewonly=True,
        order_by="RecipeAsset.created_at",
    )


class Ingredient(Base):
    __tablename__ = "ingredient"
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_not_empty"),
        CheckConstraint("parent_id <> id", name="not_own_parent"),
        Index("uq_ingredient_name_lower", func.lower(text("name")), unique=True),
        Index("ix_ingredient_parent_id", "parent_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingredient.id", ondelete="RESTRICT")
    )
    is_archived: Mapped[bool] = _archived()

    parent: Mapped["Ingredient | None"] = relationship(
        remote_side=[id], back_populates="children"
    )
    children: Mapped[list["Ingredient"]] = relationship(back_populates="parent")
    aliases: Mapped[list["IngredientAlias"]] = relationship(
        back_populates="ingredient",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="IngredientAlias.alias",
    )


class IngredientAlias(Base):
    __tablename__ = "ingredient_alias"
    __table_args__ = (
        CheckConstraint("btrim(alias) <> ''", name="alias_not_empty"),
        Index("uq_ingredient_alias_alias_lower", func.lower(text("alias")), unique=True),
        Index("ix_ingredient_alias_ingredient_id", "ingredient_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    ingredient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingredient.id", ondelete="CASCADE"),
        nullable=False,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)

    ingredient: Mapped[Ingredient] = relationship(back_populates="aliases")


class Unit(Base):
    __tablename__ = "unit"
    __table_args__ = (
        UniqueConstraint("name"),
        UniqueConstraint("abbreviation"),
    )

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    abbreviation: Mapped[str] = mapped_column(Text, nullable=False)
    unit_type: Mapped[UnitType] = mapped_column(
        Enum(
            UnitType,
            name="unit_type",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )


class RecipeConfiguration(Base):
    __tablename__ = "recipe_configuration"
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_not_empty"),
        CheckConstraint("servings > 0", name="servings_positive"),
        # Target of recipe.fk_recipe_default_configuration.
        UniqueConstraint("id", "recipe_id"),
        Index("ix_recipe_configuration_recipe_id", "recipe_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    recipe_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("recipe.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    servings: Mapped[Decimal | None] = mapped_column(Numeric)

    recipe: Mapped[Recipe] = relationship(
        back_populates="configurations", foreign_keys=[recipe_id]
    )
    positions: Mapped[list["ConfigurationIngredientPosition"]] = relationship(
        back_populates="configuration",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConfigurationIngredientPosition.sort_order",
    )


class ConfigurationIngredientPosition(Base):
    __tablename__ = "configuration_ingredient_position"
    __table_args__ = (
        CheckConstraint("sort_order >= 0", name="sort_order_non_negative"),
        UniqueConstraint(
            "configuration_id",
            "sort_order",
            name="uq_position_configuration_id_sort_order",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_configuration_ingredient_position_configuration_id", "configuration_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    configuration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("recipe_configuration.id", ondelete="CASCADE"),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)

    configuration: Mapped[RecipeConfiguration] = relationship(
        back_populates="positions"
    )
    options: Mapped[list["ConfigurationIngredientOption"]] = relationship(
        back_populates="position",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConfigurationIngredientOption.is_default.desc()",
    )

    @property
    def default_option(self) -> "ConfigurationIngredientOption | None":
        return next((o for o in self.options if o.is_default), None)

    @property
    def substitutions(self) -> list["ConfigurationIngredientOption"]:
        return [o for o in self.options if not o.is_default]


class ConfigurationIngredientOption(Base):
    __tablename__ = "configuration_ingredient_option"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
        # At most one default per position; a deferred constraint trigger
        # (see migrations) requires at least one.
        Index(
            "uq_configuration_ingredient_option_one_default",
            "position_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        Index("ix_configuration_ingredient_option_position_id", "position_id"),
        Index("ix_configuration_ingredient_option_ingredient_id", "ingredient_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    position_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("configuration_ingredient_position.id", ondelete="CASCADE"),
        nullable=False,
    )
    ingredient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingredient.id", ondelete="RESTRICT"),
        nullable=False,
    )
    preparation: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("unit.id", ondelete="RESTRICT")
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    notes: Mapped[str | None] = mapped_column(Text)

    position: Mapped[ConfigurationIngredientPosition] = relationship(
        back_populates="options"
    )
    ingredient: Mapped[Ingredient] = relationship()
    unit: Mapped[Unit | None] = relationship()


class RecipeInstruction(Base):
    __tablename__ = "recipe_instruction"
    __table_args__ = (
        CheckConstraint("sort_order >= 0", name="sort_order_non_negative"),
        CheckConstraint("btrim(instruction) <> ''", name="instruction_not_empty"),
        UniqueConstraint(
            "recipe_id", "sort_order", deferrable=True, initially="DEFERRED"
        ),
    )

    id: Mapped[uuid.UUID] = _pk()
    recipe_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("recipe.id", ondelete="CASCADE"),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)

    recipe: Mapped[Recipe] = relationship(back_populates="instructions")


class TagCategory(Base):
    __tablename__ = "tag_category"
    __table_args__ = (UniqueConstraint("name"),)

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class Tag(Base):
    __tablename__ = "tag"
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_not_empty"),
        CheckConstraint("parent_id <> id", name="not_own_parent"),
        Index(
            "uq_tag_category_id_name_lower",
            "category_id",
            func.lower(text("name")),
            unique=True,
        ),
        Index("ix_tag_parent_id", "parent_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tag_category.id", ondelete="RESTRICT"),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tag.id", ondelete="RESTRICT")
    )
    is_archived: Mapped[bool] = _archived()

    category: Mapped[TagCategory] = relationship()
    parent: Mapped["Tag | None"] = relationship(
        remote_side=[id], back_populates="children"
    )
    children: Mapped[list["Tag"]] = relationship(back_populates="parent")


class RecipeAsset(Base):
    __tablename__ = "recipe_asset"
    __table_args__ = (
        UniqueConstraint("object_key"),
        CheckConstraint("file_size_bytes >= 0", name="file_size_non_negative"),
        Index("ix_recipe_asset_recipe_id", "recipe_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    recipe_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recipe.id", ondelete="SET NULL")
    )
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    original_filename: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str | None] = mapped_column(Text)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
