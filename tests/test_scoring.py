import sqlite3

from newsroom.scoring import normalize_score
from newsroom.storage import Store

from conftest import fill, make_article as art


def test_normalize_score_is_linear_and_bounded():
    assert normalize_score(0) == 1 and normalize_score(0.4) == 1            # never below 1
    assert normalize_score(150) == 100 and normalize_score(900) == 100      # never above 100
    assert normalize_score(75) == 50
    assert [normalize_score(x) for x in (30, 60, 90)] == [20, 40, 60]


def test_every_stored_score_is_a_whole_number_from_1_to_100(app, client, monkeypatch):
    fill(app, monkeypatch,
         art("Google to acquire Israeli cyber startup Wiz for $32 billion", minutes_ago=1),
         art("Check Point raises $200 million in new funding round", minutes_ago=2),
         art("Teva shares jump after FDA approval", minutes_ago=2),
         art("Bank of Israel keeps the interest rate unchanged", minutes_ago=2),
         art("Bezeq launches new fiber plan", minutes_ago=2, credibility=0.1))
    scores = [r["score"] for r in app.store.db.execute("SELECT score FROM articles WHERE relevant=1")]
    assert len(scores) >= 4 and all(isinstance(s, int) and 1 <= s <= 100 for s in scores)
    assert max(scores) > 40 > min(scores)                                   # the scale is actually used


def test_the_grid_shows_the_same_scale(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=2)
    fill(app, monkeypatch, a)
    row = next(r for r in client.get("/api/news").get_json()["rows"] if r["uid"] == a.uid)
    assert 1 <= row["score"] <= 100


def test_old_databases_are_rescaled_exactly_once(tmp_path):
    path = str(tmp_path / "old.db")
    s = Store(path)
    for uid, score in (("a", 150.0), ("b", 30.0), ("c", 0.5)):
        s.db.execute("INSERT INTO articles(uid,source,title,url,fetched_at,score,relevant) VALUES(?,?,?,?,?,?,1)",
                     (uid, "t", uid, "u", "2026-01-01T00:00:00+00:00", score))
    s.db.execute("INSERT INTO archived_articles(uid,archived_at,title,score) VALUES('b','2026-01-02','b',30.0)")
    s.db.execute("INSERT INTO company_news(company_id,uid,score) VALUES('teva','b',30.0)")
    s.db.execute("DELETE FROM meta WHERE key='score_scale'")                # what a database made before the 1-100 scale looks like
    s.db.commit()

    for _ in range(2):                                                      # the second open must not rescale again
        s = Store(path)
        got = {r["uid"]: r["score"] for r in s.db.execute("SELECT uid, score FROM articles")}
        assert got == {"a": 100, "b": 20, "c": 1}
        assert s.db.execute("SELECT score FROM archived_articles").fetchone()[0] == 20
        assert s.db.execute("SELECT score FROM company_news").fetchone()[0] == 20


def test_tables_from_older_versions_gain_the_new_columns_and_keep_their_rows(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)                      # the tables as the previous version created them
    old.executescript("""
        CREATE TABLE articles(uid TEXT PRIMARY KEY, source TEXT, title TEXT, url TEXT, published TEXT, fetched_at TEXT,
          event_type TEXT, score REAL, amount_usd REAL, why TEXT, relevant INTEGER DEFAULT 0,
          pending_email INTEGER DEFAULT 0, emailed_at TEXT);
        CREATE TABLE archived_articles(uid TEXT PRIMARY KEY, archived_at TEXT, title TEXT, url TEXT, source TEXT,
          published TEXT, event_type TEXT, score REAL, companies TEXT, sectors TEXT);
        INSERT INTO articles(uid,source,title,url,fetched_at,score,relevant) VALUES('a','t','x','u','2026-01-01T00:00:00+00:00',60.0,1);
        INSERT INTO archived_articles(uid,archived_at,title,score) VALUES('a','2026-01-02','x',60.0);
    """)
    old.commit()
    old.close()
    s = Store(path)
    cols = lambda t: {r["name"] for r in s.db.execute(f"PRAGMA table_info({t})")}
    assert "body" in cols("articles") and "reason" in cols("archived_articles")
    assert s.db.execute("SELECT uid, score, body FROM articles").fetchone()[:] == ("a", 40, None)
    assert s.archived_rows()[0]["uid"] == "a" and s.archived_rows()[0]["reason"] is None
