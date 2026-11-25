from __future__ import annotations
import math
from datetime import datetime, timezone

from .classify import classify, extract_amount_usd
from .models import Article, Link, Signal

GENERAL_WEIGHT = 30  # linked to a TASE company/sector but no specific event pattern matched
# The product of weights below is capped at 150 (the scale the project started with). Stored and shown
# scores are that raw value as a share of the ceiling, on a 1-100 scale.
RAW_CEILING = 150.0


def normalize_score(raw: float) -> int:
    """Map a raw score onto 1-100. Linear, so a story's score never depends on the other stories."""
    return max(1, min(100, round(raw / RAW_CEILING * 100)))


def _amount_factor(amount: float | None) -> float:
    if not amount:
        return 1.0
    # $1M -> 1.0, $10M -> 1.15, $100M -> 1.3, $1B -> 1.45 (capped)
    return min(1.6, 1.0 + 0.15 * max(0.0, math.log10(amount / 1e6)))


def _recency_factor(pub: datetime | None) -> float:
    if pub is None:
        return 1.0
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=timezone.utc)
    hours = (datetime.now(timezone.utc) - pub).total_seconds() / 3600
    if hours <= 3:
        return 1.1
    if hours <= 24:
        return 1.0
    return max(0.5, 1.0 - (hours - 24) / 96)


def build_signal(a: Article, cfg: dict, links: list[Link]) -> Signal | None:
    """Score an article. Returns None only when it has neither a link to a TASE company/sector nor a
    recognisable business event (IPO, M&A, funding...): pure politics/crime/weather is noise.
    A story with an event but no link (e.g. a foreign IPO) is kept at a reduced score."""
    amount: float | None = None
    matched: list[str] = []
    if a.preset:
        etype, base, why = a.preset  # structured source: the event is already known
    else:
        # The headline is the reliable part; summaries often mention unrelated deals and numbers.
        res = classify(a.title)
        if res:
            amount = extract_amount_usd(a.title)
            if not links and not (res[0] in ("exit_acquisition", "ipo") or (res[0] == "funding_round" and amount)):
                return None  # no TASE link to confirm the context: Hebrew 'גיוס'/'סבב' alone also mean draft/round
        else:
            res = classify(a.text) if links else None
            if res:
                res = (res[0], res[1] * 0.85, res[2], res[3])  # summary-only match: lower confidence
        if res:
            etype, base, why, matched = res
        elif links:
            etype, base, why = "general_news", GENERAL_WEIGHT, "News touching a TASE-listed company or sector."
        else:
            return None

    low = a.text.lower()
    watch_hits = [w for w in cfg.get("watchlist", []) if w and w.lower() in low]
    boost = 1.0 + 0.25 * min(len(watch_hits), 2)
    if any(l.kind == "company" and l.relation == "direct" for l in links):
        boost *= 1.15  # a listed company is named in the story
    if not any(l.relation == "direct" for l in links):
        boost *= 0.6   # only indirect / macro links
    ev_mult = cfg.get("event_weights", {}).get(etype, 1.0)

    score = base * ev_mult * _amount_factor(amount) * a.credibility * _recency_factor(a.published) * boost
    return Signal(a, etype, normalize_score(score), links, amount, matched, watch_hits, why)
