import pytest
from conftest import fill, make_article
from portfolio_fakes import FUND_HISTORY, FUND_PAGE, FakeFunder, FakeTheMarker, FakeYahoo, chart

from newsroom.portfolio.metrics import weekdays
from newsroom.portfolio.service import PortfolioService
from newsroom.web import create_app

TODAY = "2026-12-24"
DAYS = weekdays("2025-06-02", TODAY)
ramp = lambda a, b, wobble=0.0: {d: a + (b - a) * i / (len(DAYS) - 1) + (wobble if i % 2 else 0) for i, d in enumerate(DAYS)}


@pytest.fixture()
def yahoo():
    return FakeYahoo({
        "LUMI.TA": chart("LUMI.TA", "ILA", ramp(5000, 7600, 40), "Bank Leumi le-Israel B.M.", dividends={"2026-06-01": 65.0, "2026-12-02": 80.0}),
        "AAPL": chart("AAPL", "USD", ramp(200, 300, 3), "Apple Inc.", exchange="NasdaqGS"),
        "VOO": chart("VOO", "USD", ramp(500, 680, 2), "Vanguard S&P 500 ETF", kind="ETF", exchange="NYSEArca"),
        "ILS=X": chart("ILS=X", "ILS", ramp(3.6, 3.3), "USD/ILS", kind="CURRENCY"),
        "^SP500TR": chart("^SP500TR", "USD", ramp(10000, 12000, 50), "S&P 500 (TR)", kind="INDEX"),
        "^TA125.TA": chart("^TA125.TA", "ILS", ramp(3000, 4000), "TA-125", kind="INDEX"),
        "ACWI": chart("ACWI", "USD", ramp(100, 120), "ACWI", kind="ETF")},
        {"IL0006046119": ["LUMI.TA"], "US0378331005": ["AAPL"]},
        {"AAPL": {"sector": "Technology", "country": "United States", "market_cap": 4e12, "target": 330.0, "ex_dividend": "2027-02-08"},
         "LUMI.TA": {"sector": "Financial Services", "country": "Israel", "market_cap": 1.1e11},
         "VOO": {"category": "Large Blend", "sectors": {"Technology": 0.4, "Energy": 0.6}, "top": [{"symbol": "AAPL", "name": "Apple Inc", "pct": 0.08}]}})


@pytest.fixture()
def svc(app, cfg, yahoo, monkeypatch):
    path = app.store.db.execute("PRAGMA database_list").fetchone()["file"]
    s = PortfolioService(path, cfg, yahoo, FakeFunder({"fund/5122510": FUND_PAGE, "fundo/5122510": FUND_HISTORY}), FakeTheMarker(), background=False)
    monkeypatch.setattr(s, "today", lambda: TODAY)
    return s


@pytest.fixture()
def web(app, cfg, svc):
    return create_app(app.store, cfg, portfolio=svc).test_client()


def buy(web, q, qty=10, price=60, day="2025-12-24", **kw):
    inst = web.post("/api/portfolio/find", json={"q": q}).get_json()["instrument"]
    r = web.post("/api/portfolio/transaction", json={"instrument_id": inst["id"], "kind": "buy", "date": day, "qty": qty, "price": price, **kw})
    assert r.status_code == 200, r.get_json()
    return inst, r.get_json()["id"]


def summary(web, **q):
    return web.get("/api/portfolio/summary", query_string=q).get_json()


def test_page_and_empty_portfolio(web, yahoo):
    assert web.get("/portfolio").status_code == 200
    s = summary(web)
    assert s["empty"] and s["catalog"] > 0 and s["layout"] is None and yahoo.calls == []      # looking sends nothing out


def test_guards_cover_the_portfolio(web):
    assert web.post("/api/portfolio/transaction", data="x=1").status_code == 415
    assert web.get("/api/portfolio/summary", headers={"Host": "evil.example.com"}).status_code == 403
    assert web.get("/static/portfolio.js", headers={"Host": "evil.example.com"}).status_code == 403


def test_first_instrument_by_paper_number(web):
    inst, _ = buy(web, "604611", qty=100, price=60, fee=10)
    assert (inst["currency"], inst["name"]) == ("ILS", "Bank Leumi le-Israel B.M.")
    assert inst["price"] in (76.0, 76.4)                                                         # the ramp's last value, not 7600
    s = summary(web)
    h = s["headline"]
    price = inst["price"]
    assert h["value"] == pytest.approx(100 * price) and h["cost"] == pytest.approx(6010)
    assert h["unrealized"]["amount"] == pytest.approx(100 * price - 6010)
    assert h["total"]["dividends"] == pytest.approx(145.0)                                       # 0.65 + 0.80 per share
    assert h["total"]["amount"] == pytest.approx(100 * price - 6010 + 145)
    assert s["performance"]["contribution"][0]["amount"] == pytest.approx(h["total"]["amount"])
    assert s["allocation"]["sectors"] == [{"name": "Unknown", "pct": 1.0}]                       # company data arrives with the refresh


def test_totals_convert_and_switch_currency(web, svc):
    buy(web, "AAPL", qty=1, price=250)
    buy(web, "604611", qty=10, price=60)
    svc.refresh()
    ils, usd = summary(web, ccy="ILS"), summary(web, ccy="USD")
    rate = 3.3
    assert ils["headline"]["value"] == pytest.approx(usd["headline"]["value"] * rate, rel=1e-6)
    assert ils["headline"]["cost"] != pytest.approx(usd["headline"]["cost"] * rate, rel=1e-3)     # cost uses the rate of the purchase day
    assert {r["symbol"]: r["currency"] for r in ils["holdings"]} == {"AAPL": "USD", "LUMI.TA": "ILS"}
    assert sum(r["weight"] for r in ils["holdings"]) == pytest.approx(1)


def test_every_part_of_the_dashboard_is_filled(web, svc):
    for q in ("AAPL", "VOO", "604611"):
        buy(web, q, qty=5, price=60)
    svc.refresh()
    s = summary(web)
    assert s["warnings"] == []
    p, a, r, i = s["performance"], s["allocation"], s["risk"], s["income"]
    assert len(p["days"]) == len(p["value"]) == len(p["index"]) == len(p["bench_index"]) == len(p["drawdown"])
    assert p["xirr"] is not None and p["excess"] == pytest.approx(p["twr"] - p["bench_return"])
    assert sum(x["pct"] for x in a["sectors"]) == pytest.approx(1) and {x["name"] for x in a["regions"]} == {"United States", "Israel"}
    apple = next(u for u in a["underlying"] if u["symbol"] == "AAPL")
    weights = {h["symbol"]: h["weight"] for h in s["holdings"]}
    assert apple["pct"] == pytest.approx(weights["AAPL"] + 0.08 * weights["VOO"])                 # held directly and through the fund
    for k in ("sharpe", "sortino", "volatility", "beta", "var_amount"):
        assert r[k] is not None, k
    assert sum(c["share"] for c in r["contribution"]) == pytest.approx(1)
    assert i["annual"] == pytest.approx(5 * 1.45) and i["upcoming"][0]["date"] == "2027-02-08"
    assert len(i["projected"]) == 2 and i["projected"][0][0] == "2027-06"


@pytest.mark.parametrize("rng", ["1m", "3m", "6m", "ytd", "1y", "3y", "all"])
def test_a_range_adds_up(web, svc, rng):
    buy(web, "604611", qty=10, price=55, day="2025-12-01")
    s = summary(web, range=rng)["performance"]
    gain = sum(c["amount"] for c in s["contribution"])
    assert gain > 0 and s["start"] >= "2025-11-30" and s["days"][-1] == TODAY
    if rng == "all":
        assert gain == pytest.approx(summary(web)["headline"]["total"]["amount"])


def test_editing_and_deleting_a_transaction(web):
    inst, tid = buy(web, "AAPL", qty=1, price=250)
    r = web.post("/api/portfolio/transaction", json={"id": tid, "kind": "buy", "date": "2025-12-24", "qty": 3, "price": 240})
    assert r.get_json()["id"] == tid
    rows = web.get("/api/portfolio/transactions", query_string={"id": inst["id"]}).get_json()["rows"]
    assert [(x["qty"], x["price"]) for x in rows] == [(3, 240)]
    web.post("/api/portfolio/transaction/delete", json={"id": tid})
    assert summary(web)["empty"]


@pytest.mark.parametrize("change,message", [({"qty": 0}, "Quantity"), ({"qty": "abc"}, "Quantity"), ({"price": -1}, "Price"), ({"qty": "nan"}, "Quantity"),
                                            ({"date": "2027-01-01"}, "future"), ({"date": "x"}, "date"), ({"kind": "gift"}, "buy or sell"),
                                            ({"kind": "sell", "qty": 11}, "only 10")])
def test_bad_input_is_refused_with_a_reason(web, change, message):
    inst, _ = buy(web, "604611", qty=10)
    r = web.post("/api/portfolio/transaction", json={"instrument_id": inst["id"], "kind": "buy", "date": TODAY, "qty": 1, "price": 1, **change})
    assert r.status_code == 400 and message in r.get_json()["error"]


def test_a_purchase_that_covers_a_later_sale_cannot_be_deleted(web):
    inst, tid = buy(web, "604611", qty=10)
    web.post("/api/portfolio/transaction", json={"instrument_id": inst["id"], "kind": "sell", "date": TODAY, "qty": 10, "price": 76})
    assert web.post("/api/portfolio/transaction/delete", json={"id": tid}).status_code == 400
    s = summary(web)
    assert s["holdings"] == [] and s["closed"] == 1 and s["headline"]["total"]["realized"] == pytest.approx(160)


def test_import_is_safe_to_repeat(web):
    rows = [{"external_id": "T2", "symbol": "LUMI", "exchange": "TASE", "currency": "ILS", "kind": "SELL", "date": "2026-02-02", "qty": -4, "price": 70, "fee": -5},
            {"external_id": "T1", "symbol": "LUMI", "exchange": "TASE", "currency": "ILS", "kind": "BUY", "date": "2026-01-05", "qty": 10, "price": 60},
            {"external_id": "T3", "isin": "US0378331005", "currency": "USD", "kind": "BUY", "date": "2026-01-05", "qty": 2, "price": 250},
            {"external_id": "T4", "symbol": "AAPL", "currency": "EUR", "kind": "BUY", "date": "2026-01-05", "qty": 2, "price": 250},
            {"symbol": "AAPL", "kind": "BUY", "date": "2026-01-05", "qty": 2, "price": 250}]
    first = web.post("/api/portfolio/import", json={"source": "ibkr", "rows": rows}).get_json()["rows"]
    assert [r["status"] for r in first] == ["added", "added", "added", "refused", "refused"]
    assert "EUR" in first[3]["error"] and "external_id" in first[4]["error"]
    again = web.post("/api/portfolio/import", json={"source": "ibkr", "rows": rows[:3]}).get_json()["rows"]
    qty = {h["symbol"]: h["qty"] for h in summary(web)["holdings"]}
    assert qty == {"LUMI.TA": 6, "AAPL": 2} and all(r["status"] != "added" for r in again)


def test_favourites_survive_a_layout_reset_and_a_new_version(web, app, cfg, yahoo):
    buy(web, "AAPL")
    fav = lambda wid, on: web.post("/api/portfolio/favourite", json={"id": wid, "on": on}).status_code
    assert summary(web)["favourites"] == []
    assert [fav("value", True), fav("history", True), fav("value", True), fav("day", True), fav("day", False)] == [200] * 5
    web.post("/api/portfolio/layout", json={"layout": None})
    assert summary(web)["favourites"] == ["history", "value"]
    assert fav("<b>", True) == fav("value", "yes") == fav(None, True) == 400
    path = app.store.db.execute("PRAGMA database_list").fetchone()["file"]                     # a new version starts on the same database
    again = create_app(app.store, cfg, portfolio=PortfolioService(path, cfg, yahoo, FakeFunder(), FakeTheMarker(), background=False)).test_client()
    assert summary(again)["favourites"] == ["history", "value"]


def test_layout_view_columns_targets_and_cash_are_saved(web, svc):
    inst, _ = buy(web, "604611", qty=10)
    layout = [{"id": "value", "x": 0, "y": 0, "w": 3, "h": 2}]
    assert web.post("/api/portfolio/layout", json={"layout": layout}).status_code == 200
    assert web.post("/api/portfolio/layout", json={"layout": [{"id": "<b>", "x": 0, "y": 0, "w": 3, "h": 2}]}).status_code == 400
    web.post("/api/portfolio/view", json={"ccy": "USD", "bench": "ta125"})
    web.post("/api/portfolio/columns", json={"columns": ["name", "value"]})
    web.post("/api/portfolio/targets", json={"targets": {str(inst["id"]): 0.5}})
    assert web.post("/api/portfolio/targets", json={"targets": {"1": 0.8, "2": 0.4}}).status_code == 400
    web.post("/api/portfolio/cash", json={"currency": "USD", "amount": 100})
    s = summary(web)
    assert s["layout"] == layout and (s["ccy"], s["bench"], s["columns"]) == ("USD", "ta125", ["name", "value"])
    assert s["headline"]["value"] == pytest.approx(s["headline"]["holdings_value"] + 100)
    assert s["allocation"]["targets"][0]["trade"] == pytest.approx(-0.5 * s["headline"]["holdings_value"])
    web.post("/api/portfolio/layout", json={"layout": None})
    assert summary(web)["layout"] is None


def test_manual_instrument(web):
    r = web.post("/api/portfolio/manual", json={"name": "Private fund", "currency": "USD", "type": "fund", "price": 10})
    inst = r.get_json()["instrument"]
    web.post("/api/portfolio/transaction", json={"instrument_id": inst["id"], "kind": "buy", "date": "2026-12-01", "qty": 10, "price": 8})
    web.post("/api/portfolio/manual", json={"id": inst["id"], "price": 12})
    assert summary(web, ccy="USD")["headline"]["value"] == pytest.approx(120)
    assert web.post("/api/portfolio/manual", json={"name": "private  FUND", "currency": "USD", "type": "fund", "price": 1}).status_code == 400


def test_an_outage_keeps_the_last_prices_and_says_so(web, svc, yahoo):
    inst, _ = buy(web, "604611", qty=10)
    before = summary(web)["headline"]["value"]
    yahoo.down = True
    svc.store.upsert("y:LUMI.TA", history_at=None)
    svc.refresh()
    s = summary(web)
    assert s["headline"]["value"] == before and any("Leumi" in w for w in s["warnings"]) and s["holdings"][0]["stale"]
    r = web.post("/api/portfolio/find", json={"q": "MSFT"})
    assert r.status_code == 502 and "did not answer" in r.get_json()["error"]
    yahoo.down = False
    svc.refresh()
    assert summary(web)["warnings"] == []


def test_nothing_is_downloaded_for_prices_when_nothing_is_held(svc, yahoo):
    svc.catalog.refresh = lambda: None
    svc.refresh()
    assert yahoo.calls == []


def test_only_codes_leave_the_computer(web, svc, yahoo):
    buy(web, "604611", qty=1234, price=61.17)
    svc.refresh()
    assert "1234" not in str(yahoo.calls) and "61.17" not in str(yahoo.calls)


def test_price_on_a_past_day_undoes_later_splits(web, svc, yahoo):
    yahoo.charts["AAPL"] = chart("AAPL", "USD", {"2020-08-28": 100.0, "2020-08-31": 101.0, TODAY: 300}, "Apple Inc.", splits={"2020-08-31": (4, 1)})
    inst = web.post("/api/portfolio/find", json={"q": "AAPL"}).get_json()["instrument"]
    at = lambda d: web.get("/api/portfolio/price", query_string={"id": inst["id"], "date": d}).get_json()["price"]
    assert at("2020-08-28") == 400 and at("2020-08-31") == 101 and at("2019-01-01") is None


def test_news_of_held_companies(app, web, svc, monkeypatch):
    fill(app, monkeypatch, make_article("seed", minutes_ago=900))
    a = make_article("Bank Leumi reports record quarterly profit", minutes_ago=2)
    fill(app, monkeypatch, a)
    buy(web, "604611", qty=10)
    news = summary(web)["news"]
    assert news[0]["name"].startswith("Bank Leumi") and news[0]["items"][0]["title"] == a.title and news[0]["items"][0]["action"]


@pytest.mark.parametrize("name,type_,expect", [
    ("הראל מחקה (4D) S&P 500", "fund", ("VOO", "United States")), ('הראל מחקה (4A) ת"א 125', "fund", (None, "Israel")),
    ("מור מחקה NASDAQ 100", "fund", ("QQQ", "United States")), ('קסם 0A) ETF) תל גוב-כללי', "fund", (None, None))])
def test_fund_rules(svc, name, type_, expect):
    rule = svc._rule(name)
    assert (rule.get("proxy"), rule.get("region")) == expect


def test_sector_and_bond_funds(svc):
    look = lambda name: next(iter(svc.look_through({"name": name, "type": "fund", "info": {}, "currency": "ILS", "symbol": "", "id": 1})["sectors"]))
    assert look('תכלית סל (40) ת"א בנקים') == "Financial Services" and look("מור מחקה תל גוב- שקלי 2-5") == "Bonds & money market"
    assert look('הראל מחקה ת"א 125') == "Index fund, not split"


def test_ibkr_report_is_imported_once(svc, monkeypatch):
    import httpx
    from newsroom.portfolio import ibkr
    from test_portfolio_ibkr import report
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t")
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "q")

    def handler(request):
        ref = "<FlexStatementResponse><Status>Success</Status><ReferenceCode>1</ReferenceCode></FlexStatementResponse>"
        return httpx.Response(200, text=ref if request.url.path.endswith("SendRequest") else report({}))
    run = lambda: ibkr.sync(svc, httpx.Client(transport=httpx.MockTransport(handler)))
    assert run()["added"] == 1 and run()["already"] == 1


def test_tel_aviv_prices_are_marked_as_quoted_in_agorot(web):
    """The page shows and takes these prices in agorot, as the exchange quotes them; what is stored stays in shekels."""
    fund, _ = buy(web, "5122510", qty=10, price=3)
    us, _ = buy(web, "AAPL", qty=1, price=250)
    assert (fund["agorot"], us["agorot"]) == (True, False)
    assert fund["price"] == pytest.approx(3.1946)                                                # 319.46 agorot, kept as shekels
    assert {h["paper_no"] or h["symbol"]: h["agorot"] for h in summary(web)["holdings"]} == {"5122510": True, "AAPL": False}
    assert web.get("/api/portfolio/transactions", query_string={"id": fund["id"]}).get_json()["instrument"]["agorot"] is True
    rows = web.get("/api/portfolio/search", query_string={"q": "LUMI"}).get_json()["rows"]
    assert rows and rows[0]["agorot"] is True                                                    # known before the price arrives
    typed = web.post("/api/portfolio/manual", json={"name": "Private note", "currency": "ILS", "type": "fund", "price": 12}).get_json()
    assert typed["instrument"]["agorot"] is False                                                # the owner types these in shekels
