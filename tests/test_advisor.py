import json
from types import SimpleNamespace

from newsroom.advisor import Advisor, LlmAdvisor, NewsItem, RulesAdvisor
from newsroom.main import ROOT

from conftest import make_article as art


def item(title, event="general_news", companies=(), sectors=()):
    return NewsItem(title, "", event, [dict(c) for c in companies], [dict(s) for s in sectors])


NVDA = {"id": "news_nvidia", "name": "Nvidia", "relation": "direct"}
TECH = {"id": "tech", "name": "Technology & Software", "relation": "direct"}


def rules(app):
    return RulesAdvisor(app.advisor.inst)


def test_positive_news_about_a_known_company_suggests_buying_it_and_sector_etfs(app):
    adv = rules(app).advise(item("Nvidia CEO returns to his position", companies=[NVDA], sectors=[TECH]))
    assert adv.direction == "bullish" and adv.action == "buy"
    symbols = [i["symbol"] for i in adv.instruments]
    assert "NVDA" in symbols and "QQQ" in symbols                       # the stock and a tech ETF
    assert next(i for i in adv.instruments if i["symbol"] == "NVDA")["action"] == "buy"
    assert "NVDA" in adv.headline and adv.source == "rules" and 0 < adv.confidence < 0.6


def test_bad_news_is_not_a_buy(app):
    adv = rules(app).advise(item("Nvidia shares plunge after probe", companies=[NVDA], sectors=[TECH]))
    assert adv.direction == "bearish" and adv.action == "avoid"
    layoffs = rules(app).advise(item("Tipalti lays off dozens", "distress", [{"id": "x", "name": "Tipalti", "relation": "direct"}]))
    assert layoffs.direction == "bearish"


def test_deal_news_watches_rather_than_buys(app):
    adv = rules(app).advise(item("Google to acquire Wiz for $32 billion", "exit_acquisition",
                                 [{"id": "news_wiz", "name": "Wiz", "relation": "direct"}], [TECH]))
    assert adv.action == "watch"                       # cannot tell target from acquirer from a headline


def test_private_company_points_at_listed_exposure(app):
    adv = rules(app).advise(item("Anthropic files for IPO", "ipo",
                                 [{"id": "news_anthropic", "name": "Anthropic", "relation": "direct"}]))
    assert {"AMZN", "GOOGL"} <= {i["symbol"] for i in adv.instruments}
    assert all(i["action"] == "watch" for i in adv.instruments)


def test_unlinked_neutral_news_just_watches(app):
    adv = rules(app).advise(item("Something happened"))
    assert adv.action == "watch" and adv.instruments == []


def test_hebrew_headline(app):
    adv = rules(app).advise(item("טבע זינקה אחרי אישור ה-FDA", "general_news", [{"id": "teva", "name": "Teva", "relation": "direct"}]))
    assert adv.direction == "bullish" and any(i["symbol"] == "TEVA" for i in adv.instruments)


def test_every_new_relevant_article_gets_advice_and_old_ones_are_backfilled(app, monkeypatch):
    import newsroom.main as main_mod
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [art("seed", minutes_ago=500)])
    app.run_cycle()
    a = art("Teva shares jump after FDA approval", minutes_ago=2)
    monkeypatch.setattr(main_mod, "fetch_all", lambda cfg: [a])
    app.run_cycle()
    adv = app.store.advice_for([a.uid])[a.uid]
    assert adv["action"] == "buy" and any(i["symbol"] == "TEVA" for i in adv["instruments"])
    app.store.db.execute("DELETE FROM advice")
    app.store.db.commit()                                                                  # an older database
    app._backfill_advice()
    assert a.uid in app.store.advice_for([a.uid])


# ---- the Claude path, with a fake client ---------------------------------------------------------
class FakeClient:
    def __init__(self, payload=None, stop="end_turn"):
        self.calls, self.payload, self.stop = [], payload, stop
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        text = json.dumps(self.payload) if self.payload is not None else "not json"
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=text)])


GOOD = {"action": "buy", "direction": "bullish", "headline": "Buy NVDA", "rationale": "r", "risks": "k", "horizon": "weeks",
        "confidence": 0.7, "instruments": [{"symbol": "NVDA", "name": "Nvidia", "kind": "stock", "action": "buy", "market": "Nasdaq"}]}


def test_llm_advice_is_parsed_and_asks_for_structured_json(app):
    client = FakeClient(GOOD)
    adv = LlmAdvisor("claude-opus-5-5", app.advisor.inst, client).advise(item("Nvidia CEO returns", companies=[NVDA]))
    assert adv.action == "buy" and adv.source == "llm:claude-opus-5-5" and adv.confidence == 0.7
    call = client.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema" and call["model"] == "claude-opus-5-5"
    assert "NVDA" in call["messages"][0]["content"]             # known ticker passed as grounding


def test_llm_failures_fall_back_to_rules(app):
    adv = Advisor(app.cfg, ROOT)
    for bad in (FakeClient(None), FakeClient(GOOD, stop="refusal"), FakeClient({"action": "buy"})):
        adv.llm = LlmAdvisor("m", adv.inst, bad)
        out = adv.advise(item("Teva shares jump", companies=[{"id": "teva", "name": "Teva", "relation": "direct"}]))
        assert out.source == "rules"


def test_llm_budget_per_poll(app):
    adv = Advisor(app.cfg, ROOT)
    adv.llm, adv.max_llm = LlmAdvisor("m", adv.inst, FakeClient(GOOD)), 2
    adv.start_poll()
    sources = [adv.advise(item(f"t{i}")).source for i in range(4)]
    assert sources == ["llm:m", "llm:m", "rules", "rules"]
