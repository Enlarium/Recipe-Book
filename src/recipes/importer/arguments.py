"""The options of ``recipes import``, apart from the importer itself.

``recipes`` builds its whole parser for every command, so this module must stay
cheap to import: only argparse, never the pipeline (openpyxl, python-docx, the
Claude SDK). :data:`DESCRIPTION` is the help text of ``recipes import``.
"""

from __future__ import annotations

import argparse

DESCRIPTION = """Command line: ``recipes import <command>``.

Typical use::

    recipes import run recipes/Recipes.zip   # scan, triage, extract, draft
    recipes import status
    recipes import review list --status review
    recipes import review show chili
    recipes import review approve chili
    recipes import load

Re-running any step is safe: files are tracked by checksum, Claude responses
are cached, and drafts that were approved, rejected or loaded are left alone.
"""


def add_arguments(ap: argparse.ArgumentParser) -> None:
    """Add the importer's options and subcommands to ``ap`` (``recipes import``)."""
    ap.add_argument("--workspace", help="import directory (default: importer.workspace_dir)")
    ap.add_argument("--rules", help="rules file (default: importer.rules)")
    sub = ap.add_subparsers(dest="import_command", required=True, metavar="COMMAND")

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
