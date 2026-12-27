"""Automatic archiving after 48 h, and highlights (kept out of it, shown in their own grid)."""
from conftest import fill, make_article as art, uids

TWO_DAYS_AND_A_BIT = 50 * 60      # minutes


def old_news():
    return art("Teva shares jump after FDA approval", minutes_ago=TWO_DAYS_AND_A_BIT)


def archived(client):
    return client.get("/api/archive").get_json()["rows"]


def highlighted(client):
    return client.get("/api/highlights").get_json()["rows"]


def test_news_older_than_48_hours_is_archived_automatically(app, client, monkeypatch):
    old, new, noise = old_news(), art("Bezeq launches new fiber plan", minutes_ago=5), \
        art("Weather forecast: sunny weekend", minutes_ago=TWO_DAYS_AND_A_BIT)
    fill(app, monkeypatch, old, new, noise)
    assert app.store.auto_archive(48) == 1
    rows = archived(client)
    assert [r["uid"] for r in rows] == [old.uid] and rows[0]["reason"] == "auto" and rows[0]["companies"]
    assert old.uid not in uids(client) and new.uid in uids(client)
    assert noise.uid not in {r["uid"] for r in rows}                  # filtered-out items are never archived
    assert app.store.auto_archive(48) == 0                            # nothing left to move


def test_every_poll_sweeps(app, client, monkeypatch):
    old = old_news()
    fill(app, monkeypatch, old)
    assert old.uid in uids(client)                                    # saved by this poll; the sweep ran before it
    fill(app, monkeypatch, old)
    assert old.uid not in uids(client) and archived(client)[0]["reason"] == "auto"


def test_a_manual_archive_is_marked_manual(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=5)
    fill(app, monkeypatch, a)
    client.post("/api/archive", json={"uid": a.uid})
    assert archived(client)[0]["reason"] == "manual"


def test_highlighting_moves_news_to_the_side_grid_and_keeps_it_from_the_sweep(app, client, monkeypatch):
    old, other = old_news(), art("Bezeq launches new fiber plan", minutes_ago=5)
    fill(app, monkeypatch, old, other)
    assert client.post("/api/highlight", json={"uid": old.uid}).get_json()["highlighted"] == [old.uid]
    assert old.uid not in uids(client) and other.uid in uids(client)
    side = highlighted(client)
    assert [r["uid"] for r in side] == [old.uid]
    assert side[0]["companies"] and side[0]["advice"] and side[0]["highlighted_at"]
    assert app.store.auto_archive(48) == 0 and archived(client) == []   # exempt from the sweep
    fill(app, monkeypatch, old, other)                                  # and from a whole poll
    assert [r["uid"] for r in highlighted(client)] == [old.uid]


def test_unhighlighting_old_news_archives_it_and_recent_news_goes_back(app, client, monkeypatch):
    old, recent = old_news(), art("Bezeq launches new fiber plan", minutes_ago=5)
    fill(app, monkeypatch, old, recent)
    client.post("/api/highlight", json={"uids": [old.uid, recent.uid]})
    res = client.post("/api/unhighlight", json={"uids": [old.uid, recent.uid]}).get_json()
    assert res["to"] == {old.uid: "archive", recent.uid: "news"}
    assert highlighted(client) == []
    assert [r["uid"] for r in archived(client)] == [old.uid] and archived(client)[0]["reason"] == "auto"
    assert recent.uid in uids(client)
    assert client.post("/api/unhighlight", json={"uid": recent.uid}).get_json()["unhighlighted"] == []   # not highlighted any more


def test_archiving_highlighted_news_drops_the_highlight(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=5)
    fill(app, monkeypatch, a)
    client.post("/api/highlight", json={"uid": a.uid})
    client.post("/api/archive", json={"uid": a.uid})
    assert highlighted(client) == [] and [r["uid"] for r in archived(client)] == [a.uid]


def test_highlighting_archived_news_brings_it_back(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=5)
    fill(app, monkeypatch, a)
    client.post("/api/archive", json={"uid": a.uid})
    client.post("/api/highlight", json={"uid": a.uid})
    assert archived(client) == [] and [r["uid"] for r in highlighted(client)] == [a.uid]


def test_restoring_old_archived_news_highlights_it_so_the_sweep_does_not_undo_it(app, client, monkeypatch):
    old, recent = old_news(), art("Bezeq launches new fiber plan", minutes_ago=5)
    fill(app, monkeypatch, old, recent)
    app.store.auto_archive(48)
    client.post("/api/archive", json={"uid": recent.uid})
    res = client.post("/api/unarchive", json={"uids": [old.uid, recent.uid]}).get_json()
    assert res["to"] == {old.uid: "highlights", recent.uid: "news"}
    assert [r["uid"] for r in highlighted(client)] == [old.uid] and recent.uid in uids(client)
    assert app.store.auto_archive(48) == 0


def test_unknown_uids_are_ignored(client):
    assert client.post("/api/highlight", json={"uid": "nope"}).get_json()["highlighted"] == []
    assert client.post("/api/unhighlight", json={"uid": "nope"}).get_json()["unhighlighted"] == []
    assert client.post("/api/highlight", data="uid=x").status_code == 415
    assert client.post("/api/highlight", json={"uids": "x"}).status_code == 400


def test_status_tells_the_page_the_archive_age(client):
    assert client.get("/api/status").get_json()["auto_archive_hours"] == 48
