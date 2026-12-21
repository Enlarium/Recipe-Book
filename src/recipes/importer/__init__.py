"""Stage 3: import recipes from spreadsheets, documents, PDFs and photos.

Pipeline: scan -> triage -> extract (parsers, then Claude) -> validate ->
escalate -> review -> load. See ``cli.py`` for the commands and
``import_rules.toml`` for the per-collection rules.
"""
