"""FastAPI app: a read-only JSON API plus a static test page at ``/``.

Run with ``uv run uvicorn recipes.api.app:app --host 0.0.0.0 --port 8000``.
"""

import uuid
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session, sessionmaker

from recipes.storage import make_session_factory, repository

from .schemas import RecipeDetail, RecipeSummary, TagCategoryOut, TagOut

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="Recipes (test interface)")


@cache
def _session_factory() -> sessionmaker[Session]:
    return make_session_factory()


def get_session() -> Iterator[Session]:
    with _session_factory()() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


@app.get("/api/recipes", response_model=list[RecipeSummary])
def search_recipes(
    session: SessionDep,
    q: str | None = None,
    tag: Annotated[list[uuid.UUID], Query()] = [],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    recipes = repository.search_recipes(session, query=q, tag_ids=tag, limit=limit, offset=offset)
    return [RecipeSummary.of(r) for r in recipes]


@app.get("/api/recipes/{recipe_id}", response_model=RecipeDetail)
def get_recipe(session: SessionDep, recipe_id: uuid.UUID):
    try:
        return RecipeDetail.of(repository.get_recipe(session, recipe_id))
    except repository.NotFound:
        raise HTTPException(status_code=404, detail="Recipe not found") from None


@app.get("/api/tags", response_model=list[TagCategoryOut])
def list_tags(session: SessionDep):
    tags = repository.list_tags(session)
    return [
        TagCategoryOut(
            name=c.name,
            description=c.description,
            tags=[TagOut.of(t) for t in tags if t.category_id == c.id],
        )
        for c in repository.list_tag_categories(session)
    ]


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
