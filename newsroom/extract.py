"""Find company names in a headline without any predefined list (Hebrew + English, rule based).

Names are only taken from places where a company is the grammatical subject/object of a business
statement ('X raises $40M', 'acquisition of X', 'חברת X', 'מניית X', 'הנפקת X') or carries a corporate
suffix ('Acme Ltd'). Each candidate says what the caller must see before accepting it (`need`): nothing (the wording
itself says it is a company), a business context (event or sector keyword in the headline), or a business event.
"""
from __future__ import annotations
import re
from dataclasses import dataclass

from .universe import norm

MAX_PER_ARTICLE = 4


@dataclass(frozen=True)
class Candidate:
    name: str
    need: str  # "none" | "context" | "event"
    how: str


# Words that look like names but are places, institutions, titles or publisher names.
_STOP = set("""
israel israeli israelis israel-based us usa u.s u.s. uk eu un nato idf fed ftc sec doj gaza iran iranian iraq syria lebanon
china chinese russia russian ukraine europe european america american americans asia asian africa india japan germany
france britain british london paris berlin moscow beijing washington york jerusalem haifa aviv tel beersheba eilat
nasdaq nyse tase dow sp s&p wall street amazon-web ceo cfo cto coo vp ipo ai ml ipos spac q1 q2 q3 q4 h1 h2 series seed
report reports exclusive breaking why how what when who where the a an this that these those after before as for new
big top former will would could may might one two three first second last next monday tuesday wednesday thursday friday
saturday sunday january february march april may june july august september october november december
trump biden netanyahu putin harris obama zelensky netanyahu's bennett eisenkot lapid gantz herzog
themarker calcalist ctech globes ynet haaretz geektime nocamels techtime jpost times post news google-news reuters
bloomberg cnbc forbes techcrunch
""".split())
# only unambiguous corporate forms: 'Security', 'Capital', 'Energy', 'Defense' also occur in ordinary headlines
_SUFFIX = ("Ltd|Inc|Corp|Corporation|LLC|PLC|Holdings|Technologies|Pharmaceuticals|Therapeutics|Systems|Networks|Labs|"
           "Software|Semiconductors?|Robotics|Biotech")
_SUFFIX_SET = {s.lower() for s in _SUFFIX.split("|")}
_CORP_TAIL = re.compile(rf"\s+(?:Ltd|Inc|Corp|Corporation|LLC|PLC)\.?$", re.I)

_CAP = r"[A-Z][A-Za-z0-9&\-]*(?:['’]s)?"
_NAME = rf"{_CAP}(?:\s+{_CAP}){{0,3}}"
_DESCR = r"(?:(?:Israeli|Israel-based|American|US-based|[a-z][a-z\-]*)\s+){0,4}?"
_SUBJ = (r"(?:raises?\s+(?:\$|US\$|\d)|secures?\s+(?:\$|\d)|acquires?\b|to acquire\b|acquired\b|buys?\b|to buy\b|bought\b|"
         r"merges?\b|(?:files?|filed|plans?|prepares?|set)\s+(?:for\s+)?(?:an?\s+)?IPO|goes? public|to go public|"
         r"to be acquired|IPO\b|shares\b|stock\b|valuation\b|Series [A-F]\b)")
_OBJ = (r"(?:acquisition of|acquires?|acquired|acquiring|to acquire|to buy|buys|bought|stake in|investment in|invests? in|"
        r"invested in|backed by|merger with|merge with|deal with|IPO of|shares of|stock of|acquired by|bought by|takeover of)\s+")
_EN_SUBJ = re.compile(rf"(?P<n>{_NAME})\s+{_SUBJ}")
_EN_OBJ = re.compile(rf"{_OBJ}{_DESCR}(?!(?:Israeli|Israel|American|US)\b)(?P<n>{_NAME})")
_EN_SUFFIX = re.compile(rf"(?P<n>(?:{_CAP}\s+){{1,2}}(?:{_SUFFIX})\b\.?)")

_HEBREW = re.compile(r"[א-ת]")
_HNAME = r"(?P<n>[א-ת]{2,}(?: (?:החזקות|תעשיות|טכנולוגיות|השקעות|נדלן|אנרגיה|גרופ|פארמה|מערכות|סיסטמס))?|[A-Z][A-Za-z0-9]{2,})"
_HE_NAMED = re.compile(rf"(?:חברת|קבוצת|הסטארט ?אפ|סטארט ?אפ|הסטארטאפ) {_HNAME}")
_HE_SHARE = re.compile(rf"מניית {_HNAME}")
_HE_OBJ = re.compile(rf"(?:רכישת|הנפקת|מכירת|מיזוג עם|השתלטות על|הצעת רכש ל|רוכשת את|רוכש את|רכשה את|"
                     rf"נרכש(?:ת|ה)? על ידי|אקזיט ל) ?(?:חברת |ה?סטארט ?אפ |ה?סטרטאפ )?{_HNAME}")
_HE_OF = re.compile(rf"(?:הנפקה|הנפקת|רכישה|מכירה|אקזיט|מיזוג)(?: [א-ת]+){{0,2}} של {_HNAME}")
_HE_LATIN = re.compile(r"(?<![A-Za-z])(?P<n>[A-Z][A-Za-z0-9]{2,}(?: [A-Z][A-Za-z0-9]+)?)(?![A-Za-z])")
_HE_GENERIC = set("""ביטוח תעופה בנייה הייטק אשראי סייבר תקשורת חשמל ממשלתית ציבורית פרטית אם בת הנדסה נדלן מזון תרופות
ישראלית ישראלי זרה אמריקאית אמריקנית סינית גדולה קטנה חדשה מובילה שבבים רכב אחרת נוספת מסוימת גדולות קטנות פרטיות
ישראל ישראלים סטארט סטארטאפ סטרטאפ אפ הייטק טכנולוגיה טכנולוגיות בית דירה דירות קרקע נכס נכסים משרד משרדים עסק עסקים פרויקט שוק
כחצי כמעט כמה יותר עוד כל שינוע שיווק ייצור הובלה נפט גז מים כימיקלים""".split())
_PUBLISHER_TAIL = re.compile(r"\s[-–|]\s[^-–|]{2,40}$")


_ORDER = {"none": 0, "context": 1, "event": 2}


def accepted(c: Candidate, has_event: bool, has_sector: bool) -> bool:
    """Is the headline's context enough to trust this candidate as a company?"""
    return c.need == "none" or (c.need == "context" and (has_event or has_sector)) or (c.need == "event" and has_event)


def _tokens(raw: str) -> list[str]:
    toks = [re.sub(r"['’]s$", "", t) for t in raw.split()]
    while toks and toks[0].lower() in _STOP:
        toks.pop(0)
    while toks and toks[-1].lower() in _STOP:
        toks.pop()
    return toks


def _english(title: str) -> list[Candidate]:
    out: list[Candidate] = []
    for rx, how in ((_EN_SUBJ, "subject"), (_EN_OBJ, "object")):
        for m in rx.finditer(title):
            toks = _tokens(m.group("n"))
            if not toks or any(len(t) < 2 for t in toks) or (len(toks) == 1 and len(toks[0]) < 3):
                continue
            if len(toks) > 1 and how == "subject" and toks[-1].lower() not in _SUFFIX_SET:
                continue  # 'Ilan Ramon raises $5M' is a person, not a company
            out.append(Candidate(" ".join(toks), "none", how))
    for m in _EN_SUFFIX.finditer(title):
        toks = _tokens(m.group("n"))
        if len(toks) >= 2:
            out.append(Candidate(" ".join(toks).rstrip("."), "none", "suffix"))
    return out


def _hebrew_ok(name: str) -> bool:
    first = name.split()[0]
    if first.lower() in _STOP or first in _HE_GENERIC:
        return False
    if _HEBREW.match(first):
        return not (first.startswith("ה") and len(first) > 2)  # 'ההנפקה', 'הבנק': a noun, not a name
    return len(first) >= 3


def _hebrew(title: str) -> list[Candidate]:
    t = norm(title, lower=False)
    out: list[Candidate] = []
    for rx, how in ((_HE_NAMED, "חברת"), (_HE_SHARE, "מניית"), (_HE_OBJ, "deal"), (_HE_OF, "deal-of")):
        for m in rx.finditer(t):
            name = m.group("n")
            if not _hebrew_ok(name):
                continue
            latin = not _HEBREW.match(name)
            need = "none" if (latin or how == "מניית") else ("context" if how == "חברת" else "event")
            out.append(Candidate(name, need, how))
    for m in _HE_LATIN.finditer(t):  # Latin brand inside a Hebrew headline: almost always a company/product
        toks = _tokens(m.group("n"))
        if toks and len(" ".join(toks)) >= 3 and not (len(toks) == 1 and toks[0].isupper() and len(toks[0]) <= 4):
            out.append(Candidate(" ".join(toks), "event", "latin"))
    return out


def extract_companies(title: str) -> list[Candidate]:
    """Company-name candidates from a headline, best first, de-duplicated, at most MAX_PER_ARTICLE."""
    title = _PUBLISHER_TAIL.sub("", title or "")  # Google News appends ' - Publisher'
    found = _english(title) + (_hebrew(title) if _HEBREW.search(title) else [])
    best: dict[str, Candidate] = {}
    for c in found:
        name = _CORP_TAIL.sub("", c.name).strip()
        key = norm(name)
        if len(key) < 3 or key in _STOP:
            continue
        old = best.get(key)
        if old is None or _ORDER[c.need] < _ORDER[old.need]:
            best[key] = Candidate(name, c.need, c.how)
    ranked = sorted(best.values(), key=lambda c: _ORDER[c.need])
    return ranked[:MAX_PER_ARTICLE]
