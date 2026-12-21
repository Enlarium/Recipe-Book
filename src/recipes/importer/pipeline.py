"""Triage, extraction with escalation, and assembly of reviewable drafts."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .draft import FileExtraction, GroupDraft, Issue, RecipeDraft, TagRef
from .extract.docx import extract_docx
from .extract.llm import ClaudeExtractor, SourceFile
from .extract.xlsx import extract_xlsx
from .group import assign_groups
from .normalize import CANONICAL_UNITS, IngredientResolver, ingredient_key
from .rules import Rules
from .scan import IMAGE_EXTS, compute_features
from .triage import decide
from .validate import has_errors, structural
from .workspace import ManifestEntry, Workspace

FINAL = ("approved", "rejected", "loaded")
LLM_ROUTES = ("llm", "agent")


# --- Triage -----------------------------------------------------------------------


def triage_all(ws: Workspace, rules: Rules, *, refresh: bool = False) -> list[ManifestEntry]:
    """Compute features and a route for every file not yet extracted."""
    changed = []
    for e in ws.entries.values():
        if e.status not in ("new", "triaged", "failed", "skipped", "manual") and not refresh:
            continue
        if refresh or not e.features:
            e.features = compute_features(Path(e.path), e.ext)
        d = decide(e, rules)
        folder = rules.folder_rule(e.folders)
        if (e.route, e.reasons) != (d.route, d.reasons):
            e.log(f"triage: {d.route} ({'; '.join(d.reasons)})")
        e.route, e.confidence, e.reasons = d.route, d.confidence, d.reasons
        e.folder_category, e.archived = folder.category, folder.archived
        e.status = {"skip": "skipped", "manual": "manual"}.get(d.route, "triaged")
        changed.append(e)
    locked = {d.group for d in ws.iter_drafts() if d.status in FINAL}
    assign_groups(list(ws.entries.values()), locked=locked)
    ws.save()
    return changed


# --- Extraction ---------------------------------------------------------------------


@dataclass
class Unit:
    """Files extracted together: one file, or the photographed pages of one recipe."""

    entries: list[ManifestEntry]

    @property
    def key(self) -> str:
        if len(self.entries) == 1:
            return self.entries[0].sha256
        return hashlib.sha256("+".join(sorted(e.sha256 for e in self.entries)).encode()).hexdigest()

    @property
    def route(self) -> str:
        routes = {e.route for e in self.entries}
        return "agent" if "agent" in routes else routes.pop()


def plan_units(entries: list[ManifestEntry]) -> list[Unit]:
    by_group: dict[str, list[ManifestEntry]] = defaultdict(list)
    for e in entries:
        by_group[e.group or e.sha256].append(e)
    units = []
    for group in by_group.values():
        pages = [e for e in group if e.ext in IMAGE_EXTS and e.route == "llm"]
        rest = [e for e in group if e not in pages]
        if len(pages) > 1:
            units.append(Unit(sorted(pages, key=lambda e: e.source_path)))
        else:
            rest += pages
        units += [Unit([e]) for e in rest]
    return units


@dataclass
class UnitResult:
    unit: Unit
    extraction: FileExtraction | None
    issues: list[Issue] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    pending: str | None = None


def _sources(unit: Unit) -> list[SourceFile]:
    return [SourceFile(Path(e.path), e.ext, e.source_path) for e in unit.entries]


def _deterministic(e: ManifestEntry) -> FileExtraction:
    if e.ext in ("xlsx", "xlsm"):
        return extract_xlsx(Path(e.path), e.sha256)
    if e.ext == "docx":
        return extract_docx(Path(e.path), e.sha256)
    raise ValueError(f"no deterministic extractor for .{e.ext}")


def _add_usage(total: dict[str, int], more: dict[str, int]) -> None:
    for k, v in more.items():
        total[k] = total.get(k, 0) + v


def run_unit(unit: Unit, claude: ClaudeExtractor | None, existing_tags: list[str]) -> UnitResult:
    """Tier 1 (parser or one Claude call), validate, then escalate once if needed."""
    usage: dict[str, int] = {}
    shas = [e.sha256 for e in unit.entries]
    folder = "/".join(unit.entries[0].folders) or None
    route = unit.route
    try:
        prior = None
        if route in ("xlsx", "docx"):
            ex = _deterministic(unit.entries[0])
        else:
            if claude is None:
                return UnitResult(unit, None, pending="needs Claude (run without --no-llm)")
            if route == "agent" and unit.entries[0].ext in ("xlsx", "xlsm", "docx"):
                try:
                    prior = _deterministic(unit.entries[0])
                except Exception:
                    prior = None
            reasons = [r for e in unit.entries for r in e.reasons] if route == "agent" else []
            ex, u = claude.extract(
                _sources(unit), shas, tier=route, folder_hint=folder,
                existing_tags=existing_tags, prior=prior, problems=reasons,
            )
            _add_usage(usage, u)
        issues = structural(ex)
        escalate = has_errors(issues) or (ex.needs_human and ex.tier == "llm")
        if escalate and ex.tier != "agent":
            if claude is None:
                issues.append(Issue(level="review", message="validation failed; Claude escalation skipped (--no-llm)"))
            else:
                problems = [i.message for i in issues if i.level in ("error", "review")] + ex.problems
                ex2, u = claude.extract(
                    _sources(unit), shas, tier="agent", folder_hint=folder,
                    existing_tags=existing_tags, prior=ex, problems=problems,
                )
                _add_usage(usage, u)
                issues2 = structural(ex2)
                issues2.insert(0, Issue(level="info", message=f"escalated to Claude after: {'; '.join(problems)[:300]}"))
                ex, issues = ex2, issues2
        return UnitResult(unit, ex, issues, usage)
    except Exception as exc:  # one bad file must not stop a batch
        return UnitResult(unit, None, usage=usage, error=f"{type(exc).__name__}: {exc}"[:500])


def extract_all(
    ws: Workspace,
    rules: Rules,
    *,
    claude: ClaudeExtractor | None,
    existing_tags: list[str] | None = None,
    routes: set[str] | None = None,
    limit: int | None = None,
    workers: int = 4,
    force: bool = False,
    progress: Callable[[str], None] = print,
) -> list[UnitResult]:
    todo = [
        e for e in ws.entries.values()
        if e.route in ("xlsx", "docx", "llm", "agent")
        and (e.status in ("triaged", "failed") or (force and e.status == "extracted"))
        and (routes is None or e.route in routes)
    ]
    # Never re-extract a group that a person has already approved or loaded.
    final = {d.group for d in ws.iter_drafts() if d.status in FINAL}
    todo = [e for e in todo if e.group not in final]
    units = plan_units(todo)
    # Deterministic units first: they are free and fast.
    units.sort(key=lambda u: (u.route in LLM_ROUTES, u.entries[0].source_path))
    if limit is not None:
        units = units[:limit]
    results: list[UnitResult] = []
    det = [u for u in units if u.route not in LLM_ROUTES]
    llm = [u for u in units if u.route in LLM_ROUTES]
    for u in det:
        results.append(_finish(ws, run_unit(u, claude, existing_tags or []), progress))
    if llm:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = [pool.submit(run_unit, u, claude, existing_tags or []) for u in llm]
            for f in as_completed(futures):
                results.append(_finish(ws, f.result(), progress))
    ws.save()
    return results


def _finish(ws: Workspace, r: UnitResult, progress) -> UnitResult:
    names = ", ".join(e.source_path for e in r.unit.entries)
    for e in r.unit.entries:
        _add_usage(e.usage, r.usage)  # page sets: each page carries the shared cost
    if r.pending:
        progress(f"  pending  {names}: {r.pending}")
        return r
    if r.error:
        for e in r.unit.entries:
            e.status, e.error = "failed", r.error
            e.log(f"extract failed: {r.error}")
        progress(f"  FAILED   {names}: {r.error}")
        ws.save()
        return r
    ws.save_extraction(r.unit.key, r.extraction)
    for e in r.unit.entries:
        e.status, e.error, e.extraction = "extracted", None, r.unit.key
        e.log(f"extracted ({r.extraction.tier}): {len(r.extraction.recipes)} recipe(s)")
    errors = sum(1 for i in r.issues if i.level == "error")
    tier = r.extraction.tier
    progress(f"  {tier:<13} {names}: {len(r.extraction.recipes)} recipe(s)" + (f", {errors} error(s)" if errors else ""))
    ws.save()
    return r


# --- Assembly -----------------------------------------------------------------------

_PRIORITY = {"xlsx": 0, "xlsm": 0, "docx": 1, "pdf": 2}


def _unique_config_names(recipe: RecipeDraft) -> None:
    seen: dict[str, int] = {}
    for c in recipe.configurations:
        n = seen.get(c.name, 0) + 1
        seen[c.name] = n
        if n > 1:
            c.name = f"{c.name} ({n})"


def merge_extractions(
    entries: list[ManifestEntry], extractions: list[FileExtraction]
) -> tuple[list[RecipeDraft], list[Issue]]:
    issues: list[Issue] = []
    usable = [x for x in extractions if x.is_recipe and x.recipes]
    if len(usable) <= 1:
        return ([r.model_copy(deep=True) for x in usable for r in x.recipes], issues)
    by_sha = {e.sha256: e for e in entries}

    def priority(x: FileExtraction) -> tuple:
        e = by_sha.get(x.sha256s[0])
        return (_PRIORITY.get(e.ext if e else "", 3), e.source_path if e else "")

    usable.sort(key=priority)
    names = [by_sha[x.sha256s[0]].source_path for x in usable if x.sha256s[0] in by_sha]
    if all(len(x.recipes) == 1 for x in usable):
        primary = usable[0].recipes[0].model_copy(deep=True)
        for x in usable[1:]:
            other = x.recipes[0]
            src = by_sha[x.sha256s[0]].name if x.sha256s[0] in by_sha else "other file"
            for c in other.configurations:
                c2 = c.model_copy(deep=True)
                c2.name = f"{c.name} ({src})"
                c2.is_default = False
                primary.configurations.append(c2)
            if not primary.instructions and other.instructions:
                primary.instructions = list(other.instructions)
            elif other.instructions and other.instructions != primary.instructions:
                note = f"Instructions from {src}:\n" + "\n".join(other.instructions)
                primary.notes = "\n\n".join(x for x in (primary.notes, note) if x)
            primary.description = primary.description or other.description
            if other.notes:
                primary.notes = "\n\n".join(x for x in (primary.notes, other.notes) if x)
            for t in other.tags:
                if t not in primary.tags:
                    primary.tags.append(t)
            for attr in ("preparation_time_seconds", "cooking_time_seconds", "resting_time_seconds"):
                if getattr(primary, attr) is None:
                    setattr(primary, attr, getattr(other, attr))
            primary.sources = list(dict.fromkeys(primary.sources + other.sources))
        _unique_config_names(primary)
        issues.append(Issue(level="review", message=f"merged {len(usable)} files into one recipe: {', '.join(names)}", recipe=primary.name))
        return [primary], issues
    recipes = [r.model_copy(deep=True) for x in usable for r in x.recipes]
    issues.append(
        Issue(level="review", message=f"{len(usable)} files with similar names hold {len(recipes)} recipes; check for duplicates: {', '.join(names)}")
    )
    return recipes, issues


def make_resolver(ws: Workspace, rules: Rules, known: dict[str, str] | None = None) -> IngredientResolver:
    resolver = IngredientResolver(known or {}, rules.ingredient_aliases)
    for d in ws.iter_drafts():
        if d.status in ("approved", "ready", "review", "loaded"):
            for r in d.recipes:
                for c in r.configurations:
                    for p in c.positions:
                        for o in p.options:
                            resolver.learn(o.ingredient)
    return resolver


def assemble(
    ws: Workspace,
    rules: Rules,
    resolver: IngredientResolver,
    *,
    groups: set[str] | None = None,
) -> list[GroupDraft]:
    """Build (or rebuild) the draft for every group with extracted or manual files."""
    by_group: dict[str, list[ManifestEntry]] = defaultdict(list)
    pending: dict[str, list[ManifestEntry]] = defaultdict(list)
    for e in ws.entries.values():
        if e.group and e.status in ("extracted", "manual"):
            by_group[e.group].append(e)
        elif e.group and e.status in ("triaged", "failed"):
            pending[e.group].append(e)
    out = []
    for gid, entries in sorted(by_group.items()):
        if groups is not None and gid not in groups:
            continue
        path = ws.draft_path(gid)
        if path.exists():
            existing = ws.load_draft(gid)
            if existing.status in FINAL:
                continue
        draft = build_draft(ws, rules, resolver, gid, entries)
        if pending.get(gid):
            # Never let half a group look ready to load.
            waiting = ", ".join(e.source_path for e in pending[gid])
            draft.issues.insert(0, Issue(level="review", message=f"waiting for extraction of: {waiting}"))
            if draft.status == "ready":
                draft.status = "review"
        ws.save_draft(draft)
        out.append(draft)
    return out


def build_draft(
    ws: Workspace, rules: Rules, resolver: IngredientResolver, gid: str, entries: list[ManifestEntry]
) -> GroupDraft:
    entries = sorted(entries, key=lambda e: e.source_path)
    issues: list[Issue] = []
    draft = GroupDraft(
        group=gid,
        status="ready",
        files=[e.sha256 for e in entries],
        file_names=[e.source_path for e in entries],
    )
    if any(e.status == "manual" for e in entries):
        draft.status = "manual"
        for e in entries:
            for reason in e.reasons:
                issues.append(Issue(level="review", message=f"{e.source_path}: {reason}"))
        draft.issues = issues
        return draft

    keys = list(dict.fromkeys(e.extraction for e in entries if e.extraction))
    extractions = [x for x in (ws.load_extraction(k) for k in keys) if x is not None]
    for x in extractions:
        issues += structural(x)
        if x.tier != "deterministic":
            issues.append(Issue(level="info", message=f"extracted by Claude ({x.tier}), confidence {x.confidence:.2f}"))
    for e in entries:
        for reason in e.reasons:
            if reason.startswith("similar to already imported"):
                issues.append(Issue(level="review", message=reason))
    recipes, merge_issues = merge_extractions(entries, extractions)
    issues += merge_issues

    category = next((e.folder_category for e in entries if e.folder_category), None)
    archived = any(e.archived for e in entries)
    for r in recipes:
        if category and not any(t.category == "Recipe category" and t.name == category for t in r.tags):
            r.tags.append(TagRef(category="Recipe category", name=category))
        r.archived = r.archived or archived
        issues += _resolve(r, resolver)

    draft.recipes = recipes
    draft.issues = _dedupe(issues)
    if extractions and not any(x.is_recipe for x in extractions):
        draft.status = "not_recipe"
    elif any(x.needs_human for x in extractions) or has_errors(draft.issues) or not recipes:
        draft.status = "manual"
    elif any(i.level == "review" for i in draft.issues):
        draft.status = "review"
    return draft


def _resolve(r: RecipeDraft, resolver: IngredientResolver) -> list[Issue]:
    issues = []
    for c in r.configurations:
        for p in c.positions:
            for o in p.options:
                raw = o.ingredient_raw or o.ingredient
                res = resolver.resolve(raw)
                o.ingredient_raw = raw if ingredient_key(raw) != ingredient_key(res.name) else None
                o.ingredient = res.name
                o.match = res.match
                if res.match == "fuzzy":
                    issues.append(Issue(level="info", message=f"'{raw}' read as '{res.name}' ({res.score:.0f}% match)", recipe=r.name))
                elif res.match == "new" and res.suggestion:
                    # A catalog question, not a recipe one: `review ingredients`
                    # lists these together so one alias fixes every recipe.
                    issues.append(
                        Issue(level="info", message=f"new ingredient '{res.name}' is similar to '{res.suggestion}'", recipe=r.name)
                    )
                if o.unit is not None and o.unit not in CANONICAL_UNITS:
                    o.notes = "; ".join(x for x in (o.notes, f"unit: {o.unit}") if x)
                    o.unit = None
    return issues


def _dedupe(issues: list[Issue]) -> list[Issue]:
    seen = set()
    out = []
    for i in issues:
        k = (i.level, i.message, i.recipe)
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out
