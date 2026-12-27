"""Companies that are not in the list are discovered from headlines and added to it."""
import newsroom.main as main_mod
from newsroom.extract import extract_companies
from newsroom.main import App
from newsroom.storage import Store

from conftest import make_article as art


def names(title):
    return [c.name for c in extract_companies(title)]


def test_extracts_english_and_hebrew_names():
    assert names("Anthropic files for IPO at $60 billion valuation") == ["Anthropic"]
    assert "Wiz" in names("Google to acquire Israeli cyber startup Wiz for $32 billion")
    assert names("Palo Alto Networks jumps after earnings beat") == ["Palo Alto Networks"]
    assert names("הנפקת אנתרופיק מעמידה למבחן את כלכלת ה-AI") == ["אנתרופיק"]
    assert names("חברת MongoDB רוכשת את הסטארטאפ הישראלי Firebolt")[0] == "MongoDB"


def test_people_places_and_generic_words_are_not_companies():
    assert names("Netanyahu raises concerns over the budget") == []
    assert names("Ronen Elad to acquire 82% of airline") == []             # a person
    assert names("Weather in Tel Aviv: sunny weekend") == []
    assert names("הממשלה אישרה את התקציב") == []


def test_unknown_company_is_added_and_the_article_links_to_it(app):
    assert app.universe.resolve("Anthropic") is None
    s = app.evaluate(art("Anthropic files for IPO at $60 billion valuation"))
    c = [l for l in s.links if l.kind == "company"]
    assert [(l.name, l.relation) for l in c] == [("Anthropic", "direct")]
    assert s.event_type == "ipo"
    row = app.store.db.execute("SELECT origin FROM companies WHERE name_en='Anthropic'").fetchone()
    assert row["origin"] == "news" and app.universe.resolve("Anthropic")


def test_known_company_is_not_added_twice_and_later_articles_reuse_it(app):
    app.evaluate(art("Wiz raises $100 million Series D"))
    app.evaluate(art("Wiz acquires Dazz for $450 million"))
    n = app.store.db.execute("SELECT COUNT(*) FROM companies WHERE name_en='Wiz'").fetchone()[0]
    assert n == 1
    s = app.evaluate(art("Wiz expands to Japan"))                            # no event verb needed once it is in the list
    assert any(l.name == "Wiz" for l in s.links)


def test_discovered_companies_survive_a_restart(app, tmp_path):
    app.evaluate(art("Tipalti files for IPO"))
    again = App(app.cfg, Store(str(tmp_path / "t.db")), app.notifier)
    assert again.universe.resolve("Tipalti")


def test_company_news_rows_for_new_companies(app, monkeypatch):
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [art("seed", minutes_ago=500)])
    app.run_cycle()
    a = art("Wiz acquires Dazz for $450 million", minutes_ago=2)
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [a])
    app.run_cycle()
    got = {r["company_name"] for r in app.store.db.execute("SELECT company_name FROM company_news WHERE uid=?", (a.uid,))}
    assert {"Wiz", "Dazz"} <= got


def test_the_word_startup_is_never_a_company():
    assert names("אמזון רוכשת את סטארט־אפ ה-AI הישראלי דקארט") == []     # maqaf hyphen, generic noun
    assert names("אמזון רוכשת את הסטארטאפ") == []
