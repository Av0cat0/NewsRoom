"""Turn a news item into a suggested action ('consider buying NVDA and tech ETFs').

Two engines behind one `Advisor`:
  * RulesAdvisor - always available. newsroom/reading.py decides whether the headline is good or bad news;
    data/instruments.yaml maps companies and sectors to tickers and ETFs. It says "buy" or "avoid" only about a
    company or market that the headline names and that can be traded. Measured by evals/score_advice.py.
  * LlmAdvisor   - used when ANTHROPIC_API_KEY is set (config advice.llm: auto). Claude reads the headline and
    the linked companies/sectors and answers in a fixed JSON shape. Falls back to the rules on any failure.

Informational only; none of this is personal financial advice.
"""
from __future__ import annotations
import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .reading import read
from .universe import norm

log = logging.getLogger("newsroom.advisor")

ACTIONS = ("buy", "sell", "hold", "watch", "avoid")
DISCLAIMER = "Informational only - not personal financial advice."


@dataclass
class NewsItem:
    """What an advisor sees about one article."""
    title: str
    summary: str = ""
    event_type: str = "general_news"
    companies: list[dict] = field(default_factory=list)   # {id, name, relation}
    sectors: list[dict] = field(default_factory=list)     # {id, name, relation}


@dataclass
class Advice:
    action: str
    direction: str            # bullish | bearish | neutral
    headline: str
    instruments: list[dict]   # {symbol, name, kind, action, market}
    rationale: str
    risks: str
    horizon: str = ""
    confidence: float = 0.4
    source: str = "rules"

    def as_dict(self) -> dict:
        return asdict(self)


# ---- instruments ---------------------------------------------------------------------------------
class Instruments:
    def __init__(self, path: str | Path):
        d = {}
        try:
            with open(path, encoding="utf-8") as f:
                d = yaml.safe_load(f) or {}
        except FileNotFoundError:
            log.warning("No instruments file at %s - advice will carry no tickers.", path)
        self.companies = {norm(k): v for k, v in (d.get("companies") or {}).items()}
        # names as headlines write them -> a key of `companies`
        self.names = [(re.compile(rf"(?<![א-תa-z0-9])[ובלמש]{{0,2}}{re.escape(norm(k))}s?(?![א-תa-z0-9])"), k, norm(v))
                      for k, v in (d.get("names_in_headlines") or {}).items()]
        self.sector_etfs = d.get("sector_etfs") or {}
        self.israel_broad = d.get("israel_broad") or []

    def company(self, c: dict) -> dict | None:
        return self.companies.get(norm(c.get("id", ""))) or self.companies.get(norm(c.get("name", "")))

    def named(self, title: str) -> list[dict]:
        """Well-known companies that the headline names, also when the linker does not know them."""
        low, out = norm(title), {}
        for rx, name, key in self.names:
            if key in self.companies and rx.search(low):
                out.setdefault(key, {"id": key, "name": name, "relation": "direct"})
        return list(out.values())

    def etfs(self, sector_id: str, n: int = 2) -> list[dict]:
        return list(self.sector_etfs.get(sector_id, []))[:n]


# ---- rules ---------------------------------------------------------------------------------------
_CEO_BACK = re.compile(r"^(?!.*\bCFO\b).*(?:\bCEO\b.{0,40}\b(?:returns?|back|reinstated|comeback)\b|\b(?:returns?|back)\b.{0,20}\bas CEO\b"
                       r"|חוזר\w* לתפקיד|חוזר\w* לנהל)", re.I)
_CEO_OUT = re.compile(r"\bCEO\b.{0,40}\b(?:resigns?|steps? down|ousted|fired|quits?|departs?)\b|"
                      r"(?:מנכ\"?ל|מנכל)\w* .{0,30}(?:מתפטר|פורש|הודח)", re.I)

# event -> (label, rationale, risks)
_EVENTS: dict[str, tuple[str, str, str]] = {
    "exit_acquisition": ("M&A / exit",
        "Takeover news usually re-rates the target towards the offer price and lifts listed peers on read-across; "
        "the acquirer often dips on announcement. Work out which side the named company is on and the premium before acting.",
        "The deal may fall through or already be in the price; regulatory approval and financing risk."),
    "ipo": ("IPO / listing",
        "A large IPO is a pricing benchmark for the whole sector and often pulls peers up (or down, if it prices badly). "
        "A new listing itself usually trades erratically at first - watching the debut is cheaper than chasing it.",
        "Hot IPOs can price rich and fade; read-across to peers is a sentiment effect, not earnings."),
    "funding_round": ("Funding round",
        "Fresh capital signals investor appetite for the sector and gives the company runway; it nudges sentiment "
        "for listed peers rather than moving them much.",
        "Private-company news rarely moves listed stocks; valuations in rounds may not carry over."),
    "market_entry": ("Market entry / expansion",
        "Expansion into a new market or customer supports revenue growth, but the effect depends on size relative to the business.",
        "Announcements are cheap; wait for contracts or revenue to confirm."),
    "phase_change": ("Phase change",
        "Leadership, profitability or strategy changes can reset expectations; direction depends on the specifics.",
        "Headlines about people and pivots are noisy; check the company's own filing."),
    "distress": ("Distress",
        "Layoffs, restructuring or debt trouble signal weakness for the company and sometimes its sector; avoid catching a falling knife.",
        "Sharp moves can overshoot - distressed names also rebound on rescue news."),
    "public_offering": ("TASE offering",
        "A share offering dilutes existing holders and often pressures the price short-term; a bond offering is a yield "
        "opportunity if you like the issuer's credit. Read the prospectus terms.",
        "Pricing and demand are uncertain until the book closes."),
    "vc_fund": ("VC fund activity",
        "New venture capital raises mean more money chasing deals, which supports startup valuations and exits.",
        "Indirect effect only."),
    "general_news": ("News",
        "No clear trading catalyst in the wording - treat it as context for the companies and sectors it touches.",
        "Low-information headline."),
}


# what the headline said -> the same three texts, when they are better than the event's own
_WHY: dict[str, tuple[str, str, str]] = {
    "ceo_back": ("Leadership return", "A returning CEO usually signals continuity and a fix for whatever prompted the change; markets tend to "
                 "read it as a mild positive.",
                 "The reaction depends on why the change happened; the news may already be in the price."),
    "ceo_out": ("Leadership exit", "An unplanned CEO departure creates uncertainty about strategy and execution until a successor is named.",
                "Headlines about people are noisy; check the company's own filing."),
    "buys": ("Acquisition", "The company is buying another one, which can add growth. This is about the buyer, not the company being bought.",
             "Buyers often dip on the announcement, may overpay, and the deal can still fall through."),
    "buyback": ("Share buyback", "The company buys back its own shares, which supports the price and signals that management finds it low.",
                "A buyback after a sharp fall does not fix what caused the fall."),
    "layoffs": ("Layoffs", "Job cuts usually mean weaker demand or pressure on costs.", "Markets sometimes welcome the savings."),
    "raises": ("Funding", "Fresh capital gives the company room to grow. It is not certain from the headline that its shares can be bought.",
               "Check that the company is listed before anything else."),
}


class RulesAdvisor:
    def __init__(self, instruments: Instruments):
        self.inst = instruments

    def advise(self, n: NewsItem) -> Advice:
        label, rationale, risks = _EVENTS.get(n.event_type, _EVENTS["general_news"])
        said = read(n.title)
        tone, why = said.tone, said.why
        ceo_back = bool(_CEO_BACK.search(n.title)) and tone in ("good", "none")
        ceo_out = bool(_CEO_OUT.search(n.title)) and tone in ("bad", "none")
        if ceo_back:
            tone, why = "good", "ceo_back"
        elif ceo_out:
            tone, why = "bad", "ceo_out"
        label, rationale, risks = _WHY.get(why, (label, rationale, risks))

        direct = [c for c in n.companies if c.get("relation") == "direct"]
        known = {(self.inst.company(c) or {}).get("symbol") for c in direct}
        direct += [c for c in self.inst.named(n.title) if self.inst.company(c).get("symbol") not in known or self.inst.company(c).get("private")]
        # Nothing to buy or avoid when the headline is about a private company or names nobody. A company the app does not
        # know still counts, unless the wording shows that it is private (the owner's rule: not certain means yes).
        private = [bool((self.inst.company(c) or {}).get("private")) for c in direct]
        listed = any(self.inst.company(c) and not p for c, p in zip(direct, private, strict=True))
        # in a purchase or layoffs, "startup" usually describes somebody else
        unknown_ok = said.business and (not all(private) if private else not said.unnamed)
        tradable = said.market or listed or (unknown_ok and (why in ("buys", "layoffs") or not said.private))
        direction = {"good": "bullish", "bad": "bearish"}.get(tone, "neutral") if tradable or tone == "bad" else "neutral"

        sectors = [s for s in n.sectors if s.get("relation") == "direct"] or n.sectors
        instruments: list[dict] = []
        subject = ""
        verb = {"bullish": "buy", "bearish": "avoid", "neutral": "watch"}[direction] if tradable else "watch"
        if why == "buys":  # the buyer first: it is the one with a known share
            direct.sort(key=lambda c: not (self.inst.company(c) or {}).get("symbol"))
        for c in direct[:3]:
            info = self.inst.company(c)
            subject = subject or c["name"]
            if info and info.get("private"):
                for sym in info.get("proxies", []):
                    if any(i["symbol"] == sym for i in instruments):
                        continue
                    instruments.append({"symbol": sym, "name": f"{sym} (listed exposure; {c['name']} is private)",
                                        "kind": "stock", "action": "watch", "market": ""})
            elif info:
                instruments.append({"symbol": info["symbol"], "name": c["name"], "kind": "stock",
                                    "action": verb, "market": info.get("market", "")})
            else:
                # in a purchase, a name without a known share is usually the company being bought
                instruments.append({"symbol": "", "name": c["name"], "kind": "stock", "action": "watch" if why == "buys" and len(direct) > 1 else verb,
                                    "market": ""})
        etf_action = "watch"  # one company's news is no reason to buy or avoid a whole fund
        for s in sectors[:2]:
            if verb == "watch":
                subject = subject or s["name"]
            for e in self.inst.etfs(s.get("id", "")):
                if not any(i["symbol"] == e.get("symbol", "") and i["name"] == e["name"] for i in instruments):
                    instruments.append({"symbol": e.get("symbol", ""), "name": e["name"], "kind": "etf",
                                        "action": etf_action, "market": ""})
        instruments = instruments[:6]

        if not subject:
            subject = "the company in the headline" if tone in ("good", "bad") and not said.market else "the market"
        action = verb
        tickers = ", ".join(i["symbol"] or i["name"] for i in [i for i in instruments if i["action"] == verb][:4])
        what = {"buy": "consider buying", "avoid": "avoid / reduce", "watch": "watch"}.get(action, action)
        headline = f"{direction.capitalize()} on {subject or 'the sector'} - {label.lower()}"
        headline += f"; {what} {tickers}" if tickers else ""
        confidence = 0.3 + (0.1 if direct else 0) + (0.1 if tone in ("good", "bad") else 0)
        if n.event_type in ("exit_acquisition", "ipo", "distress") and direct:
            confidence += 0.05
        return Advice(action, direction, headline, instruments, rationale, risks, "days-weeks",
                      round(min(confidence, 0.55), 2), "rules")


# ---- LLM -----------------------------------------------------------------------------------------
_SYSTEM = """You are a markets analyst helping an individual investor in Israel triage news.
Given one headline (plus the companies and sectors our system linked to it), say what, if anything, an investor
might consider doing, and why. Rules:
- Be concrete and hedged: name tickers/ETFs only when you are confident they exist; otherwise describe the
  instrument (e.g. "TA-35 index tracker on TASE") and leave `symbol` empty.
- If the news is not actionable, say 'watch' and explain what to look for next. Do not force a trade.
- Distinguish the companies in the story (target vs acquirer, issuer vs peers) and say which one the advice is about.
- You cannot see prices or whether the news is already priced in: say so in `risks` when it matters.
- `confidence` is 0-1: how sure you are that the stated direction is right for the stated horizon.
- This is general information, not personal advice; keep the tone neutral and short."""

_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["action", "direction", "headline", "instruments", "rationale", "risks", "horizon", "confidence"],
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "direction": {"type": "string", "enum": ["bullish", "bearish", "neutral"]},
        "headline": {"type": "string"},
        "instruments": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["symbol", "name", "kind", "action", "market"],
            "properties": {"symbol": {"type": "string"}, "name": {"type": "string"},
                           "kind": {"type": "string", "enum": ["stock", "etf", "bond", "index", "other"]},
                           "action": {"type": "string", "enum": list(ACTIONS)}, "market": {"type": "string"}}}},
        "rationale": {"type": "string"}, "risks": {"type": "string"},
        "horizon": {"type": "string", "enum": ["intraday", "days", "weeks", "months"]},
        "confidence": {"type": "number"},
    },
}


class LlmAdvisor:
    def __init__(self, model: str, instruments: Instruments, client=None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        self.client, self.model, self.inst = client, model, instruments

    def _prompt(self, n: NewsItem) -> str:
        known = []
        for c in n.companies:
            info = self.inst.company(c)
            if info:
                known.append(f"{c['name']}: " + ("private (proxies " + ", ".join(info.get("proxies", [])) + ")"
                                                  if info.get("private") else f"{info['symbol']} ({info.get('market', '')})"))
        lines = [f"Headline: {n.title}", f"Detected event type: {n.event_type}"]
        if n.summary:
            lines.append(f"Summary: {n.summary[:500]}")
        lines.append("Linked companies: " + (", ".join(f"{c['name']} [{c['relation']}]" for c in n.companies) or "none"))
        lines.append("Linked sectors: " + (", ".join(f"{s['name']} [{s['relation']}]" for s in n.sectors) or "none"))
        if known:
            lines.append("Known tickers: " + "; ".join(known))
        return "\n".join(lines)

    def advise(self, n: NewsItem) -> Advice | None:
        import anthropic
        try:
            resp = self.client.messages.create(
                model=self.model, max_tokens=4000, system=_SYSTEM,
                messages=[{"role": "user", "content": self._prompt(n)}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": _SCHEMA}})
        except anthropic.APIError as exc:
            log.warning("LLM advice failed (%s); using rules.", exc)
            return None
        if resp.stop_reason == "refusal":
            return None
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            d = json.loads(text)
            action = d["action"] if d["action"] in ACTIONS else "watch"
            conf = max(0.0, min(1.0, float(d["confidence"])))
            return Advice(action, d["direction"], d["headline"].strip(), list(d["instruments"])[:8],
                          d["rationale"].strip(), d["risks"].strip(), d.get("horizon", ""), round(conf, 2),
                          f"llm:{self.model}")
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("LLM advice unreadable (%s); using rules.", exc)
            return None


# ---- facade --------------------------------------------------------------------------------------
class Advisor:
    def __init__(self, cfg: dict, root: Path):
        acfg = cfg.get("advice") or {}
        self.enabled = acfg.get("enabled", True)
        self.inst = Instruments(root / acfg.get("instruments_yaml", "data/instruments.yaml"))
        self.rules = RulesAdvisor(self.inst)
        self.llm: LlmAdvisor | None = None
        self.max_llm = int(acfg.get("max_llm_per_poll", 25))
        self._llm_left = self.max_llm
        mode = acfg.get("llm", "auto")
        if self.enabled and mode in ("auto", True, "on") and os.environ.get("ANTHROPIC_API_KEY"):
            try:
                self.llm = LlmAdvisor(acfg.get("model", "claude-opus-5-5"), self.inst)
                log.info("Advice: using %s (up to %d calls per poll), rules as fallback.", self.llm.model, self.max_llm)
            except Exception as exc:  # noqa: BLE001 - missing package etc.: rules still work
                log.warning("LLM advice unavailable (%s); using rules only.", exc)
        else:
            log.info("Advice: rule-based (set ANTHROPIC_API_KEY to have Claude write it).")

    def start_poll(self) -> None:
        self._llm_left = self.max_llm

    def advise(self, n: NewsItem, use_llm: bool = True) -> Advice:
        if self.llm and use_llm and self._llm_left > 0:
            self._llm_left -= 1
            adv = self.llm.advise(n)
            if adv:
                return adv
        return self.rules.advise(n)
