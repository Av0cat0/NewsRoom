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
def _mentions(words: str) -> re.Pattern:
    """Any of these at the start of a word, so "מניה" (share) is not found inside "גרמניה" (Germany)."""
    return re.compile(f"(?<![{_HEB}a-z0-9])[והבלמשכ]{{0,2}}(?:{words})")


_CONTEXT = _mentions("|".join(["מניה", "מניית", "מניות", "בורסה", "שוק ההון", "תא 35", "תא 125", "בנק", "חברת", "קבוצת",
                               "רבעון", "דוחות", "דוח כספי", "שווי שוק", "stock", "shares", "tase", "tel aviv", "quarter",
                               "earnings", r"ltd\b", r"inc\b", "holdings", "group"]))


@dataclass(frozen=True)
class Everyday:
    """How to tell a company from the everyday word, person or place with the same name. All parts are regex pieces
    that see the text after norm(): no quotes, punctuation as spaces, lower case."""
    prefixes: str = "והבלמשכ"  # attached Hebrew letters that may precede the name
    not_after: str = ""        # words right before it that mean something else: "שמורת" (reserve) + "טבע"
    not_before: str = ""       # words right after it that mean something else: "פוקס" + "ניוז"
    needs: str = ""            # the text must also mention one of these ...
    or_company: bool = False   # ... or name another company beyond doubt
    never_with: str = ""       # the text must not mention any of these

    def regex(self, name: str) -> re.Pattern:
        behind = "".join(f"(?<!{w} )" for w in self.not_after.split("|") if w)
        ahead = f"(?! (?:{self.not_before}))" if self.not_before else ""
        if re.match(f"[{_HEB}]", name):
            prefix = f"[{self.prefixes}]{{0,2}}" if self.prefixes else ""
            return re.compile(f"(?<![{_HEB}]){behind}{prefix}{re.escape(name)}(?![{_HEB}]){ahead}")
        return re.compile(f"(?<![a-z0-9]){behind}{re.escape(name)}s?(?![a-z0-9]){ahead}")

    def fits(self, low: str, other_company: bool) -> bool:
        if self.never_with and _mentions(self.never_with).search(low):
            return False
        return not self.needs or (self.or_company and other_company) or bool(_mentions(self.needs).search(low))


_RESULTS = "רבעון|רווח|דוחות|הכנסות|דיבידנד|מניה|מניית|מניות|אנליסט|שווי שוק"
_INSURANCE = f"{_RESULTS}|ביטוח|פוליס|פנסי|קרנות|גמל|גידור|תשואה|ייצוגית"
_DEALS = "מיליון שקל|מיליארד שקל|מיליון דולר|מיליארד דולר|רוכש|רכישת|מיזוג|למכור|השקעה"

# "טבע" is also "nature", and with a prefix "מטבע" is "coin / currency". Keys are normalised names from data/universe.csv.
_EVERYDAY = {
    "טבע": Everyday("ובלש", not_after="שמורת|רשות|חוקי|פגעי|איתני|בחיק|אסון",
                    needs="תרופ|פארמה|פרמצבט|מניה|מניית|מניות|פיטור|פיטרה|מפטרת|יפוטרו|עובדי|מנכל|נוטרילון|דוחות|אנליסט|שוק ההון|בורסה|fda"),
    # banks
    "לאומי": Everyday("ובלמש", not_after="ביטוח|לביטוח|ביטחון|לביטחון|בטחון|לבטחון|פארק|גן|יום|אבל|אסון|פרויקט|מאבק|מוזיאון|שירות|חוב|מרכז|מוקד|מטה|צוות|מערך|מכון|תוכנית",
                      needs=f"בנק|{_RESULTS}|{_DEALS}"),
    "הפועלים": Everyday("ובלמש", not_before="בה |בהם|בהן|בתחום|באזור|בשטח|לחו|למען|נגד", needs=f"בנק|בהובלת|{_RESULTS}", or_company=True),
    "דיסקונט": Everyday(not_after="רשת|רשתות|חנות|חנויות|מחירי|סופר", not_before="השקעות"),
    # insurers: a person, a road, a tower and "all of"
    "הראל": Everyday("ובלמש", not_after="עדן|ירדן|שירן|מעיין|יוסי|דוד", needs=_INSURANCE, or_company=True),
    "harel": Everyday(not_after="shiran|maayan|eden", needs="insur|profit|q[1-4]|quarter|shares|stake|pension", or_company=True),
    "איילון": Everyday("ובלמש", not_after="נתיבי|בנתיבי|כביש|נתיב|עמק", needs="ביטוח|פוליס|פנסי|גמל|אלטשולר", never_with="מפגינ|הפגנ|מהומ|נחסמ|חסימ|עצורים|צמיגים"),
    "מגדל": Everyday("ולמש", not_before="היוקרה|יוקרה|בן |של |מגורים|מגוריו|משרדים|חדש|חמישי|המים|העמק|[0-9]",
                     needs=f"{_INSURANCE}|השכר|מנכל", or_company=True),
    "כלל": Everyday("ול", not_after="בדרך|דרך|מן|ללא", not_before="לא|המשק|הציבור|האוכלוס|העובדים|התושבים|האזרחים|הענף|החברות|הבנקים|הישראלים|לה[א-ת]|עובדי|ישראל|אזרחי|תושבי|וכלל",
                    needs=f"ביטוח|{_RESULTS}|{_DEALS}", or_company=True),
    "phoenix": Everyday(not_before="suns|arizona", needs=r"insur|profit|stake|valuation|shares|\bnis\b", never_with="arizona"),
    # property and energy
    "אזורים": Everyday("ולש", not_after="אילו|כמה|שני|מספר", not_before="[א-ת]+(?:ים|ות) ?", needs=f"{_RESULTS}|דירות|נדלן|יזמי|פינוי בינוי|חברת הבנייה"),
    "דוראל": Everyday(never_with="טראמפ|מיאמי|פלורידה|גולף"),
    "doral": Everyday(never_with="trump|miami|florida|golf"),
    "נופר": Everyday("ובלמש", needs=f"{_RESULTS}|אנרגי|סולאר|ייצוגית|אגירה"),
    "חברת החשמל": Everyday(not_before="הפלסטינית|הפלסטיני|המזרח|הירדנית|הלבנונית|האוקראינית|הצרפתית"),
    "עזריאלי": Everyday(not_before="שרונה"),
    "ביג": Everyday(not_before="שורט|דיל|דאטה|טק|מק|בן|ברדר|באנג|ביזנס"),
    "אשטרום": Everyday(not_before="נכסים"),
    # technology
    "פורמולה": Everyday(not_before="1|אחת|אי |e |2|3"),
    "formula": Everyday(not_before="1|one|e ", needs="systems|shares|software|matrix|magic|nasdaq"),
    "מטריקס": Everyday("ובלמש", not_after="סרטי|סרט"),
    "matrix": Everyday(not_after="the", needs="shares|software|formula|magic|israel"),
    "גילת": Everyday("ובלש", needs=f"{_RESULTS}|{_DEALS}|לווי|לוין|חוזה|הזמנה|תקשורת"),
    # consumer, telecom, transport
    "פוקס": Everyday("ובלמש", not_before="ניוז|ספורט", needs=f"{_RESULTS}|ויזל|נייקי|גמבו|אופנה|חנויות|קמעונ|קניון|ביטוח",
                     never_with="טראמפ|הבית הלבן"),
    "בזק": Everyday("ובלש", not_after="צמד|מלחמת|מבצע|תוכנית|ביקור|פשיטת|מתקפת|שער|מכירת"),
    "partner": Everyday(needs="telecom|cellular|cellcom|mobile|communications|fiber|5g|bezeq"),
    "שטראוס": Everyday(not_after="עופרה|עפרה|לעופרה|לעפרה|לוי|ריכרד|יוהאן"),
    "צים": Everyday("ובלמש", not_after="עדי|אידי|עידן|משפחת|יודי"),
    # the exchange itself, not the market ("הבורסה ננעלה בעליות") or the district ("מתחם הבורסה")
    "הבורסה": Everyday("", not_after="מתחם|למתחם|במתחם|אזור", not_before="היום|ננעל|נפתח|נסחר|בעליות|בירידות|בוול|בניו",
                       needs="יור הבורסה|מנכל הבורסה|מנכלית הבורסה|הבורסה (?:מתכננת|תרחיב|בודקת|בדרך להיות)|שעות המסחר|רפורמה במדדים"),
}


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
        return _EVERYDAY[alias].regex(alias)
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
        everyday = []
        for cid, alias, rx, weak, caps in self._pats:
            if cid in found or not rx.search(cased if caps else low):
                continue
            if (rule := _EVERYDAY.get(norm(alias))) and not caps:
                everyday.append((cid, alias, rule))
            elif has_ctx or not weak:
                found[cid] = alias
        sure = set(found)
        for cid, alias, rule in everyday:  # last, because a company named beyond doubt helps to settle these
            if cid not in found and rule.fits(low, bool(sure - {cid})):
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
