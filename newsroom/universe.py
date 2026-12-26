"""The universe of TASE-listed companies and the text matching that finds them in news."""
from __future__ import annotations
import csv
import re
from dataclasses import dataclass
from pathlib import Path

_NIQQUD = re.compile(r"[֑-ׇ]")
_PUNCT = re.compile(r"[-–—־_/.,:;()\[\]|!?*]+")  # incl. the Hebrew maqaf
_QUOTES = ("״", "׳", '"', "'", "’", "‘", "“", "”", "`")
_HEB = "א-ת"

# Weak aliases (short, ambiguous names like "Partner" or "לאומי") only count when the text also
# talks about markets/companies, so "ביטוח לאומי" or the Nova festival don't produce false hits.
_CONTEXT = re.compile(
    "|".join(["מניה", "מניית", "מניות", "בורסה", "שוק ההון", "תא 35", "תא 125", "בנק", "חברת", "קבוצת",
              "רבעון", "דוחות", "דוח כספי", "שווי שוק", "stock", "shares", "tase", "tel aviv", "quarter",
              "earnings", "ltd", "inc", "holdings", "group"]))


# A company name that is also an everyday word. "טבע" is also "nature", and with a prefix "מטבע" is "coin / currency".
# It never takes ה or מ as the company's name, is not Teva after words like "שמורת" (reserve), and only counts when the
# text also talks about the company's business.
_EVERYDAY = {"טבע": (re.compile(f"(?<![{_HEB}])(?<!שמורת )(?<!רשות )(?<!חוקי )(?<!פגעי )(?<!איתני )(?<!בחיק )(?<!אסון )[ובלש]{{0,2}}טבע(?![{_HEB}])"),
                     re.compile("תרופ|פארמה|פרמצבט|מניה|מניית|מניות|פיטור|פיטרה|מפטרת|יפוטרו|עובדי|מנכל|נוטרילון|דוחות|אנליסט|שוק ההון|בורסה|fda"))}


def norm(text: str, lower: bool = True) -> str:
    """Normalise Hebrew/English text for matching: no niqqud/quotes, punctuation -> space."""
    s = _NIQQUD.sub("", text or "")
    for q in _QUOTES:
        s = s.replace(q, "")
    s = _PUNCT.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.lower() if lower else s


def _is_caps_ticker(alias: str) -> bool:
    return alias.isascii() and alias.isupper() and len(alias) <= 5


def _alias_regex(alias: str) -> re.Pattern:
    """Whole-word match. Hebrew aliases tolerate attached prefixes (ה/ב/ל/מ/ו/ש/כ)."""
    if alias in _EVERYDAY:
        return _EVERYDAY[alias][0]
    body = re.escape(alias)
    if re.match(f"[{_HEB}]", alias):
        return re.compile(f"(?<![{_HEB}])[והבלמשכ]{{0,2}}{body}(?![{_HEB}])")
    if _is_caps_ticker(alias):
        return re.compile(f"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])")  # case-sensitive: NICE, ICL, ZIM
    return re.compile(f"(?<![a-z0-9]){body}(?:s)?(?![a-z0-9])", re.I)


@dataclass
class Company:
    id: str
    name_en: str
    name_he: str = ""
    sector_id: str | None = None
    parent_id: str | None = None
    origin: str = "seed"


class Universe:
    def __init__(self) -> None:
        self.companies: dict[str, Company] = {}
        self._pats: list[tuple[str, str, re.Pattern, bool, bool]] = []  # id, alias, regex, weak, caps

    def add(self, c: Company, aliases: list[str] = (), weak: list[str] = ()) -> None:
        self.companies[c.id] = c
        strong = [c.name_en, c.name_he, *aliases]
        for alias, is_weak in [(a, False) for a in strong] + [(a, True) for a in weak]:
            raw = norm(alias, lower=False)
            n = raw if _is_caps_ticker(raw) else raw.lower()
            if len(n) < 3:
                continue
            self._pats.append((c.id, alias, _alias_regex(n), is_weak, _is_caps_ticker(n)))

    def match(self, text: str) -> list[tuple[str, str]]:
        """Companies named in `text` -> [(company_id, alias that matched)]."""
        low, cased = norm(text), norm(text, lower=False)
        has_ctx = bool(_CONTEXT.search(low))
        found: dict[str, str] = {}
        for cid, alias, rx, weak, caps in self._pats:
            if cid in found or (weak and not has_ctx) or (alias in _EVERYDAY and not _EVERYDAY[alias][1].search(low)):
                continue
            if rx.search(cased if caps else low):
                found[cid] = alias
        return list(found.items())

    def resolve(self, name: str) -> str | None:
        """Map an issuer name (e.g. TASE short name 'BEZEQ') to a known company id."""
        low, cased = norm(name), norm(name, lower=False)
        for cid, _alias, rx, _weak, caps in self._pats:
            if rx.fullmatch(cased if caps else low) or rx.search(cased if caps else low):
                return cid
        return None

    def children(self, parent_id: str) -> list[str]:
        return [c.id for c in self.companies.values() if c.parent_id == parent_id]


def load_seed(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


_SECTOR_HINTS = [  # conservative: only names that give the sector away
    ("banks", r"\bbank\b"), ("insurance_finance", r"insur"),
    ("real_estate", r"propert|real estate|\breit\b|realty|\bland\b"),
    ("energy_oil_gas", r"\boil\b|petrol|drilling|\bgas\b"),
    ("power_renewables", r"energy|energies|solar|\bpower\b|renewable|electric"),
    ("pharma_health", r"pharma|medic|biotech|therap|\bbio\b"),
    ("tech", r"\btech|software|cyber|\bdata\b"),
    ("food_bev", r"\bfoods?\b"), ("construction_infra", r"construct|infrastructure|\bbuild"),
]


def infer_sector(name: str) -> str | None:
    n = norm(name)
    for sector, pat in _SECTOR_HINTS:
        if re.search(pat, n):
            return sector
    return None


def split_aliases(cell: str | None) -> list[str]:
    return [a.strip() for a in (cell or "").split("|") if a.strip()]
