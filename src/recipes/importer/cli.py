"""Command line: ``uv run python -m recipes.importer <command>``.

Typical use::

    python -m recipes.importer run recipes/Recipes.zip   # scan, triage, extract, draft
    python -m recipes.importer status
    python -m recipes.importer review list --status review
    python -m recipes.importer review show chili
    python -m recipes.importer review approve chili
    python -m recipes.importer load

Re-running any step is safe: files are tracked by checksum, Claude responses
are cached, and drafts that were approved, rejected or loaded are left alone.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

from .draft import GroupDraft
from .pipeline import FINAL, assemble, extract_all, make_resolver, triage_all
from .rules import load_rules
from .scan import scan
from .workspace import Workspace

# Claude Opus 5.5 list prices, USD per million tokens.
PRICES = {"input_tokens": 4.0, "output_tokens": 20.0, "cache_read_input_tokens": 0.20, "cache_creation_input_tokens": 5.0}


def _session_factory(required: bool):
    if not os.environ.get("DATABASE_URL"):
        if required:
            sys.exit("DATABASE_URL is not set")
        return None
    from recipes.storage import make_session_factory

    return make_session_factory()


def _db_context(use_db: bool):
    """Checksums, ingredient names and tags already in the database, if reachable."""
    factory = _session_factory(required=False) if use_db else None
    if factory is None:
        return set(), {}, []
    from .load import existing_tag_names, known_checksums, known_ingredients

    try:
        with factory() as s:
            return known_checksums(s), known_ingredients(s), existing_tag_names(s)
    except Exception as exc:
        print(f"(database not reachable, continuing without it: {type(exc).__name__})")
        return set(), {}, []


def _claude(ws: Workspace, enabled: bool):
    if not enabled:
        return None
    from .extract.llm import ClaudeExtractor

    return ClaudeExtractor(ws.cache_get, ws.cache_put)


# --- commands -------------------------------------------------------------------------


def cmd_scan(args, ws, rules):
    checksums, _, _ = _db_context(not args.no_db)
    for src in args.paths:
        r = scan(Path(src), ws, rules, batch=args.batch, db_checksums=checksums)
        print(
            f"{src}: {len(r.added)} new file(s), {r.known} already known, "
            f"{r.in_database} already in the database, {r.duplicates} identical copies, {r.ignored} ignored"
        )


def cmd_triage(args, ws, rules):
    changed = triage_all(ws, rules, refresh=args.refresh)
    counts = Counter(e.route for e in ws.entries.values())
    print(f"triaged {len(changed)} file(s): " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items(), key=str)))
    if args.explain:
        for e in sorted(ws.entries.values(), key=lambda e: (e.route or "", e.source_path)):
            print(f"{e.route:<7} {e.confidence or 0:.2f}  {e.source_path}")
            for r in e.reasons:
                print(f"            - {r}")


def _assemble(ws, rules, known, groups=None):
    resolver = make_resolver(ws, rules, known)
    drafts = assemble(ws, rules, resolver, groups=groups)
    counts = Counter(d.status for d in drafts)
    if drafts:
        print(f"drafts written: {len(drafts)} (" + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) + ")")
    return drafts


def cmd_extract(args, ws, rules):
    _, known, tags = _db_context(not args.no_db)
    claude = _claude(ws, not args.no_llm)
    results = extract_all(
        ws, rules, claude=claude, existing_tags=tags,
        routes=set(args.route) if args.route else None,
        limit=args.limit, workers=args.workers, force=args.force,
    )
    groups = {e.group for r in results for e in r.unit.entries if e.group}
    groups |= {e.group for e in ws.entries.values() if e.status == "manual" and e.group}
    _assemble(ws, rules, known, groups)
    pending = sum(1 for r in results if r.pending)
    if pending:
        print(f"{pending} file(s) wait for Claude; run `extract` without --no-llm to process them")


def cmd_run(args, ws, rules):
    cmd_scan(args, ws, rules)
    args.explain, args.refresh = False, False
    cmd_triage(args, ws, rules)
    args.route, args.limit, args.force = None, None, False
    cmd_extract(args, ws, rules)
    cmd_status(args, ws, rules)


def cmd_assemble(args, ws, rules):
    _, known, _ = _db_context(not args.no_db)
    _assemble(ws, rules, known, set(args.group) if args.group else None)


def cmd_status(args, ws, rules):
    entries = list(ws.entries.values())
    print(f"\nfiles: {len(entries)}")
    by = Counter((e.route or "-", e.status) for e in entries)
    for (route, status), n in sorted(by.items()):
        print(f"  {route:<7} {status:<10} {n}")
    drafts = list(ws.iter_drafts())
    print(f"drafts: {len(drafts)}")
    for status, n in sorted(Counter(d.status for d in drafts).items()):
        print(f"  {status:<11} {n}")
    usage = Counter()
    seen = set()
    for e in entries:
        key = e.extraction or e.sha256
        if key not in seen:  # page sets share one usage record
            seen.add(key)
            usage.update(e.usage)
    if usage:
        cost = sum(usage[k] * PRICES.get(k, 0) for k in usage) / 1e6
        print(
            f"Claude usage: {usage['input_tokens']:,} in, {usage['output_tokens']:,} out, "
            f"{usage['cache_read_input_tokens']:,} cached; about ${cost:,.2f}"
        )
    failed = [e for e in entries if e.status == "failed"]
    for e in failed:
        print(f"  failed: {e.source_path}: {e.error}")


# --- review ---------------------------------------------------------------------------


def _find_draft(ws: Workspace, ref: str) -> GroupDraft:
    p = ws.draft_path(ref)
    if p.exists():
        return ws.load_draft(ref)
    matches = [d for d in ws.iter_drafts() if ref.lower() in d.group or any(ref.lower() in n.lower() for n in d.file_names)]
    if len(matches) != 1:
        sys.exit(f"{ref!r} matches {len(matches)} drafts" + (": " + ", ".join(d.group for d in matches[:10]) if matches else ""))
    return matches[0]


def cmd_review(args, ws, rules):
    action = args.action
    if action == "list":
        for d in ws.iter_drafts():
            if args.status and d.status not in args.status:
                continue
            flags = [i.message for i in d.issues if i.level in ("error", "review")]
            names = ", ".join(r.name for r in d.recipes) or "-"
            print(f"{d.status:<10} {d.group:<45} {names}")
            for f in flags[: args.max_issues]:
                print(f"           ! {f}")
            if len(flags) > args.max_issues:
                print(f"           ! ... {len(flags) - args.max_issues} more")
        return
    if action == "show":
        d = _find_draft(ws, args.refs[0])
        print(f"{d.group}  [{d.status}]  draft: {ws.draft_path(d.group)}")
        print("files: " + ", ".join(d.file_names))
        for i in d.issues:
            if i.level != "info" or args.verbose:
                print(f"  {i.level:<6} {i.message}" + (f"  ({i.recipe})" if i.recipe else ""))
        for r in d.recipes:
            tags = ", ".join(f"{t.category}: {t.name}" for t in r.tags)
            print(f"\n# {r.name}" + ("  [archived]" if r.archived else "") + (f"\n  tags: {tags}" if tags else ""))
            if r.description:
                print(f"  {r.description}")
            for c in r.configurations:
                print(f"  ## {c.name}{' (default)' if c.is_default else ''}"
                      + (f", serves {c.servings}" if c.servings else "")
                      + (f" — {c.description}" if c.description else ""))
                for p in c.positions:
                    o = p.options[0]
                    qty = f"{o.quantity:f}".rstrip("0").rstrip(".") if o.quantity is not None else ""
                    line = " ".join(x for x in (qty, o.unit or "", o.ingredient) if x)
                    extra = [x for x in (o.preparation, o.notes) if x]
                    if o.match == "new":
                        extra.append("NEW")
                    if o.ingredient_raw:
                        extra.append(f"as written: {o.ingredient_raw}")
                    subs = [s.ingredient for s in p.options[1:]]
                    print(f"     - {line}" + (f" ({'; '.join(extra)})" if extra else "")
                          + (f"  or: {', '.join(subs)}" if subs else "")
                          + (f"  [{p.notes}]" if p.notes else ""))
            for n, step in enumerate(r.instructions, 1):
                print(f"  {n}. {step}")
            if r.notes:
                print(f"  notes: {r.notes}")
        return
    if action in ("approve", "reject"):
        refs = args.refs
        targets = []
        if args.all_status:
            targets = [d for d in ws.iter_drafts() if d.status in args.all_status]
        targets += [_find_draft(ws, r) for r in refs]
        for d in targets:
            if d.status == "loaded":
                print(f"{d.group}: already loaded")
                continue
            if action == "approve" and d.status in ("manual", "not_recipe") and not args.force:
                print(f"{d.group}: status {d.status}; fix the draft JSON, then approve with --force")
                continue
            d.status = "approved" if action == "approve" else "rejected"
            ws.save_draft(d)
            print(f"{d.group}: {d.status}")
        return
    if action == "reroute":
        e = ws.find(args.refs[0])
        route = args.refs[1]
        e.route, e.status, e.extraction = route, "triaged", None
        e.reasons = [f"rerouted by hand to {route}"]
        e.log(f"rerouted to {route}")
        p = ws.draft_path(e.group) if e.group else None
        if p and p.exists() and ws.load_draft(e.group).status not in FINAL:
            p.unlink()
        ws.save()
        print(f"{e.source_path}: route={route}; run `extract` to process it")
        return
    if action == "ingredients":
        _, known, _ = _db_context(True)
        counts: Counter = Counter()
        similar: dict[str, set] = {}
        for d in ws.iter_drafts():
            if d.status in ("rejected", "loaded"):
                continue
            for r in d.recipes:
                for c in r.configurations:
                    for p in c.positions:
                        for o in p.options:
                            if o.match == "new":
                                counts[o.ingredient] += 1
            for i in d.issues:
                if i.message.startswith("new ingredient"):
                    similar.setdefault(i.message, set()).add(d.group)
        print(f"{len(counts)} new ingredient names (uses):")
        for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower())):
            print(f"  {n:>3}  {name}")
        if similar:
            print("\npossible duplicates (add [ingredient_aliases] entries to import_rules.toml, then `assemble`):")
            for msg in sorted(similar):
                print(f"  {msg}")
        return


def cmd_load(args, ws, rules):
    from .load import load_drafts

    factory = _session_factory(required=True)
    statuses = ("approved",) if args.approved_only else ("approved", "ready")
    report = load_drafts(
        factory, ws, statuses=statuses,
        groups=set(args.group) if args.group else None,
        register_manual=not args.no_manual_assets,
    )
    print(
        f"loaded {len(report.loaded)} group(s), {report.recipes} recipe(s); "
        f"{report.skipped_existing} already present; {report.assets} new file(s) stored; "
        f"{report.new_ingredients} new ingredient(s), {report.new_tags} new tag(s); {len(report.failed)} failed"
    )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m recipes.importer", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", help="import directory (default $IMPORT_DIR or ./import)")
    ap.add_argument("--rules", help="rules file (default $IMPORT_RULES or ./import_rules.toml)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_db(p):
        p.add_argument("--no-db", action="store_true", help="don't consult the database")

    def add_extract(p):
        p.add_argument("--no-llm", action="store_true", help="only run the deterministic parsers")
        p.add_argument("--workers", type=int, default=4, help="parallel Claude requests")

    p = sub.add_parser("scan", help="add files from directories or zip archives")
    p.add_argument("paths", nargs="+")
    p.add_argument("--batch", help="batch name (default: archive or folder name)")
    add_db(p)

    p = sub.add_parser("triage", help="choose a route for each file")
    p.add_argument("--explain", action="store_true", help="print each file's route and reasons")
    p.add_argument("--refresh", action="store_true", help="recompute features and routes for all files")

    p = sub.add_parser("extract", help="extract drafts (parsers first, then Claude)")
    p.add_argument("--route", action="append", choices=["xlsx", "docx", "llm", "agent"])
    p.add_argument("--limit", type=int, help="process at most N files or page sets")
    p.add_argument("--force", action="store_true", help="re-extract files already extracted")
    add_extract(p)
    add_db(p)

    p = sub.add_parser("run", help="scan + triage + extract")
    p.add_argument("paths", nargs="+")
    p.add_argument("--batch")
    add_extract(p)
    add_db(p)

    p = sub.add_parser("assemble", help="rebuild drafts (e.g. after editing ingredient aliases)")
    p.add_argument("--group", action="append")
    add_db(p)

    sub.add_parser("status", help="counts, costs and failures")

    p = sub.add_parser("review", help="inspect and approve drafts")
    p.add_argument("action", choices=["list", "show", "approve", "reject", "reroute", "ingredients"])
    p.add_argument("refs", nargs="*", help="draft group (or part of a file name); reroute: <file> <route>")
    p.add_argument("--status", action="append", help="list: only these statuses")
    p.add_argument("--all-status", action="append", help="approve/reject: every draft with this status")
    p.add_argument("--force", action="store_true", help="approve drafts in manual/not_recipe status")
    p.add_argument("--verbose", "-v", action="store_true")
    p.add_argument("--max-issues", type=int, default=3)

    p = sub.add_parser("load", help="load ready and approved drafts into the database")
    p.add_argument("--approved-only", action="store_true", help="skip drafts that are only 'ready'")
    p.add_argument("--group", action="append")
    p.add_argument("--no-manual-assets", action="store_true",
                   help="don't register the originals of manual drafts as unattached assets")

    args = ap.parse_args(argv)
    ws = Workspace(args.workspace)
    rules = load_rules(args.rules)
    {
        "scan": cmd_scan, "triage": cmd_triage, "extract": cmd_extract, "run": cmd_run,
        "assemble": cmd_assemble, "status": cmd_status, "review": cmd_review, "load": cmd_load,
    }[args.cmd](args, ws, rules)
