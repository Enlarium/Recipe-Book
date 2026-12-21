"""Choose how to process each file.

Routes, cheapest first:

``xlsx`` / ``docx``
    Parsed deterministically; no API calls unless validation fails.
``llm``
    One Claude call reads the file (PDF pages or photo) and returns a draft.
``agent``
    A higher-effort Claude call for layouts the parsers can't trust: several
    sheets, many versions, documents whose content is in pictures, long PDFs.
``manual``
    A person extracts it (unsupported formats, folder rules). The file is still
    registered as an asset so nothing is lost.
``skip``
    Not a recipe (folder rules, empty files).

Every decision records its reasons; ``triage --explain`` prints them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .rules import Rules
from .scan import IMAGE_EXTS
from .workspace import ManifestEntry


@dataclass
class Decision:
    route: str
    confidence: float
    reasons: list[str] = field(default_factory=list)


def decide(entry: ManifestEntry, rules: Rules) -> Decision:
    f = entry.features
    folder = rules.folder_rule(entry.folders)
    if folder.skip:
        return Decision("skip", 1.0, [f"folder rule: skip ({'/'.join(entry.folders)})"])
    if folder.route:
        return Decision(folder.route, 1.0, [f"folder rule: route={folder.route}"])

    kind = f.get("kind")
    if kind == "error":
        return Decision("manual", 1.0, [f"could not read file: {f.get('error')}"])
    if kind == "unsupported" or kind is None:
        return Decision("manual", 1.0, [f"unsupported file type .{entry.ext}"])
    if kind == "text":
        if f.get("link_only"):
            return Decision("manual", 1.0, ["text file holds only a link; fetch the recipe by hand"])
        return Decision("llm", 0.6, ["plain text file"])

    if kind == "spreadsheet":
        return _spreadsheet(f, rules)
    if kind == "document":
        return _document(f)
    if kind == "pdf":
        if f["pages"] > rules.max_pdf_pages:
            return Decision("agent", 0.5, [f"{f['pages']} pages (> {rules.max_pdf_pages}); may hold several recipes"])
        if not f["text_layer"]:
            return Decision("llm", 0.8, ["scanned PDF (no text layer): Claude reads the page images"])
        return Decision("llm", 0.85, [f"PDF with text layer, {f['pages']} page(s)"])
    if kind == "image" or entry.ext in IMAGE_EXTS:
        return Decision("llm", 0.8, ["photo or screenshot: Claude reads it"])
    return Decision("manual", 0.5, ["no rule matched"])


def _spreadsheet(f: dict, rules: Rules) -> Decision:
    if f["sheets"] == 0:
        return Decision("skip", 0.9, ["empty workbook"])
    if f["sheets"] > 1:
        return Decision("agent", 0.5, [f"{f['sheets']} sheets with content ({', '.join(f['sheet_names'])})"])
    if f["blocks"] == 0 and f["colA_ingredient_lines"] < 2:
        return Decision("agent", 0.4, ["no ingredient table or ingredient lines found"])
    if f.get("versions_per_segment", 0) > rules.max_versions:
        return Decision("agent", 0.5, [f"{f['versions_per_segment']} versions in one recipe (> {rules.max_versions})"])
    if f.get("ambiguous_components"):
        return Decision("agent", 0.5, ["stacked ingredient tables that could belong to several versions"])
    reasons = []
    conf = 0.9
    if f["blocks"]:
        reasons.append(f"{f['blocks']} ingredient table(s): {', '.join(f['block_refs'])}")
    else:
        reasons.append(f"no ingredient table; {f['colA_ingredient_lines']} ingredient lines in column A")
        conf = 0.75
    if f["segments"] > 1:
        reasons.append(f"{f['segments']} recipes in one sheet (flagged for review)")
        conf = min(conf, 0.7)
    if f.get("components"):
        reasons.append(f"{f['components']} component table(s) merged into their recipe")
    if f.get("stacked_default_tie"):
        reasons.append("default chosen among stacked versions (flagged for review)")
        conf = min(conf, 0.7)
    return Decision("xlsx", conf, reasons)


def _document(f: dict) -> Decision:
    if f["ingredient_like_lines"] < 3 and f["images"]:
        return Decision("agent", 0.4, [f"{f['images']} image(s) and few ingredient lines: content is probably in pictures"])
    lines = max(f["ingredient_like_lines"], f["list_lines"])
    if lines < 2:
        return Decision("agent", 0.4, ["few ingredient lines; may not be a recipe"])
    conf = 0.85 if f["ingredient_like_lines"] >= 3 else 0.6
    return Decision("docx", conf, [f"{f['ingredient_like_lines']} quantity lines, {f['list_lines']} list lines, {f['paragraphs']} paragraphs"])
