"""Fault injection: every outside source fails in every way we can think of. The rest must carry on with the last good data."""
import httpx
import pytest
from conftest import make_article
from test_portfolio_api import buy, summary, svc, web, yahoo  # noqa: F401 - fixtures

import newsroom.main as main_mod
from newsroom import sources
from newsroom.portfolio.identify import Identifier
from newsroom.portfolio.prices import Funder, SourceError, TheMarker, Yahoo


def _raise(error):
    def handler(request):
        raise error("injected", request=request)
    return handler


def _answer(status=200, text=""):
    return lambda request: httpx.Response(status, text=text)


FAULTS = {
    "timeout": _raise(httpx.ReadTimeout), "refused": _raise(httpx.ConnectError), "cut off": _raise(httpx.RemoteProtocolError),
    "error 500": _answer(500), "blocked 403": _answer(403), "too many 429": _answer(429), "empty": _answer(),
    "web page instead of data": _answer(text="<html><body>Please verify you are human</body></html>"),
    "half an answer": _answer(text='{"chart": {"result": [{"meta": {"curr'), "null": _answer(text="null"), "list": _answer(text="[]"),
    "wrong shape": _answer(text='{"chart": {"result": [{}]}, "quotes": [null], "quoteSummary": {"result": [null]}, "finance": {"result": [null]}}'),
}
faulty = pytest.mark.parametrize("fault", FAULTS.values(), ids=FAULTS.keys())
broken = lambda fault: httpx.Client(transport=httpx.MockTransport(fault))


# ---- prices ------------------------------------------------------------------------------------------------
@faulty
@pytest.mark.parametrize("call", [
    lambda c: Yahoo(c).quote("AAPL"), lambda c: Yahoo(c).search("AAPL"), lambda c: Yahoo(c).info("AAPL"),
    lambda c: Yahoo(c).screener("ETF", "region", "us"), lambda c: Funder(c).quote("5122510"), lambda c: Funder(c).all_funds(),
    lambda c: Funder(c).all_shares(), lambda c: Funder(c).all_etfs(), lambda c: TheMarker(c).quote("5122510"),
], ids=["yahoo quote", "yahoo search", "yahoo info", "yahoo screener", "funder quote", "funder funds", "funder shares", "funder etfs", "themarker"])
def test_a_price_source_fails_cleanly(call, fault):
    """Either 'nothing here' or a SourceError, which callers know how to handle. Never a made-up value or another error."""
    try:
        assert call(broken(fault)) in (None, [], {}, (0, []))
    except SourceError:
        pass


@faulty
def test_the_portfolio_keeps_its_last_prices(web, svc, fault):  # noqa: F811
    buy(web, "604611", qty=10)
    before = summary(web)["headline"]["value"]
    healthy, svc.yahoo = svc.yahoo, Yahoo(broken(fault))
    svc.store.upsert("y:LUMI.TA", history_at=None)
    svc._refresh_prices(svc.store.held())
    s = summary(web)
    assert s["headline"]["value"] == before and any("Leumi" in w for w in s["warnings"])
    svc.yahoo = healthy
    svc._refresh_prices(svc.store.held())
    assert summary(web)["warnings"] == []


@faulty
def test_a_fund_is_still_found_when_yahoo_fails(svc, fault):  # noqa: F811
    assert Identifier(Yahoo(broken(fault)), svc.funder, svc.themarker).find("5122510").key == "f:5122510"


# ---- news --------------------------------------------------------------------------------------------------
RSS = ('<?xml version="1.0"?><rss version="2.0"><channel><title>x</title><item><title>Bezeq shares jump</title>'
       '<link>https://good.example/1</link></item></channel></rss>')


def _feeds(monkeypatch, fault):
    """Two feeds, the first of them faulty."""
    def handler(request):
        return httpx.Response(200, text=RSS) if request.url.host == "good.example" else fault(request)
    monkeypatch.setattr(sources.httpx, "Client", lambda real=httpx.Client: real(transport=httpx.MockTransport(handler)))
    return {"sources": [{"name": "bad", "url": "https://bad.example/rss"}, {"name": "good", "url": "https://good.example/rss"}]}


@faulty
def test_one_bad_feed_does_not_stop_the_others(monkeypatch, fault):
    assert [a.title for a in sources.fetch_all(_feeds(monkeypatch, fault))] == ["Bezeq shares jump"]


@faulty
def test_a_bad_answer_from_tase_does_not_stop_the_feeds(monkeypatch, fault):
    from newsroom import tase
    monkeypatch.setenv("TASE_API_KEY", "test")
    monkeypatch.setattr(tase, "_disabled", None)
    cfg = _feeds(monkeypatch, fault)
    cfg["sources"][0]["type"] = "tase_offerings"
    assert [a.title for a in sources.fetch_all(cfg)] == ["Bezeq shares jump"]


def test_a_poll_with_no_source_at_all_changes_nothing(app, monkeypatch):
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [make_article("Bezeq shares jump", minutes_ago=500)])
    app.run_cycle()
    stored = app.store.db.execute("SELECT count(*) FROM articles").fetchone()[0]
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [])
    app.run_cycle()
    assert app.store.db.execute("SELECT count(*) FROM articles").fetchone()[0] == stored and app.notifier.sent == []
