import pytest

import newsroom.main as main_mod
from newsroom.web import create_app

from conftest import make_article as art


@pytest.fixture()
def client(app, monkeypatch):
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [art("seed", minutes_ago=500)])
    app.run_cycle()
    return create_app(app.store, app.cfg).test_client()


def fill(app, monkeypatch, *articles):
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: list(articles))
    app.run_cycle()


def uids(client, url="/api/news"):
    return [r["uid"] for r in client.get(url).get_json()["rows"]]


def test_index_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and b"NewsRoom" in r.data


def test_grid_rows_have_title_company_sector_and_advice(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=2)
    fill(app, monkeypatch, a)
    row = next(r for r in client.get("/api/news").get_json()["rows"] if r["uid"] == a.uid)
    assert row["title"] == a.title and row["url"] == a.url
    assert ("Teva Pharmaceutical Industries", "direct") in [(c["name"], c["relation"]) for c in row["companies"]]
    assert any(s["name"] == "Pharma & Healthcare" for s in row["sectors"])
    assert row["advice"]["action"] == "buy"


def test_news_without_company_or_sector_is_still_listed(app, client, monkeypatch):
    a = art("Two European firms agree to a merger", minutes_ago=2)
    fill(app, monkeypatch, a)
    row = next(r for r in client.get("/api/news").get_json()["rows"] if r["uid"] == a.uid)
    assert row["companies"] == [] and row["sectors"] == []


def test_noise_is_hidden_unless_asked_for(app, client, monkeypatch):
    a = art("Weather forecast: sunny weekend", minutes_ago=2)
    fill(app, monkeypatch, a)
    assert a.uid not in uids(client)
    assert a.uid in uids(client, "/api/news?noise=1")


def test_archive_moves_the_news_to_its_own_table_and_back(app, client, monkeypatch):
    a, b = art("Teva shares jump after FDA approval", minutes_ago=2), art("Bezeq launches new fiber plan", minutes_ago=2)
    fill(app, monkeypatch, a, b)
    assert client.post("/api/archive", json={"uid": a.uid}).get_json()["archived"] == [a.uid]
    assert a.uid not in uids(client) and b.uid in uids(client)
    arch = client.get("/api/archive").get_json()["rows"]
    assert [x["uid"] for x in arch] == [a.uid] and arch[0]["companies"][0]["name"].startswith("Teva") and arch[0]["advice"]
    assert app.store.db.execute("SELECT COUNT(*) FROM archived_articles").fetchone()[0] == 1   # a separate table

    fill(app, monkeypatch, a, b)                                   # polled again: not new, stays archived
    assert a.uid not in uids(client)

    assert client.post("/api/unarchive", json={"uid": a.uid}).get_json()["restored"] == [a.uid]
    assert a.uid in uids(client) and client.get("/api/archive").get_json()["rows"] == []


def test_archiving_unknown_uid_is_ignored(client):
    assert client.post("/api/archive", json={"uid": "nope"}).get_json()["archived"] == []
    assert client.post("/api/archive", json={"uids": "x"}).status_code == 400


def test_posts_must_be_json_and_host_must_be_local(client):
    assert client.post("/api/archive", data="uid=x").status_code == 415            # form post from another site
    assert client.get("/api/news", headers={"Host": "evil.example.com"}).status_code == 403
    assert client.get("/api/news", headers={"Host": "localhost:8765"}).status_code == 200


def test_status_reports_the_last_poll(app, client, monkeypatch):
    fill(app, monkeypatch, art("Teva shares jump", minutes_ago=2))
    st = client.get("/api/status").get_json()
    assert st["last_poll"] and st["last_poll_new"] == 1 and st["poll_minutes"] == 5
