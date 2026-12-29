"""What a headline says about a company: good news, bad news, both or neither.

Single words mislead ("won't", "approval" of a road, a "Warning Project"), so these are short phrases about a business:
its profit, its share, a contract, a purchase, layoffs, an investigation. All patterns see the text after norm():
lower case, no quotes, punctuation as spaces."""
from __future__ import annotations
import re
from dataclasses import dataclass, replace

from .universe import norm

_TAIL = re.compile(r"(?:\s[-–|]\s(?!אך|אבל|but\b)[^-–|]{2,40})+$")  # Google News appends " - Publisher"


def _any(*patterns: str) -> re.Pattern:
    """Any of these, from the start of a word. Hebrew words may carry attached prefixes."""
    return re.compile(r"(?<![א-תa-z0-9])[והבלמשכ]{0,2}(?:" + "|".join(patterns) + ")")


_GAP = r"(?: \S+){0,4}? "           # up to four words between the two halves of a phrase
_EARN_HE = r"ה?(?:רווח|רווחים|רווחיות|רווחי|הכנסות|מכירות|צמיחה)"
_EARN_EN = r"(?:profits?|revenues?|sales|earnings|income)"
_UP_HE = r"(?:זינק\w*|מזנק\w*|עלה|עלו|עלתה|קפצ?\w{0,2}|הוכפל\w*|מוכפל\w*|צמחו?|צמחה)(?![א-ת])"
_DOWN_HE = r"(?:צנחו?|צנחה|ירדו?|ירדה|נחתכ?ו?|נחתך|נפלו?|נפלה|התכווצ\w*|נשחק\w*|צללו?|צללה|נמחק\w*)(?![א-ת])"
_UP_EN = r"(?:jump\w*|surg\w+|soar\w*|r[io]se\w*|climb\w*|doubl\w+|triple\w*|grew|grows?|rall\w+|record)\b"
_DOWN_EN = r"(?:plung\w+|f[ae]ll\w*|drop\w*|slump\w*|tumbl\w+|s[ia]nks?|plummet\w*|declin\w+|shr[iau]nk\w*)\b"

_GOOD = _any(
    rf"{_EARN_HE}{_GAP}{_UP_HE}", rf"{_EARN_EN}{_GAP}{_UP_EN}", rf"record(?: \S+){{0,2}} {_EARN_EN}",
    r"(?:זינוק|עלייה|קפיצה|גידול)(?: \S+){0,4}? ב?ה?(?:רווח|הכנסות|מכירות)", r"הגדיל\w*(?: \S+){0,3} ה?רווח", r"רווחי? שיא",
    r"(?:רבעון|דוחות?|שנת) (?:חזק\w*|שיא|מצוינ\w*)", r"הרוויחה? [0-9]", r"לרווח של", r"more profitable",
    rf"(?:מניי?ת|המניה){_GAP}?(?:{_UP_HE}|(?:הגיבה )?בעליות)", rf"(?:shares?|stock) (?:price )?{_UP_EN}",
    r"\S+(?: \S+)? (?:זינקה|מזנקת|קפצה)(?: ב ?[0-9]| אחרי| לאחר| בבורסה)", r"\S+ jumps? [0-9]", r"המניה קופצת", r"הכנסות(?: \S+){0,2} זינוק", r"יותר מהוכפל", r"ביטקוין מזנק", r"המשקיעים חוגגים",
    r"(?:wins?|won|awarded|secures?|signs?|lands?)(?: \S+){0,6}? (?:contracts?|tender|deal|orders?)\b", r"to lead\b", r"selects?\b",
    r"(?:זכתה|זכה|זוכה|חתמה|קיבלה|סיפקה|תספק|תמכור)(?: \S+){0,4}? (?:חוזה|מכרז|הזמנה|הזמנות|עסקה|הסכם אספקה|בסכום|במיליו\S*)", r"הזמנה בהיקף",
    r"עסקת הענק (?:של|עם)", r"חתמה על עסק\S+", r"זכתה במכרז", r"תבצע עבודות", r"(?:תספק|יספק)(?: \S+){0,3} ב ?[0-9]", r"inks?(?: \S+){0,4} deal with", r"paper gain", r"(?:אישור|אישרה?)(?: \S+){0,3} fda", r"fda (?:approv\w+|clear\w+)", r"wins (?:\S+ )?approval", r"אור ירוק",
    r"הפוטנציאל במניית", r"תחזית אופטימית", r"(?:raises?|lifts?) (?:\S+ )?(?:guidance|outlook)", r"העלתה את התחזית",
    r"שובר\w* שיאים", r"מרחיבה את (?:צי|ה?פעילות)", r"הרווחיות(?: \S+){0,2} זינקה",
)
_BAD = _any(
    rf"{_EARN_HE}{_GAP}{_DOWN_HE}", rf"{_EARN_EN}{_GAP}{_DOWN_EN}", r"ירידה(?: \S+){0,2} ב?ה?(?:רווח|הכנסות|מכירות)", r"declining revenue",
    r"(?:ירידה|צניחה) של [0-9]+", r"הפסדים מעמיקים", r"העמיקה? את הפסדי?", r"הפסד(?:י|ים)? (?:של|של כ|ה?תייעלות)", r"עברה? להפסד", r"swings? to (?:a )?loss",
    r"loss(?:es)? (?:widen|deepen)\w*", r"חותכת? תחזית", r"מורידה תחזית", r"(?:cuts?|lowers?) (?:\S+ )?(?:guidance|outlook)",
    rf"(?:מניי?ת|המניה){_GAP}?(?:{_DOWN_HE}|צונחת|נופלת|קורסת)", rf"(?:shares?|stocks?|bitcoin) {_DOWN_EN}", r"ירידות בבורסה",
    r"(?:פותחת|נפתח\w*)(?: \S+){0,2} חקיר\w+", r"חקירות", r"חקירת רשות", r"probe\b", r"subpoenas?", r"investigat\w+", r"indictment", r"fraud",
    r"internal complaints", r"(?:הורדת|אזהרת) דירוג", r"דירוג(?: \S+){0,4} (?:להיחתך|הורד)", r"downgrad\w+", r"הקנסות", r"קנס של", r"ברבעון(?: \S+)? ירידה",
    r"תשלם(?: \S+){0,3} (?:קנס|פיצוי)", r"הטעתה", r"חדלות פירעון", r"פשיטת רגל", r"bankrupt\w*", r"insolven\w+", r"הסדר חוב", r"עיכוב הליכים",
    r"המשבר (?:של|ב\S+ מחריף)", r"(?:הגשת )?ייצוגית (?:של|נגד)", r"התביעות נערמות", r"המניה צוללת", r"התרסקו?(?![א-ת])", r"קרסה?(?: ו\S+)?(?![א-ת])", r"טעות חשבונאית", r"הטעות בהיקף", r"דורשת(?: \S+){0,3} מס\b", r"ה?צרות של", r"ההסתבכות של", r"בעיה רצינית", r"קוד אדום", r"ה?אזהרה של", r"השבתה", r"dramatic exit",
    r"רשות המסים דורשת מ(?!מייסד)\S+", r"תזרים שלילי", r"סוגרת? את (?:כל )?ה?פעילות", r"נסגרת", r"recall(?:s|ed)?\b",
)
_LAYOFFS = _any(r"מפטר\w*", r"פיטורי\w*", r"לפטר", r"יפוטרו", r"פיטרה", r"קיצוץ של(?! ריבית)", r"layoffs?", r"lay\w* off", r"laid off", r"cuts?(?: \S+){0,4} (?:jobs|workforce|staff)",
                r"cut(?: \S+){0,3} of workforce", r"job cuts", r"עובדים (?:יעזבו|בדרך הביתה)")
# layoffs in general, denied, or as somebody's opinion
_NO_LAYOFFS = _any(r"לא יהיו פיטורי\w*", r"לא תוכננו", r"חוק(?: \S+){0,3} פיטורי\w*", r"שירות פיטורי\w*", r"questions", r"says layoffs", r"blaming", r"הצעת חוק")
_BUYBACK = _any(r"רכישה (?:חוזרת|עצמית)", r"לרכישה עצמית", r"(?:תרכוש|רוכשת|רכשה|תקנה|קונה) מניות של עצמה", r"buybacks?", r"repurchas\w+")
# "Only considering it" is not a purchase yet
_MAYBE = _any(r"בוחנת?", r"בחנה", r"שוקלת?", r"במשא ומתן", r"במומ", r"במגעים", r"מגעים", r"in talks", r"consider\w*", r"weighs?", r"eyes", r"mulls?", r"ניסיון לרכוש", r"exposes", r"raises questions", r"explains")
_BUYS = _any(r"(?:רוכשת|רוכש(?![א-ת])|תרכוש|רכשה|קונה את|קנתה את|לקראת רכישת|בדרך לרכוש|בדרך לרכישת)", r"acquires?\b", r"to acquire\b", r"buys\b", r"to buy\b", r"חתם על(?: \S+){0,3} לרכישת",
             r"signs? \$?[0-9](?: \S+){0,4} deal for", r"תשלם(?: \S+){0,4} על סטארט")
_SOLD_TO = _any(r"מכרו? ל", r"נמכרה? ל", r"נמכרת ל")
_RAISES = _any(r"raises? (?:\S+ )?\$?[0-9]", r"גייסה?(?![א-ת])", r"מגייסת(?! \S+ מכירות| צוות| עובדים)", r"גיוס של")
# the headline itself shows that shares of the one raising money cannot be bought
_PRIVATE = _any(r"סט[א]?רט ?אפ\w*", r"start ?ups?", r"seed\b", r"הסיד", r"series [a-f]\b", r"סבב", r"סדרה", r"valuation", r"לפי שווי", r"ה?שווי קפץ", r"unicorn", r"יוניקורן", r"קרן", r"לקרן", r"קרנות",
                r"funds?\b", r"capital\b", r"former\b", r"יוצאי", r"בוגרי", r"נחשפת", r"months old", r"after founding", r"שהוקמה השנה", r"מייסד\w*", r"גיוס ענק", r"לקראת ה?הנפקה")
_NEW_SHARES = _any(r"תנפיק מניות", r"גיוס הון", r"public offering", r"offering of", r"בהנחה של", r"גיוס חוב", r"לגיוס חוב", r"איגרות חוב", r"אגח")
_MIXED = _any(r"אבל", r"אך", r"למרות זאת", r"but\b", r"ולמחרת", r"even as")
_UNNAMED = _any(r"חברה (?:\S+ )?ש\S+", r"הקבוצה ש\S+", r"חברת ה\S+ (?:\S+ )?(?:מ|ש)\S+", r"קבוצת ה\S+ ש\S+", r"חברת התעופה (?!\S+ חברת)", r"(?:company|firm|startup) that")
# the state, the army, sport, families, courts: good or bad for them is no reason to buy or avoid anything
_NOT_BUSINESS = _any(r"צהל", r"idf\b", r"המדינה", r"הממשלה", r"ממשלת", r"משרד ה\S+", r"משפחה", r"משפחת", r"דירות בבניין", r"רוכשי דירות", r"פנטהאוז", r"בלוטו", r"lottery",
                     r"כדורגל", r"כדורסל", r"מכבי", r"הפועל (?:תל|באר|חיפה|ירושלים|פתח)", r"ביתר", r"מאמן", r"שחקן", r"nba", r"ליגת", r"אולימפיאדה", r"מפגינים", r"כלא", r"מאסר", r"קרן \S+ מהמרת")
_ASKS = re.compile(r"\?|(?<![א-ת])(?:למה|מדוע|איך|אז מה)(?![א-ת])|^(?:how|why|what|who)\b", re.I)
_MARKET = _any(r"בורסה", r"ביטקוין", r"bitcoin", r"stocks", r"וול סטריט", r"wall street", r"בתחזית אופטימית לישראל")


@dataclass(frozen=True)
class Reading:
    tone: str        # good | bad | mixed | none
    why: str = ""    # buys | buyback | layoffs | raises | news
    market: bool = False
    private: bool = False   # the wording shows a startup, a fund or a company before its IPO
    business: bool = True
    unnamed: bool = False   # "the company that will buy ...": a business without a name


def read(title: str) -> Reading:
    r, t = _tone(title), norm(_TAIL.sub("", title or ""))
    return replace(r, private=bool(_PRIVATE.search(t)), unnamed=bool(_UNNAMED.search(t)), business=not _NOT_BUSINESS.search(t))


def _tone(title: str) -> Reading:
    raw = _TAIL.sub("", title or "")
    t = norm(raw)
    market = bool(_MARKET.search(t))
    layoffs = bool(_LAYOFFS.search(t)) and not _NO_LAYOFFS.search(t)
    good, bad = bool(_GOOD.search(t)), bool(_BAD.search(t))
    if _ASKS.search(raw) and not bad:
        return Reading("none", market=market)
    if _BUYBACK.search(t):
        return Reading("good", "buyback", market)
    if layoffs or bad:
        if good or (_MIXED.search(t) and not layoffs):
            return Reading("mixed", market=market)
        return Reading("bad", "layoffs" if layoffs else "news", market)
    if good and _MIXED.search(t):
        return Reading("mixed", market=market)
    if _MAYBE.search(t):
        return Reading("none", market=market)
    if _NEW_SHARES.search(t):
        return Reading("none", market=market)
    if _BUYS.search(t) or _SOLD_TO.search(t):
        return Reading("good", "buys", market)
    if good:
        return Reading("good", "news", market)
    if _RAISES.search(t) and not _PRIVATE.search(t):
        return Reading("good", "raises", market)
    return Reading("none", market=market)
