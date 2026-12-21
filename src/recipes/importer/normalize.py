"""Deterministic normalization: units, quantities, ingredient lines, ingredient names."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

from rapidfuzz import fuzz, process

# --- Units --------------------------------------------------------------------

# Canonical abbreviations are the ``unit.abbreviation`` values seeded by
# migrations 0002/0003. Keys are matched case-insensitively, except the
# case-sensitive single letters in CASE_SENSITIVE_UNITS.
_UNIT_WORDS: dict[str, list[str]] = {
    "g": ["g", "gr", "gram", "grams", "gm"],
    "kg": ["kg", "kilo", "kilos", "kilogram", "kilograms"],
    "mg": ["mg", "milligram", "milligrams"],
    "oz": ["oz", "ozs", "ounce", "ounces"],
    "lb": ["lb", "lbs", "pound", "pounds", "#"],
    "ml": ["ml", "milliliter", "milliliters", "millilitre", "millilitres"],
    "l": ["l", "liter", "liters", "litre", "litres"],
    "tsp": ["tsp", "tsps", "teaspoon", "teaspoons", "tsp.", "ts"],
    "tbsp": ["tbsp", "tbsps", "tbs", "tbl", "tbl.", "tablespoon", "tablespoons", "tblsp"],
    "c": ["c", "cup", "cups"],
    "fl oz": ["fl oz", "fl. oz", "fluid ounce", "fluid ounces", "floz"],
    "pt": ["pt", "pint", "pints"],
    "qt": ["qt", "quart", "quarts"],
    "gal": ["gal", "gallon", "gallons"],
    "pc": ["pc", "pcs", "piece", "pieces", "ea", "each", "whole"],
    "clove": ["clove", "cloves"],
    "can": ["can", "cans", "cn", "tin", "tins"],
    "pkg": ["pkg", "pkgs", "package", "packages", "packet", "packets", "pk", "pack"],
    "slice": ["slice", "slices", "sl"],
    "in": ["in", "inch", "inches"],
    "cm": ["cm", "centimeter", "centimeters"],
    "pinch": ["pinch", "pinches"],
    "dash": ["dash", "dashes"],
    "jar": ["jar", "jars"],
    "bottle": ["bottle", "bottles", "btl"],
    "box": ["box", "boxes"],
    "bag": ["bag", "bags"],
    "envelope": ["envelope", "envelopes", "env"],
    "bunch": ["bunch", "bunches", "bn"],
    "head": ["head", "heads", "hd"],
    "stalk": ["stalk", "stalks", "rib", "ribs"],
    "sprig": ["sprig", "sprigs"],
    "stick": ["stick", "sticks"],
    "strip": ["strip", "strips"],
    "sheet": ["sheet", "sheets"],
    "cube": ["cube", "cubes"],
    "ear": ["ear", "ears"],
    "leaf": ["leaf", "leaves"],
    "square": ["square", "squares"],
    "handful": ["handful", "handfuls"],
    "drop": ["drop", "drops"],
    "scoop": ["scoop", "scoops"],
}

UNIT_ALIASES: dict[str, str] = {
    alias.lower(): canon for canon, aliases in _UNIT_WORDS.items() for alias in aliases
}
#: Single letters whose case matters: T = tablespoon, t = teaspoon.
CASE_SENSITIVE_UNITS = {"T": "tbsp", "t": "tsp", "Tb": "tbsp", "TB": "tbsp"}
#: Size words used as units in spreadsheets ("2 lg eggs"): count + a note.
SIZE_WORDS = {
    "lg": "large", "large": "large", "med": "medium", "medium": "medium",
    "sm": "small", "small": "small", "xl": "extra large",
}
CANONICAL_UNITS = frozenset(_UNIT_WORDS)


def canonical_unit(text: str | None) -> str | None:
    """Map a unit as written to a canonical abbreviation, or None if unknown."""
    if text is None:
        return None
    s = text.strip().rstrip(".").strip()
    if not s:
        return None
    if s in CASE_SENSITIVE_UNITS:
        return CASE_SENSITIVE_UNITS[s]
    return UNIT_ALIASES.get(s.lower()) or UNIT_ALIASES.get(s.lower() + ".")


def size_word(text: str | None) -> str | None:
    if text is None:
        return None
    return SIZE_WORDS.get(text.strip().rstrip(".").lower())


def looks_like_unit(text: str | None) -> bool:
    if text is None:
        return False
    s = str(text).strip()
    return bool(canonical_unit(s) or size_word(s))


# --- Quantities ---------------------------------------------------------------

VULGAR = {
    "½": "1/2", "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4", "⅕": "1/5",
    "⅖": "2/5", "⅗": "3/5", "⅘": "4/5", "⅙": "1/6", "⅚": "5/6", "⅛": "1/8",
    "⅜": "3/8", "⅝": "5/8", "⅞": "7/8", "⁄": "/",
}
_NUM = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)"
_QTY_RE = re.compile(
    rf"^\s*(?P<a>{_NUM})(?:\s*(?:-|–|—|to|or)\s*(?P<b>{_NUM}))?(?=$|[\s\-a-zA-Z(])"
)
_WORD_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                 "six": 6, "half": Fraction(1, 2), "dozen": 12}


def clean_text(text: str) -> str:
    """Normalize unicode, bullets, non-breaking spaces and whitespace."""
    # Expand ½ etc. first: NFKC would turn "1½" into "11⁄2".
    s = unicodedata.normalize("NFKC", _expand_vulgar(text))
    s = s.replace("\u2044", "/")
    for ch in "▢□☐•●◦▪*":
        s = s.replace(ch, " ")
    return re.sub(r"\s+", " ", s).strip()


def _expand_vulgar(text: str) -> str:
    out = text
    for k, v in VULGAR.items():
        # "1½" -> "1 1/2"
        out = re.sub(rf"(\d){re.escape(k)}", rf"\1 {v}", out)
        out = out.replace(k, v)
    return out


def _to_fraction(token: str) -> Fraction:
    token = token.strip()
    if " " in token:
        whole, frac = token.split()
        return Fraction(int(whole)) + Fraction(frac)
    return Fraction(token)


def to_decimal(value: Fraction | float | int | str) -> Decimal:
    if isinstance(value, Fraction):
        d = Decimal(value.numerator) / Decimal(value.denominator)
    else:
        d = Decimal(str(value))
    d = d.quantize(Decimal("0.0001"))
    # normalize() alone would turn 10 into 1E+1.
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize()


@dataclass
class Quantity:
    value: Decimal | None
    rest: str
    range_text: str | None = None  # "1/2 to 1" when a range was collapsed


def parse_quantity(text: str) -> Quantity:
    """Split a leading quantity off ``text``. Ranges keep the low end."""
    s = clean_text(text)
    m = _QTY_RE.match(s)
    if m:
        a = _to_fraction(m.group("a"))
        rest = s[m.end():].strip()
        if m.group("b"):
            return Quantity(to_decimal(a), rest, m.group(0).strip())
        return Quantity(to_decimal(a), rest)
    first, _, tail = s.partition(" ")
    if first.lower() in _WORD_NUMBERS and tail:
        return Quantity(to_decimal(Fraction(_WORD_NUMBERS[first.lower()])), tail.strip())
    return Quantity(None, s)


def parse_number_cell(value) -> Decimal | None:
    """A spreadsheet quantity cell: a number, or text like "1/2" or "1 1/2"."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return to_decimal(value)
    q = parse_quantity(str(value))
    return q.value if q.value is not None and not q.rest else None


# --- Ingredient lines ---------------------------------------------------------

_NOTE_PHRASES = re.compile(
    r"\b(to taste|optional|as needed|for serving|for garnish|for frying|divided|"
    r"or more|plus more|if desired|if using)\b",
    re.I,
)
_PAREN = re.compile(r"\(([^()]*)\)")
_UNIT_TOKEN = r"(?:fl\.?\s*oz|[a-zA-Z]{1,6})\.?"
#: "/ 15g", "/3lb 5oz", "/10fl oz": the other-system duplicate after a unit.
_DUAL_UNIT = re.compile(rf"^/\s*(?:{_NUM}\s*{_UNIT_TOKEN}\s*)+")
#: "15-oz can", "12- to 16-pound turkey": a package or item size before the unit.
_SIZE_PREFIX = re.compile(
    rf"^(?:{_NUM}\s*-?\s*(?:to|-)\s*)?{_NUM}\s*-?\s*(?:oz|ounce|lb|pound|g|ml|inch|in|qt|quart)\.?\b-?\s+",
    re.I,
)
_CONTAINERS = {"can", "jar", "pkg", "box", "bag", "bottle", "envelope"}
#: Units that may come first without a quantity: "Pinch of salt".
_QTYLESS_UNITS = {"pinch", "dash", "handful"}
#: Count units that are often written after the name: "6 garlic cloves".
_TRAILING_UNITS = {"clove", "sprig", "stalk", "head", "ear"}


@dataclass
class ParsedLine:
    quantity: Decimal | None
    unit: str | None  # canonical abbreviation
    name: str
    preparation: str | None = None
    notes: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)
    raw: str = ""

    @property
    def note_text(self) -> str | None:
        return "; ".join(self.notes) or None


def parse_ingredient_line(line: str) -> ParsedLine:
    """Parse "2 cups grated sharp cheddar (8 oz), divided" style lines.

    Recognizes a leading quantity (fractions, ranges, words), an optional
    parenthesized size ("1 (15 oz) can"), a unit, the ingredient name, a
    preparation after the first comma, parentheticals and phrases like "to
    taste" as notes, and "A or B" as a substitution.
    """
    raw = clean_text(line)
    q = parse_quantity(raw)
    rest = q.rest
    notes: list[str] = []
    if q.range_text:
        notes.append(f"quantity: {q.range_text}")

    # "1 (15-oz) can beans": a size in parentheses before the unit.
    m = re.match(r"^\(([^()]*)\)\s*", rest)
    if m:
        notes.append(m.group(1).strip())
        rest = rest[m.end():]

    if q.value is not None:
        sm = _SIZE_PREFIX.match(rest)
        if sm:
            notes.append(sm.group(0).strip(" -"))
            rest = rest[sm.end():]

    unit = None
    if q.value is not None or rest[:1].isalpha():
        # "1.5kg/3lb" -> "1.5 kg /3lb": split a unit glued to the next token.
        gm = re.match(r"^([A-Za-z]{1,6}\.?)(?=/)", rest)
        if gm and (canonical_unit(gm.group(1)) or size_word(gm.group(1))):
            rest = gm.group(1) + " " + rest[gm.end():]
        words = rest.split(" ")
        for n in (2, 1):  # "fl oz" before "fl"
            if len(words) > n - 1:
                cand = " ".join(words[:n])
                cand_clean = cand.rstrip(",")
                u = canonical_unit(cand_clean)
                # "can"/"head"/"leaf" as the first word without a quantity
                # are usually part of the name ("leaf lettuce"); require a qty.
                if u and (q.value is not None or n == 2 or u in _QTYLESS_UNITS):
                    unit = u
                    rest = " ".join(words[n:])
                    break
                size = size_word(cand_clean)
                if size and n == 1 and q.value is not None:
                    notes.append(size)
                    rest = " ".join(words[1:])
                    nxt = words[1].rstrip(",") if len(words) > 1 else ""
                    if canonical_unit(nxt) and len(words) > 2:  # "6 large cloves garlic"
                        unit = canonical_unit(nxt)
                        rest = " ".join(words[2:])
                    else:
                        unit = "pc"
                    break
        rest = rest.lstrip(". ").strip()
        if rest.lower().startswith("of "):
            rest = rest[3:]
        # "28 oz can diced tomatoes": the container after a measured unit.
        first, _, tail = rest.partition(" ")
        if unit and unit not in _CONTAINERS and tail and canonical_unit(first) in _CONTAINERS:
            notes.append(first.lower())
            rest = tail
        # "1 tbsp / 15g butter": drop the metric/imperial duplicate.
        dm = _DUAL_UNIT.match(rest)
        if dm:
            notes.append(dm.group(0).strip(" /"))
            rest = rest[dm.end():]

    # Commentary after a dash, semicolon or sentence break:
    # "ham—you can find thick slices in the deli", "peppers. cut into strips".
    m_comment = re.search(r"\s*(?:—|–|\s-\s|;|\.\s+(?=[a-z]))\s*", rest)
    if m_comment and m_comment.start() > 0:
        tail = rest[m_comment.end():].strip()
        rest = rest[: m_comment.start()]
        if tail:
            notes.append(tail)
    for p in _PAREN.findall(rest):
        if p.strip():
            notes.append(p.strip())
    rest = _PAREN.sub(" ", rest)

    preparation = None
    if "," in rest:
        parts = [x.strip() for x in rest.split(",")]
        lead = []
        # "sliced, skinless chicken breast, cooked": skip pure-preparation parts.
        while len(parts) > 1 and parts[0] and all(
            w.lower() in _PREP_WORDS for w in parts[0].split()
        ):
            lead.append(parts.pop(0))
        rest = parts[0]
        prep = ", ".join(x for x in lead + parts[1:] if x)
        if prep:
            preparation = prep
    for m2 in _NOTE_PHRASES.finditer(rest):
        notes.append(m2.group(0).lower())
    rest = _NOTE_PHRASES.sub(" ", rest)
    if preparation:
        found = [m3.group(0).lower() for m3 in _NOTE_PHRASES.finditer(preparation)]
        if found:
            notes.extend(found)
            preparation = _NOTE_PHRASES.sub(" ", preparation)
            preparation = re.sub(r"\s+", " ", preparation).strip(" ,;-") or None

    name = re.sub(r"\s+", " ", rest).strip(" ,;:-")
    if unit is None and q.value is not None:
        words = name.split(" ")
        if len(words) >= 2 and canonical_unit(words[-1]) in _TRAILING_UNITS:
            unit = canonical_unit(words[-1])
            name = " ".join(words[:-1])
    name, lead_prep = split_leading_preparation(name)
    if lead_prep:
        preparation = f"{lead_prep}, {preparation}" if preparation else lead_prep
    alternatives: list[str] = []
    parts = re.split(r"\s+or\s+|\s*/\s*(?=[a-zA-Z])", name)
    if len(parts) > 1 and all(1 <= len(p.split()) <= 4 for p in parts):
        name, alternatives = parts[0].strip(), [p.strip() for p in parts[1:] if p.strip()]

    return ParsedLine(
        quantity=q.value,
        unit=unit,
        name=name,
        preparation=preparation,
        notes=[n for n in dict.fromkeys(notes) if n],
        alternatives=alternatives,
        raw=raw,
    )


_PREP_WORDS = {
    "chopped", "diced", "minced", "sliced", "grated", "shredded", "crushed", "cooked",
    "melted", "softened", "peeled", "cubed", "finely", "coarsely", "thinly", "freshly",
    "roughly", "packed", "sifted", "beaten", "drained", "rinsed", "halved", "quartered",
    "toasted", "trimmed", "julienned", "mashed", "uncooked", "thawed", "torn", "lightly",
}


def split_leading_preparation(name: str) -> tuple[str, str | None]:
    """"finely chopped fresh parsley" -> ("fresh parsley", "finely chopped")."""
    words = name.split(" ")
    i = 0
    while i < len(words) - 1 and words[i].lower().strip(",") in _PREP_WORDS:
        i += 1
    if i == 0:
        return name, None
    return " ".join(words[i:]), " ".join(w.strip(",") for w in words[:i]).lower()


def split_inline_substitution(name: str) -> tuple[str, list[str], list[str]]:
    """For a short spreadsheet ingredient cell: ``"dried apricots or cranberries(about 3/4 cup)"``
    -> name, alternatives, notes."""
    notes = [p.strip() for p in _PAREN.findall(name) if p.strip()]
    base = re.sub(r"\s+", " ", _PAREN.sub(" ", clean_text(name))).strip(" ,")
    m = re.match(r"^(.*?)\s*-\s*(\d[\d./ ]*\s*(?:oz|lb|g|ml)\.?)$", base, re.I)
    if m:  # "kidney beans-15 oz": a package size
        base = m.group(1).strip()
        notes.append(m.group(2).strip())
    parts = re.split(r"\s+or\s+", base)
    if len(parts) > 1 and all(len(p.split()) <= 4 and p for p in parts):
        return parts[0].strip(), [p.strip() for p in parts[1:]], notes
    return base, [], notes


# --- Ingredient names ---------------------------------------------------------

_KEEP_S = ("ss", "us", "is", "ous", "molasses", "hummus", "couscous", "swiss", "asparagus",
           "lentils", "grits", "oats", "greens", "brussels sprouts", "peas")


def _singular(word: str) -> str:
    w = word
    if len(w) <= 3 or w.endswith(_KEEP_S):
        return w
    if w.endswith("ies"):
        return w[:-3] + "y"
    if w.endswith(("oes", "ches", "shes", "xes")):
        return w[:-2]
    if w.endswith("ves") and w not in ("chives", "olives", "cloves"):
        return w[:-3] + "f"
    if w.endswith("s"):
        return w[:-1]
    return w


def ingredient_key(name: str) -> str:
    """Matching key for an ingredient name: lowercase, no punctuation, last word singular."""
    s = clean_text(name).lower().replace("&", " and ")
    # Fold accents (jalapeño -> jalapeno) and hyphens (red-pepper -> red pepper).
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    s = s.replace("-", " ")
    s = re.sub(r"[^a-z0-9' ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" '")
    words = s.split(" ")
    if words and words[-1]:
        words[-1] = _singular(words[-1])
    return " ".join(words)


def display_name(name: str) -> str:
    """Tidy an ingredient name for storage: cleaned, first letter capitalized."""
    s = re.sub(r"\s+", " ", clean_text(name)).strip(" ,;:-")
    return s[:1].upper() + s[1:] if s else s


@dataclass
class Resolution:
    name: str  # canonical display name to store
    match: str  # existing | alias | fuzzy | new
    suggestion: str | None = None
    score: float | None = None


class IngredientResolver:
    """Map ingredient text to a canonical name.

    Canonical names come from the database (ingredients and their aliases) and
    from the ``[ingredient_aliases]`` table in the rules file. Names that are
    not known yet are *new*; the first spelling seen becomes the proposed
    canonical name, so the same ingredient resolves the same way across files
    and across runs (``learn`` replays names from earlier drafts).

    Spelling variants with the same number of words and a similarity of at
    least ``auto_merge`` are merged ("chile powder" -> "chili powder"). Weaker
    matches (>= ``suggest``) stay new but carry a suggestion for review. The
    result for a given text does not depend on how often it was resolved.
    """

    def __init__(
        self,
        known: dict[str, str] | None = None,
        aliases: dict[str, str] | None = None,
        *,
        auto_merge: float = 93,
        suggest: float = 85,
    ):
        #: key -> canonical name of ingredients that exist in the database
        self.existing: dict[str, str] = {ingredient_key(k): v for k, v in (known or {}).items()}
        self.aliases = {ingredient_key(k): v for k, v in (aliases or {}).items()}
        #: key -> proposed canonical name of ingredients that don't exist yet
        self.new: dict[str, str] = {}
        self.auto_merge = auto_merge
        self.suggest = suggest

    def _names(self) -> dict[str, str]:
        return {**self.new, **self.existing}

    def _best(self, key: str) -> tuple[str, float] | None:
        names = self._names()
        candidates = [k for k in names if k != key]
        if not candidates:
            return None
        best = process.extractOne(key, candidates, scorer=fuzz.ratio)
        return (best[0], best[1]) if best else None

    def learn(self, name: str) -> None:
        """Remember a name proposed earlier (e.g. in another draft)."""
        key = ingredient_key(name)
        if key and key not in self.existing and key not in self.aliases:
            self.new.setdefault(key, name)

    def _compact_match(self, key: str) -> tuple[str, str] | None:
        """"bread crumbs" == "breadcrumbs": same letters, different spacing."""
        compact = key.replace(" ", "")
        for table, match in ((self.aliases, "alias"), (self.existing, "existing"), (self.new, "new")):
            for k, v in table.items():
                if k != key and k.replace(" ", "") == compact:
                    return v, match
        return None

    def resolve(self, text: str) -> Resolution:
        key = ingredient_key(text)
        if not key:
            return Resolution(display_name(text), "new")
        if key in self.aliases:
            return Resolution(self.aliases[key], "alias")
        if key in self.existing:
            return Resolution(self.existing[key], "existing")
        if key not in self.new and (cm := self._compact_match(key)):
            name, match = cm
            return Resolution(name, "fuzzy" if match == "new" else match, suggestion=name, score=100)
        best = self._best(key)
        if best is not None:
            cand, score = best
            if score >= self.auto_merge and len(cand.split()) == len(key.split()):
                canon = self._names()[cand]
                return Resolution(canon, "fuzzy", suggestion=canon, score=score)
        name = self.new.setdefault(key, display_name(text))
        if best is not None and best[1] >= self.suggest:
            return Resolution(name, "new", suggestion=self._names()[best[0]], score=best[1])
        return Resolution(name, "new")
