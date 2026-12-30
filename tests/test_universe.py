"""Names that are also ordinary words, people or places: when is it the company?"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import score as evals  # noqa: E402


@pytest.fixture(scope="module")
def found():
    u = evals.seed_universe(ROOT)
    return lambda text: {cid for cid, _ in u.match(text)}


@pytest.mark.parametrize("text, company", [
    ("הפניקס רוכשת סוכנות ביטוח", "phoenix"),
    ("Phoenix's profit rose in the third quarter", "phoenix"),
    ("מגדל הציגה תשואה גבוהה בקרנות הפנסיה", "migdal"),
    ("כלל עברה להוביל ברווחיות בענף הביטוח", "clal"),
    ("כלל הציגה רווח של 300 מיליון שקל ברבעון", "clal"),
    ("איילון תרכוש תיק של פוליסות ביטוח", "ayalon"),
    ("לאומי רוכש 10% מחברת מזון ב-1.2 מיליארד שקל", "leumi"),
    ("תקלה באפליקציה של בנק הבינלאומי", "fibi_bank"),
    ("דוראל תקים שדה סולארי", "doral"),
    ("רווחי נאוויטס זינקו", "navitas"),
    ("פוקס פותחת עשרים חנויות אופנה", "fox"),
])
def test_the_company_is_found(found, text, company):
    assert company in found(text)


@pytest.mark.parametrize("text", [
    "נהג הפורמולה 1 פרש מהמרוץ",
    "שלג כבד באזורים הגבוהים של החרמון",
    "מבזק: רעידת אדמה הורגשה בצפון",
    "ביקור בזק של השר בוושינגטון",
    "עדן הראל התארחה בתוכנית של קבוצת רשת",
    "מפגינים חסמו את נתיבי איילון, מאות פוליסות ביטוח נבדקות",
    "הדירה במגדל היוקרה נמכרה, דיווחה חברת התיווך",
    "זה בכלל לא קשור לביטוח",
    "כלל המשק נהנה מעלייה בהכנסות",
    "המטה הלאומי חתם על עסקה של מיליארד שקל",
    "פוקס ניוז: עליות במניות",
    "טראמפ יארח את הפסגה במלון דוראל במיאמי",
    "חברת הסייבר שוכרת קומה בעזריאלי שרונה",
    "דירות חדשות סמוך למתחם הבורסה",
    "אבי מזרחי חזר מגרמניה",                       # "מניה" (share) inside "גרמניה" is not a sign of the market
    "המשרד עבר לקומה במגדל ב-30 מיליון שקל, אחרי רבעון חזק",
    "מגדל חדש ייבנה בעיר, והיזם רשם רבעון חזק",
    "מרכז לאומי חדש יוקם בהשקעה של 250 מיליון שקל",
    "לא מודעים כלל להשלכות על הנשים הפועלות בה, למרות רווח קל",
    "ארגונים הפועלים למען הסביבה הציגו דוחות",
    "Sequoia partner sells shares",
])
def test_the_ordinary_word_is_not_a_company(found, text):
    assert found(text) == set()


def test_isracard_is_not_max(found):
    assert found("ישראכרט תרכוש את בנק וואן זירו") == {"isracard"}
    assert found("מקס איט פיננסים מציגה רבעון חזק") == {"max_finance"}


def test_ashtrom_properties_is_not_also_the_group(found):
    assert found("אשטרום נכסים מכרה בניין") == {"ashtrom_properties"}
