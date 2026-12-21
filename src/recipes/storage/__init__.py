"""Storage layer: PostgreSQL schema (models + migrations) and data access.

Submodules load on first use (``from recipes.storage import repository`` works as
before), so ``from recipes.storage import files``, which needs only the standard
library, doesn't pull in SQLAlchemy's ORM and every model along with it.
"""

import importlib

__all__ = ["models", "repository", "make_engine", "make_session_factory"]

_FROM_DB = {"make_engine", "make_session_factory"}


def __getattr__(name: str):
    if name in _FROM_DB:
        return getattr(importlib.import_module(".db", __name__), name)
    if name in ("models", "repository"):
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
