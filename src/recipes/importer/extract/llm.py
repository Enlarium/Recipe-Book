"""Claude tiers: read a PDF, photo or awkward file and return a recipe draft.

``extract`` is used for the ``llm`` route (effort ``medium``) and for the
``agent`` route and escalations (effort ``high``, with the deterministic
attempt and its validation problems in the prompt). Responses are cached by
a hash of everything that goes into the request, so re-running an import
does not pay twice.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..draft import (
    ConfigurationDraft,
    FileExtraction,
    OptionDraft,
    PositionDraft,
    RecipeDraft,
    TagRef,
)
from ..normalize import CANONICAL_UNITS, canonical_unit, to_decimal

PROMPT_VERSION = "1"
MAX_IMAGE_EDGE = 2000


# --- Output schema (structured outputs) -------------------------------------------


class LLMOption(BaseModel):
    ingredient: str
    quantity: float | None
    unit: str | None
    preparation: str | None
    notes: str | None


class LLMPosition(BaseModel):
    options: list[LLMOption]
    group: str | None
    notes: str | None


class LLMConfiguration(BaseModel):
    name: str
    servings: float | None
    servings_text: str | None
    is_default: bool
    positions: list[LLMPosition]


class LLMTag(BaseModel):
    category: Literal["Season", "Preparation time", "Cooking time", "Equipment", "Recipe category"]
    name: str


class LLMRecipe(BaseModel):
    name: str
    description: str | None
    notes: str | None
    prep_minutes: int | None
    cook_minutes: int | None
    rest_minutes: int | None
    configurations: list[LLMConfiguration]
    instructions: list[str]
    tags: list[LLMTag]


class LLMResult(BaseModel):
    is_recipe: bool
    recipes: list[LLMRecipe]
    confidence: float
    problems: list[str]
    needs_human: bool


SYSTEM = f"""You convert recipe source files into structured data for a recipe database.

Sources are scanned pages, photos of cookbooks, web page printouts, Word documents and personal spreadsheets. Transcribe faithfully: never invent ingredients, quantities or steps that are not in the source. If text is illegible, say so in `problems`.

Data model:
- A recipe has one or more configurations. A configuration is one complete ingredient list, for example the original recipe and the cook's own adjusted version, or the same dish for 6 and for 12 servings. Exactly one configuration per recipe has is_default = true. When a source has a single ingredient list, return one configuration named "Original" with is_default = true.
- Instructions belong to the recipe and are shared by all configurations. Return one string per step, without step numbers.
- A position is one ingredient line. Its first option is what the recipe calls for; further options are substitutions the source offers ("butter or ghee", "can substitute jasmine rice"). Put the substitution's own quantity on that option when the source gives one.
- If the ingredient list has sub-headings ("Marinade", "For the sauce"), put the sub-heading in `group` of each line under it.
- ingredient: the plain ingredient name, singular or plural as written, without quantity, unit or preparation ("chicken thighs", "garam masala"). preparation: cutting or cooking state ("minced", "halved along the bone"). notes: anything else on the line ("optional", "to taste", "about 3/4 cup", "Note 1").
- quantity: a number (decimals for fractions: 1 1/2 -> 1.5). For a range use the low end and put the range in notes. Use null when no amount is given.
- unit: exactly one of these abbreviations, or null: {", ".join(sorted(CANONICAL_UNITS))}. Use "pc" for counted items ("3 eggs"). When the source gives both metric and imperial amounts, keep the one listed first and put the other in notes. If a unit is not on the list, use null and put the unit in notes.
- Times: prep_minutes, cook_minutes, rest_minutes only when the source gives a specific time. For vague times ("Less than 30 mins", "Over 2 hours") use null and add a tag in the "Preparation time" or "Cooking time" category instead.
- Tags: only these categories: Season (e.g. "Christmas", "Summer"), Preparation time, Cooking time, Equipment (e.g. "Slow cooker", "Dutch oven", "Grill"), Recipe category (e.g. "Main dish", "Soup", "Dessert", "Side dish", "Salad", "Sauce"). Prefer names from the existing tag list in the request. Do not tag the star rating of a web page.
- description: one or two sentences that describe the dish when the source has them. notes: tips, make-ahead, storage and variation notes from the source, kept short.

A single file may hold several recipes (a dish and its sauce, several pages of a cookbook). Return each as its own recipe. A file that is not a recipe (a calorie table, a list of meal ideas, a link) gets is_recipe = false and an empty recipes list.

confidence: 0 to 1, how sure you are that the output is complete and correct. Set needs_human = true, and explain in problems, when the source is ambiguous in a way you cannot resolve: illegible text, pages that seem to be missing, unclear which ingredient list belongs to which recipe, or a recipe that continues outside this file."""


@dataclass
class SourceFile:
    path: Path
    ext: str
    name: str  # path as the user knows it, e.g. "Desserts/Lemon Bars.pdf"


def _image_block(data: bytes) -> dict:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        im.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(buf.getvalue()).decode(),
        },
    }


def content_blocks(sources: list[SourceFile]) -> list[dict]:
    """Turn files into Messages API content blocks."""
    from .docx import docx_images, render_docx_text
    from .xlsx import render_workbook_text

    blocks: list[dict] = []
    for s in sources:
        blocks.append({"type": "text", "text": f"File: {s.name}"})
        if s.ext == "pdf":
            blocks.append(
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": base64.standard_b64encode(s.path.read_bytes()).decode(),
                    },
                }
            )
        elif s.ext in ("jpg", "jpeg", "png", "webp", "gif"):
            blocks.append(_image_block(s.path.read_bytes()))
        elif s.ext in ("xlsx", "xlsm"):
            blocks.append(
                {
                    "type": "text",
                    "text": "Spreadsheet cells (calorie columns can be ignored):\n"
                    + render_workbook_text(s.path),
                }
            )
        elif s.ext == "docx":
            blocks.append({"type": "text", "text": "Document text:\n" + render_docx_text(s.path)})
            for _, data in docx_images(s.path)[:8]:
                try:
                    blocks.append(_image_block(data))
                except Exception:
                    pass
        else:
            blocks.append({"type": "text", "text": s.path.read_text(errors="replace")[:50_000]})
    return blocks


def _prompt(
    sources: list[SourceFile],
    *,
    folder_hint: str | None,
    existing_tags: list[str],
    prior: FileExtraction | None,
    problems: list[str],
) -> str:
    parts = ["Extract the recipe(s) from the file(s) above."]
    if len(sources) > 1:
        parts.append(
            "These files appear to be pages or versions of the same recipe; combine them where they belong together."
        )
    if folder_hint:
        parts.append(f"The file was filed in the folder: {folder_hint}.")
    if existing_tags:
        parts.append("Existing tags (category: name): " + "; ".join(existing_tags))
    if prior is not None:
        parts.append(
            "An automatic parser already tried this file. Use its output as a starting point, "
            "but correct it against the source:\n" + prior.model_dump_json(exclude={"sha256s"})
        )
    if problems:
        parts.append("Problems found in that attempt:\n- " + "\n- ".join(problems))
    if any(s.ext in ("xlsx", "xlsm") for s in sources):
        parts.append(
            "Spreadsheet conventions: column A often holds the original recipe text; tables of "
            "quantity | unit | ingredient | calories | total hold the cook's own versions. Each such "
            "table is a configuration, and the rightmost table is the default. A table stacked below "
            "another with different ingredients (a sauce, a side) belongs to the same configuration. "
            "Quantity 0 means the ingredient is left out of that version. Separate sheets are usually "
            "separate recipes."
        )
    return "\n\n".join(parts)


class ClaudeExtractor:
    def __init__(self, cache_get, cache_put, client=None, *, model: str | None = None, api_key: str | None = None):
        if model is None or api_key is None:
            from recipes import config

            settings = config.get()
            model = model or settings.importer.model
            api_key = settings.anthropic.api_key if api_key is None else api_key
        self.model = model
        self._api_key = api_key or None
        self._client = client
        self.cache_get = cache_get
        self.cache_put = cache_put

    @property
    def client(self):
        if self._client is None:
            import anthropic

            # Without an api_key the SDK falls back to `ant auth login` credentials.
            kwargs = {"api_key": self._api_key} if self._api_key else {}
            self._client = anthropic.Anthropic(max_retries=4, timeout=900, **kwargs)
        return self._client

    def extract(
        self,
        sources: list[SourceFile],
        sha256s: list[str],
        *,
        tier: Literal["llm", "agent"],
        folder_hint: str | None = None,
        existing_tags: list[str] | None = None,
        prior: FileExtraction | None = None,
        problems: list[str] | None = None,
    ) -> tuple[FileExtraction, dict[str, int]]:
        effort = "medium" if tier == "llm" else "high"
        text = _prompt(
            sources,
            folder_hint=folder_hint,
            existing_tags=existing_tags or [],
            prior=prior,
            problems=problems or [],
        )
        key = hashlib.sha256(
            json.dumps([PROMPT_VERSION, self.model, effort, sha256s, text], sort_keys=True).encode()
        ).hexdigest()
        cached = self.cache_get(key)
        if cached is not None:
            result = LLMResult.model_validate(cached["result"])
            return to_extraction(result, sha256s, tier), {}

        # Streaming: long multi-recipe answers need a large max_tokens, which
        # the SDK only allows on streamed requests.
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=32000,
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content_blocks(sources) + [{"type": "text", "text": text}]}],
            output_format=LLMResult,
            output_config={"effort": effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            response = stream.get_final_message()
        usage = {
            "input_tokens": response.usage.input_tokens or 0,
            "output_tokens": response.usage.output_tokens or 0,
            "cache_read_input_tokens": response.usage.cache_read_input_tokens or 0,
            "cache_creation_input_tokens": response.usage.cache_creation_input_tokens or 0,
        }
        if response.stop_reason == "refusal":
            ex = FileExtraction(
                sha256s=sha256s, tier=tier, is_recipe=False, needs_human=True,
                problems=["Claude declined to process this file"], confidence=0.0,
            )
            return ex, usage
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            ex = FileExtraction(
                sha256s=sha256s, tier=tier, is_recipe=False, needs_human=True,
                problems=[f"Claude's answer was cut off or unreadable (stop_reason={response.stop_reason})"],
                confidence=0.0,
            )
            return ex, usage
        result = response.parsed_output
        self.cache_put(key, {"result": result.model_dump(), "usage": usage, "model": response.model})
        return to_extraction(result, sha256s, tier), usage


def _dec(x: float | None):
    return None if x is None else to_decimal(x)


def to_extraction(result: LLMResult, sha256s: list[str], tier: str) -> FileExtraction:
    recipes = []
    problems = list(result.problems)
    for r in result.recipes:
        configs = []
        for c in r.configurations:
            positions = []
            for p in c.positions:
                options = []
                for o in p.options:
                    unit = o.unit
                    notes = o.notes
                    if unit is not None and unit not in CANONICAL_UNITS:
                        mapped = canonical_unit(unit)
                        if mapped is None:
                            notes = "; ".join(x for x in (notes, f"unit: {unit}") if x)
                        unit = mapped
                    options.append(
                        OptionDraft(
                            ingredient=o.ingredient.strip(),
                            quantity=_dec(o.quantity),
                            unit=unit,
                            preparation=o.preparation,
                            notes=notes,
                        )
                    )
                if options:
                    pos_notes = "; ".join(x for x in (p.group, p.notes) if x) or None
                    positions.append(PositionDraft(options=options, notes=pos_notes))
            configs.append(
                ConfigurationDraft(
                    name=c.name.strip() or "Original",
                    description=c.servings_text if c.servings is None else None,
                    servings=_dec(c.servings) if c.servings and c.servings > 0 else None,
                    is_default=c.is_default,
                    positions=positions,
                    origin="claude",
                )
            )
        if configs and sum(c.is_default for c in configs) != 1:
            for i, c in enumerate(configs):
                c.is_default = i == 0
            problems.append("review: Claude did not mark exactly one default configuration; chose the first")
        recipes.append(
            RecipeDraft(
                name=r.name.strip(),
                description=r.description,
                notes=r.notes,
                preparation_time_seconds=r.prep_minutes * 60 if r.prep_minutes else None,
                cooking_time_seconds=r.cook_minutes * 60 if r.cook_minutes else None,
                resting_time_seconds=r.rest_minutes * 60 if r.rest_minutes else None,
                configurations=configs,
                instructions=[s.strip() for s in r.instructions if s.strip()],
                tags=[TagRef(category=t.category, name=t.name.strip()) for t in r.tags],
                sources=list(sha256s),
            )
        )
    return FileExtraction(
        sha256s=sha256s,
        tier=tier,  # type: ignore[arg-type]
        is_recipe=result.is_recipe,
        recipes=recipes,
        confidence=result.confidence,
        problems=problems,
        needs_human=result.needs_human,
    )
