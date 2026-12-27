"""The portfolio maths. Pure functions: no network, no database, no clock (today is passed in).

Conventions
- Money is in each instrument's main unit; `Fx` converts it at the rate of the day it belongs to.
- Cost is average cost. Buy fees add to it, sell fees reduce the proceeds.
- Yahoo's price history is already adjusted for splits, so older transactions are adjusted to match.
- Daily return: buys count at the start of the day and sales and dividends at the end, so money you add or take out
  never looks like a gain: r = (value + sold + dividends) / (yesterday's value + bought) - 1.
- "Current holdings" risk figures ask how today's portfolio would have moved over the past year. They work from the
  first day; the figures about your actual record need time to build up."""
from __future__ import annotations
import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta

TRADING_DAYS = 252
RANGES = {"1m": 1, "3m": 3, "6m": 6, "ytd": None, "1y": 12, "3y": 36, "all": None}
# Falls of the S&P 500 with dividends, peak to trough (2022: calendar low). Used only to scale by beta.
CRASHES = [("2008 financial crisis", -0.553), ("2020 COVID crash", -0.338), ("2022 rate rises", -0.245)]


# ---- building blocks ---------------------------------------------------------------------------------
class Series:
    """Dated values; `at` gives the latest value on or before a day, so holidays carry the last price forward."""

    def __init__(self, points: list[tuple[str, float]]):
        points = sorted(points)
        self.dates, self.values = [p[0] for p in points], [p[1] for p in points]

    def __len__(self) -> int:
        return len(self.dates)

    def at(self, day: str) -> float | None:
        i = bisect_right(self.dates, day)
        return self.values[i - 1] if i else None

    def last(self) -> float | None:
        return self.values[-1] if self.values else None


class Fx:
    """rates: {currency: Series of units per US dollar}. Before the first known day the earliest rate is used."""

    def __init__(self, rates: dict[str, Series]):
        self.rates = rates

    def _per_usd(self, cur: str, day: str) -> float | None:
        if cur == "USD":
            return 1.0
        s = self.rates.get(cur)
        if s is None or not len(s):
            return None
        return s.at(day) or s.values[0]

    def rate(self, src: str, dst: str, day: str = "9999") -> float | None:
        if src == dst:
            return 1.0
        a, b = self._per_usd(src, day), self._per_usd(dst, day)
        return b / a if a and b else None


@dataclass
class Tx:
    date: str
    kind: str                    # buy | sell
    qty: float
    price: float
    fee: float = 0.0
    id: int | None = None


@dataclass
class Holding:
    id: int
    name: str
    currency: str
    type: str
    txs: list[Tx]
    prices: Series
    symbol: str = ""
    price: float | None = None
    prev_close: float | None = None
    price_date: str | None = None
    dividends: list[tuple[str, float]] = field(default_factory=list)
    splits: list[tuple[str, float]] = field(default_factory=list)
    info: dict = field(default_factory=dict)


def split_adjusted(txs: list[Tx], splits: list[tuple[str, float]]) -> list[Tx]:
    """Restate transactions in today's shares: a 4:1 split turns 10 @ 400 into 40 @ 100."""
    out = []
    for t in sorted(txs, key=lambda t: (t.date, t.kind != "buy", t.id or 0)):
        f = math.prod(r for d, r in splits if d > t.date)
        out.append(Tx(t.date, t.kind, t.qty * f, t.price / f, t.fee, t.id))
    return out


@dataclass
class Position:
    qty: float = 0.0
    cost: float = 0.0            # of what is still held
    realized: float = 0.0
    first_buy: str | None = None  # start of the current holding period

    @property
    def avg_cost(self) -> float | None:
        return self.cost / self.qty if self.qty else None


class OversoldError(ValueError):
    pass


def position(txs: list[Tx], convert=lambda amount, day: amount) -> Position:
    """Average-cost position from split-adjusted transactions. `convert` restates each amount in another currency at
    the rate of its own day."""
    p = Position()
    for t in txs:
        if t.kind == "buy":
            if p.qty <= 0:
                p.first_buy = t.date
            p.qty += t.qty
            p.cost += convert(t.qty * t.price + t.fee, t.date)
        else:
            if t.qty > p.qty * (1 + 1e-9) + 1e-9:
                raise OversoldError(f"Selling {t.qty:g} on {t.date}, but only {p.qty:g} were held")
            part = min(1.0, t.qty / p.qty)
            p.realized += convert(t.qty * t.price - t.fee, t.date) - p.cost * part
            p.cost -= p.cost * part
            p.qty -= t.qty
        if p.qty < 1e-9:
            p.qty = p.cost = 0.0
    return p


def xirr(flows: list[tuple[str, float]]) -> float | None:
    """Yearly rate that makes the dated flows worth zero (money in is negative). None if there is no answer."""
    if not flows or not (min(f[1] for f in flows) < 0 < max(f[1] for f in flows)):
        return None
    start = date.fromisoformat(min(f[0] for f in flows))
    years = [((date.fromisoformat(d) - start).days / 365.0, a) for d, a in flows]
    npv = lambda r: sum(a / (1 + r) ** t for t, a in years)
    lo, hi = -0.9999, 1.0
    while npv(hi) > 0 and hi < 1e6:
        hi *= 4
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def mean(x: list[float]) -> float:
    return sum(x) / len(x)


def cov(x: list[float], y: list[float]) -> float:
    mx, my = mean(x), mean(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (len(x) - 1)


def stdev(x: list[float]) -> float:
    return math.sqrt(cov(x, x))


def corr(x: list[float], y: list[float]) -> float | None:
    d = math.sqrt(cov(x, x) * cov(y, y))
    return cov(x, y) / d if d > 1e-15 else None


def beta(x: list[float], bench: list[float]) -> float | None:
    v = cov(bench, bench)
    return cov(x, bench) / v if v > 1e-15 else None


def volatility(daily: list[float]) -> float:
    return stdev(daily) * math.sqrt(TRADING_DAYS)


def sharpe(daily: list[float], risk_free: float) -> float | None:
    sd = stdev(daily)
    return (mean(daily) - risk_free / TRADING_DAYS) / sd * math.sqrt(TRADING_DAYS) if sd > 1e-12 else None


def sortino(daily: list[float], risk_free: float) -> float | None:
    rf = risk_free / TRADING_DAYS
    down = math.sqrt(sum(min(0.0, r - rf) ** 2 for r in daily) / len(daily))
    return (mean(daily) - rf) / down * math.sqrt(TRADING_DAYS) if down > 1e-12 else None


def value_at_risk(daily: list[float], level: float = 0.95) -> float:
    """The loss (positive number) that was exceeded on only 1 - level of the days."""
    s = sorted(daily)
    pos = (1 - level) * (len(s) - 1)
    lo = int(pos)
    q = s[lo] + (s[min(lo + 1, len(s) - 1)] - s[lo]) * (pos - lo)
    return max(0.0, -q)


def drawdowns(index: list[float]) -> list[float]:
    peak, out = -math.inf, []
    for v in index:
        peak = max(peak, v)
        out.append(v / peak - 1)
    return out


def months_back(day: str, months: int) -> str:
    d = date.fromisoformat(day)
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    for dd in (d.day, 30, 29, 28):
        try:
            return date(y, m + 1, dd).isoformat()
        except ValueError:
            continue
    raise AssertionError("unreachable")


def range_start(rng: str, today: str) -> str | None:
    """The day whose close is the starting point of a range; None = since the beginning."""
    if rng == "ytd":
        return f"{int(today[:4]) - 1}-12-31"
    return months_back(today, RANGES[rng]) if RANGES.get(rng) else None


def weekdays(first: str, last: str) -> list[str]:
    d, end, out = date.fromisoformat(first), date.fromisoformat(last), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


# ---- the portfolio's own record -----------------------------------------------------------------------
@dataclass
class Record:
    """Day by day, in the display currency. `index` starts at 100 on the evening before the first purchase."""
    days: list[str]
    value: list[float]
    invested: list[float]                        # money put in minus money taken out, cumulative
    returns: list[float]
    traded: list[bool]                           # did any held instrument get a new price that day?
    index: list[float]
    by_holding: dict[int, dict[str, list[float]]]    # value, buys, sells, dividends

    def index_at(self, day: str) -> float:
        i = bisect_right(self.days, day)
        return self.index[i - 1] if i else 100.0


def build_record(holdings: list[Holding], fx: Fx, ccy: str, today: str) -> Record | None:
    first = min((t.date for h in holdings for t in h.txs), default=None)
    if first is None or first > today:
        return None
    days = weekdays(first, today)
    if not days or days[-1] < today:
        days.append(today)                       # weekend: today's column still shows the latest prices
    n = len(days)
    slot = lambda day: min(bisect_left(days, day), n - 1)       # something dated on a weekend counts on the next weekday
    rates = {c: [fx.rate(c, ccy, d) for d in days] for c in {h.currency for h in holdings}}
    if missing := [c for c, r in rates.items() if None in r]:
        raise ValueError(f"no exchange rate for {', '.join(missing)}")
    by, traded = {}, [False] * n
    for h in holdings:
        txs, rate = split_adjusted(h.txs, h.splits), rates[h.currency]
        change, buys, sells, divs, value = [0.0] * n, [0.0] * n, [0.0] * n, [0.0] * n, [0.0] * n
        own: dict[int, float] = {}               # prices you traded at, by day
        for t in txs:
            i = slot(t.date)
            if t.kind == "buy":
                change[i] += t.qty
                buys[i] += (t.qty * t.price + t.fee) * rate[i]
            else:
                change[i] -= t.qty
                sells[i] += (t.qty * t.price - t.fee) * rate[i]
            own[i] = t.price
        for d, amount in h.dividends:            # paid to whoever held the share on the evening before the ex-date
            if first <= d <= today:
                held = sum(t.qty if t.kind == "buy" else -t.qty for t in txs if t.date < d)
                if held > 1e-9:
                    i = slot(d)
                    divs[i] += held * amount * rate[i]
        qty, p, price, seen, dates, closes = 0.0, 0, 0.0, False, h.prices.dates, h.prices.values
        for i, day in enumerate(days):
            fresh = False
            while p < len(dates) and dates[p] <= day:
                price, p, fresh, seen = closes[p], p + 1, True, True
            if not seen and i in own:
                price = own[i]                   # the source has no price this far back: use what was paid
            qty += change[i]
            if abs(qty) < 1e-9:
                qty = 0.0
            value[i] = qty * price * rate[i]
            traded[i] = traded[i] or (fresh and (qty > 0 or change[i] != 0))
        by[h.id] = {"value": value, "buys": buys, "sells": sells, "dividends": divs}
    total = lambda k: [sum(b[k][i] for b in by.values()) for i in range(n)]
    value, buys, sells, divs = total("value"), total("buys"), total("sells"), total("dividends")
    returns, index, invested, level, put_in = [], [], [], 100.0, 0.0
    for i in range(n):
        base = (value[i - 1] if i else 0.0) + buys[i]
        r = (value[i] + sells[i] + divs[i]) / base - 1 if base > 1e-9 else 0.0
        level *= 1 + r
        put_in += buys[i] - sells[i]
        returns.append(r)
        index.append(level)
        invested.append(put_in)
    return Record(days, value, invested, returns, traded, index, by)


def period_returns(rec: Record, today: str, bench: Series | None = None) -> list[dict]:
    """Returns by period. A period longer than the portfolio's life is left empty instead of being shortened."""
    out, eve = [], (date.fromisoformat(rec.days[0]) - timedelta(days=1)).isoformat()
    session = max((i for i, t in enumerate(rec.traded) if t), default=0)      # the last day with new prices, not a weekend
    prior = rec.days[session - 1] if session else eve
    starts = [("1 day", prior), ("1 week", (date.fromisoformat(today) - timedelta(days=7)).isoformat()), ("1 month", months_back(today, 1)),
              ("3 months", months_back(today, 3)), ("Year to date", range_start("ytd", today)), ("1 year", months_back(today, 12)),
              ("3 years, per year", months_back(today, 36)), ("Since start", eve)]
    for label, start in starts:
        ok = start >= eve
        mine = rec.index[-1] / rec.index_at(start) - 1 if ok else None      # index_at is 100 before the first day
        b0, b1 = (bench.at(start), bench.last()) if bench and len(bench) else (None, None)
        theirs = b1 / b0 - 1 if ok and b0 else None
        if "per year" in label:
            mine, theirs = (None if v is None else (1 + v) ** (1 / 3) - 1 for v in (mine, theirs))
        out.append({"label": label, "portfolio": mine, "benchmark": theirs})
    return out


def grouped_returns(rec: Record, width: int) -> list[tuple[str, float]]:
    """Compounded returns per month (width 7: YYYY-MM) or per year (width 4)."""
    out, prev = [], 100.0
    for i, d in enumerate(rec.days):
        if i + 1 == len(rec.days) or rec.days[i + 1][:width] != d[:width]:
            out.append((d[:width], rec.index[i] / prev - 1))
            prev = rec.index[i]
    return out


def rolling_year(rec: Record) -> list[tuple[str, float]]:
    out = []
    for i, d in enumerate(rec.days):
        back = months_back(d, 12)
        if back >= rec.days[0]:
            out.append((d, rec.index[i] / rec.index_at(back) - 1))
    return out


# ---- how today's holdings behave together (past year) ----------------------------------------------------
@dataclass
class Behaviour:
    days: list[str]
    daily: dict[int, list[float]]
    weekly: dict[int, list[float]]
    weights: dict[int, float]
    portfolio_daily: list[float]
    portfolio_weekly: list[float]
    week_ends: list[str]
    left_out: list[int]                           # too little price history


def behaviour(holdings: list[Holding], values: dict[int, float], fx: Fx, ccy: str, today: str, min_days: int = 60) -> Behaviour | None:
    """Daily and weekly returns of each current holding over the past year, and of today's mix of them. Weekly returns are
    used wherever holdings are compared with each other: Tel Aviv and New York close at different hours, which hides
    much of their common movement from one day to the next."""
    start = months_back(today, 12)
    held = [h for h in holdings if values.get(h.id)]
    usable, left_out = [], []
    for h in held:
        inside = sum(1 for d in h.prices.dates if start <= d <= today)
        (usable if inside >= min_days else left_out).append(h)
    if not usable:
        return None
    start = max([start] + [h.prices.dates[0] for h in usable])
    fresh = {d for h in usable for d in h.prices.dates}
    days = [d for d in weekdays(start, today) if d in fresh]
    if len(days) < 21:
        return None
    path = {h.id: [h.prices.at(d) * fx.rate(h.currency, ccy, d) for d in days] for h in usable}
    steps = lambda v: [b / a - 1 if a else 0.0 for a, b in zip(v, v[1:])]
    week = lambda d: date.fromisoformat(d).isocalendar()[:2]
    ends = [i for i, d in enumerate(days) if i + 1 == len(days) or week(days[i + 1]) != week(d)]
    total = sum(values[h.id] for h in usable)
    w = {h.id: values[h.id] / total for h in usable}
    daily = {i: steps(v) for i, v in path.items()}
    weekly = {i: steps([v[e] for e in ends]) for i, v in path.items()}
    mix = lambda r: [sum(w[i] * r[i][k] for i in r) for k in range(len(next(iter(r.values()))))]
    return Behaviour(days, daily, weekly, w, mix(daily), mix(weekly), [days[e] for e in ends], [h.id for h in left_out])


def series_steps(s: Series, days: list[str]) -> list[float] | None:
    v = [s.at(d) for d in days]
    return None if not v or None in v else [b / a - 1 for a, b in zip(v, v[1:])]


def concentration(weights: list[float]) -> dict:
    w = sorted(weights, reverse=True)
    hhi = sum(x * x for x in w)
    return {"largest": w[0], "top5": sum(w[:5]), "effective": 1 / hhi if hhi else None, "count": len(w)}
