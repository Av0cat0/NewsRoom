"""The email rules: only when a poll finds NEW relevant news; every email carries a 24h report."""
import newsroom.main as main_mod

from conftest import make_article as art


def feed(monkeypatch, articles):
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: list(articles))


def test_first_run_is_silent_then_email_only_on_new_news(app, monkeypatch):
    old = art("Bezeq launches new fiber plan", minutes_ago=300)
    feed(monkeypatch, [old])
    assert app.run_cycle() == 0 and app.notifier.sent == []               # bootstrap: no email

    feed(monkeypatch, [old])
    assert app.run_cycle() == 0 and app.notifier.sent == []               # nothing new -> no email

    breaking = art("Teva shares jump after FDA approval", minutes_ago=3)
    feed(monkeypatch, [old, breaking])
    assert app.run_cycle() == 1
    subject, text, html = app.notifier.sent[0]
    assert "Teva" in subject
    assert "Teva shares jump" in text and "Bezeq launches new fiber plan" in text   # new item + 24h report
    assert "LAST 24 HOURS" in text

    feed(monkeypatch, [old, breaking])
    app.run_cycle()
    assert len(app.notifier.sent) == 1                                     # already emailed -> not again


def test_stale_or_irrelevant_items_do_not_trigger_email(app, monkeypatch):
    feed(monkeypatch, [art("seed item about Elbit Systems", minutes_ago=500)])
    app.run_cycle()
    feed(monkeypatch, [art("Elbit Systems contract (old news)", minutes_ago=180),   # relevant but not fresh
                       art("Weather forecast: sunny weekend", minutes_ago=1),         # fresh but irrelevant
                       art("בנק ישראל הותיר את הריבית ללא שינוי", minutes_ago=1)])    # fresh, macro-only -> below trigger
    assert app.run_cycle() == 0 and app.notifier.sent == []


def test_everything_linked_is_stored_for_analysis(app, monkeypatch):
    feed(monkeypatch, [art("seed", minutes_ago=500)])
    app.run_cycle()
    a = art("Mizrahi Tefahot bank posts record profit", minutes_ago=2)
    feed(monkeypatch, [a, art("בנק ישראל הותיר את הריבית ללא שינוי", minutes_ago=2)])
    app.run_cycle()
    rows = app.store.db.execute("SELECT entity_type, entity_id, relation FROM v_news_entities WHERE uid=?", (a.uid,)).fetchall()
    got = {(r["entity_type"], r["entity_id"], r["relation"]) for r in rows}
    assert ("company", "mizrahi", "direct") in got and ("sector", "banks", "direct") in got
    macro = app.store.db.execute("SELECT COUNT(*) FROM article_sectors WHERE relation='indirect'").fetchone()[0]
    assert macro >= 1                                                       # below email threshold but still in the DB


def test_failed_send_is_retried_next_poll(app, monkeypatch):
    feed(monkeypatch, [art("seed", minutes_ago=500)])
    app.run_cycle()
    feed(monkeypatch, [art("Cellcom launches new 5G plan", minutes_ago=1)])

    def boom(*a):
        raise OSError("smtp down")
    monkeypatch.setattr(app.notifier, "send_update", boom)
    assert app.run_cycle() == 0
    monkeypatch.undo()
    feed(monkeypatch, [])
    app.notifier.send_update = lambda s, t, h: app.notifier.sent.append((s, t, h))
    assert app.run_cycle() == 1 and "Cellcom" in app.notifier.sent[0][0]


def test_templated_offerings_for_different_issuers_are_not_one_story(app, monkeypatch):
    """Titles like 'TASE upcoming bond offering: X' look alike; different issuers must each get through."""
    from newsroom.tase import upcoming_articles
    from test_tase import item, up

    feed(monkeypatch, [art("seed", minutes_ago=500)])
    app.run_cycle()
    feed(monkeypatch, [upcoming_articles(up(item("FIRSTCO", False, ["Share"])), 1.2)[0]])
    assert app.run_cycle() == 1
    feed(monkeypatch, [upcoming_articles(up(item("SECONDCO", False, ["Share"])), 1.2)[0]])
    assert app.run_cycle() == 1                      # not swallowed as a duplicate of FIRSTCO

    many = upcoming_articles(up(item("AAA", False, ["Bond"]), item("BBB", False, ["Bond"])), 1.2)
    feed(monkeypatch, many)
    app.run_cycle()
    assert "+1 more" not in app.notifier.sent[-1][1]  # report doesn't merge different issuers either


def test_company_news_has_one_row_per_company_and_article(app, monkeypatch):
    feed(monkeypatch, [art("seed", minutes_ago=500)])
    app.run_cycle()
    three = art("Bezeq, Cellcom and Elbit Systems lead the TASE rally", minutes_ago=2)
    teva1 = art("Teva shares jump after FDA approval", minutes_ago=3)
    teva2 = art("Teva announces new CEO", minutes_ago=2)
    feed(monkeypatch, [three, teva1, teva2])
    app.run_cycle()
    rows = app.store.db.execute("SELECT company_id, uid FROM company_news").fetchall()
    got = {(r["company_id"], r["uid"]) for r in rows}
    assert {("bezeq", three.uid), ("cellcom", three.uid), ("elbit", three.uid)} <= got   # 1 article, 3 companies
    assert ("teva", teva1.uid) in got and ("teva", teva2.uid) in got                      # 1 company, 2 articles
    assert len(rows) == len(got)                                                          # no duplicate pairs
    r = app.store.db.execute("SELECT * FROM company_news WHERE uid=? AND company_id='teva'", (teva1.uid,)).fetchone()
    assert r["title"] == teva1.title and r["url"] == teva1.url and r["relation"] == "direct"


def test_company_news_is_backfilled_for_older_databases(app):
    a = art("Elbit Systems wins new contract", minutes_ago=2)
    app.store.save(a, app.evaluate(a))
    app.store.db.execute("DELETE FROM company_news")
    app.store.db.commit()
    app.store._backfill_company_news()
    assert app.store.db.execute("SELECT COUNT(*) FROM company_news WHERE company_id='elbit'").fetchone()[0] == 1
