"""Free price sources. Each provider returns a Quote in the instrument's main currency unit.

Yahoo Finance  - US and Tel Aviv shares, ETFs, indexes, currencies; prices, dividends, splits, company data.
Funder         - Israeli mutual and tracking funds, by paper number.
TheMarker      - last price only, by paper number; the fallback when Funder does not answer.
Only a symbol or a paper number is ever sent out. Adding a source (or a broker's API) means adding a class with `quote`."""
from __future__ import annotations
import html
import json
import logging
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Protocol

import httpx

log = logging.getLogger("newsroom.portfolio.prices")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
# Exchanges that quote in a hundredth of the currency: agorot, pence, South African cents.
MINOR_UNITS = {"ILA": ("ILS", 0.01), "GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01)}


def quoted_in_agorot(currency: str | None, exchange: str | None, type_: str | None) -> bool:
    """Tel Aviv quotes a unit in agorot, and so do banks and price sites. Prices are stored, and money is added up, in
    shekels: this only says how a price per unit is shown and typed. An index is in points."""
    return currency == "ILS" and exchange == "Tel Aviv" and type_ != "index"


class SourceError(Exception):
    """The source did not answer or answered with something unusable. Not the same as 'no such security'."""


@dataclass
class Quote:
    name: str
    currency: str
    price: float
    price_date: str
    type: str = "stock"                    # stock | fund | bond | index | currency
    exchange: str = ""
    symbol: str | None = None
    history: dict[str, float] = field(default_factory=dict)
    dividends: dict[str, float] = field(default_factory=dict)
    splits: dict[str, float] = field(default_factory=dict)
    info: dict = field(default_factory=dict)
    full_history: bool = False

    @property
    def prev_close(self) -> float | None:
        earlier = [d for d in self.history if d < self.price_date]
        return self.history[max(earlier)] if earlier else None


class PriceProvider(Protocol):
    def quote(self, ref: str, full: bool = True) -> Quote | None: ...   # None = this source does not know it


def _get(client: httpx.Client, url: str, **kw) -> httpx.Response:
    try:
        return client.get(url, **kw)
    except httpx.HTTPError as e:
        raise SourceError(f"{httpx.URL(url).host}: {type(e).__name__}") from e


@contextmanager
def _reading(source: str):
    """A source that answers with a web page, half an answer or another shape has failed, like one that does not answer:
    callers then keep the last good data or try the next source."""
    try:
        yield
    except (ValueError, AttributeError, KeyError, IndexError, TypeError) as e:
        raise SourceError(f"{source} sent something unreadable ({type(e).__name__})") from e


@lru_cache(maxsize=1)
def make_client() -> httpx.Client:
    """One client for every source: it is thread-safe, reuses connections, and loading certificates is slow."""
    return httpx.Client(headers=UA, timeout=15, follow_redirects=True)


# ---- Yahoo -----------------------------------------------------------------------------------------
class Yahoo:
    CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
    SEARCH = "https://query1.finance.yahoo.com/v1/finance/search"
    SUMMARY = "https://query1.finance.yahoo.com/v10/finance/quoteSummary/"
    SCREENER = "https://query1.finance.yahoo.com/v1/finance/screener"

    def __init__(self, client: httpx.Client | None = None):
        self.client = client or make_client()
        self._crumb: str | None = None
        self._crumb_lock = threading.Lock()

    @staticmethod
    def type_of(quote_type: str | None, symbol: str) -> str:
        if re.search(r"-B\d+\.TA$", symbol):          # Tel Aviv bonds are listed as "equity": BONI-B21.TA
            return "bond"
        return {"ETF": "fund", "MUTUALFUND": "fund", "INDEX": "index", "CURRENCY": "currency"}.get((quote_type or "").upper(), "stock")

    def quote(self, ref: str, full: bool = True, adjusted: bool = False) -> Quote | None:
        """`adjusted` returns prices with dividends reinvested. Used for benchmarks only: Yahoo gets it wrong for
        Tel Aviv shares (it mixes shekels and agorot), so holdings use plain prices plus the dividend list."""
        r = _get(self.client, self.CHART + httpx.URL(path=ref).raw_path.decode().lstrip("/"),
                 params={"range": "10y" if full else "1mo", "interval": "1d", "events": "div,splits"})
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise SourceError(f"Yahoo answered {r.status_code}")
        with _reading("Yahoo"):
            return self.parse_chart(r.json(), full, adjusted)

    @classmethod
    def parse_chart(cls, data: dict, full: bool, adjusted: bool = False) -> Quote | None:
        result = (data.get("chart") or {}).get("result") or []
        if not result:
            return None
        x, meta = result[0], result[0]["meta"]
        cur, factor = MINOR_UNITS.get(meta.get("currency"), (meta.get("currency"), 1))
        price = meta.get("regularMarketPrice")
        if not cur or not price:
            return None                               # e.g. 5113022.TA: Yahoo knows the code but has no price for it
        shift = meta.get("gmtoffset") or 0
        day = lambda ts: datetime.fromtimestamp(ts + shift, timezone.utc).date().isoformat()
        ind = x.get("indicators") or {}
        closes = (ind.get("quote") or [{}])[0].get("close") or []
        if adjusted:
            closes = (ind.get("adjclose") or [{}])[0].get("adjclose") or closes
        # float32 noise in the source (3827.85009765625): six significant decimals are plenty
        history = {day(t): round(c * factor, 6) for t, c in zip(x.get("timestamp") or [], closes) if c}
        events = x.get("events") or {}
        price_date = day(meta.get("regularMarketTime") or datetime.now(timezone.utc).timestamp())
        if not adjusted:
            history[price_date] = round(price * factor, 6)
        symbol = meta.get("symbol") or ""
        return Quote(
            name=html.unescape(meta.get("longName") or meta.get("shortName") or symbol), currency=cur,
            price=history.get(price_date, round(price * factor, 6)), price_date=price_date,
            type=cls.type_of(meta.get("instrumentType"), symbol), exchange=meta.get("fullExchangeName") or "", symbol=symbol,
            history=history,
            dividends={day(e["date"]): round(e["amount"] * factor, 6) for e in (events.get("dividends") or {}).values() if e.get("amount")},
            splits={day(e["date"]): e["numerator"] / e["denominator"] for e in (events.get("splits") or {}).values()
                    if e.get("numerator") and e.get("denominator")},
            full_history=full)

    def search(self, text: str) -> list[dict]:
        r = _get(self.client, self.SEARCH, params={"q": text, "quotesCount": 6, "newsCount": 0})
        if r.status_code != 200:
            raise SourceError(f"Yahoo search answered {r.status_code}")
        with _reading("Yahoo search"):
            return [q for q in r.json().get("quotes") or [] if q.get("symbol")]

    # The company-data and screener endpoints want a cookie and a matching "crumb".
    def _with_crumb(self, send) -> httpx.Response:
        for fresh in (False, True):
            with self._crumb_lock:
                if fresh or not self._crumb:
                    _get(self.client, "https://fc.yahoo.com")
                    c = _get(self.client, "https://query1.finance.yahoo.com/v1/test/getcrumb")
                    if c.status_code != 200 or not c.text:
                        raise SourceError(f"Yahoo gave no session (answered {c.status_code})")
                    self._crumb = c.text
                crumb = self._crumb
            r = send(crumb)
            if r.status_code != 401:
                return r
        return r

    def info(self, symbol: str) -> dict:
        modules = "price,summaryDetail,assetProfile,calendarEvents,financialData,topHoldings,fundProfile"
        r = self._with_crumb(lambda c: _get(self.client, self.SUMMARY + symbol, params={"modules": modules, "crumb": c}))
        if r.status_code == 404:
            return {}
        if r.status_code != 200:
            raise SourceError(f"Yahoo company data answered {r.status_code}")
        with _reading("Yahoo company data"):
            return self.parse_info(r.json())

    @staticmethod
    def parse_info(data: dict) -> dict:
        result = (data.get("quoteSummary") or {}).get("result") or []
        x = result[0] if result else {}

        def val(module: str, key: str):
            v = (x.get(module) or {}).get(key)
            if isinstance(v, dict):
                v = v.get("raw")
            return v if v not in ("", None) else None

        def day(ts):
            return datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None

        factor = MINOR_UNITS.get(val("price", "currency"), ("", 1))[1]
        target, earnings = val("financialData", "targetMeanPrice"), (x.get("calendarEvents") or {}).get("earnings") or {}
        dates = [d.get("raw") for d in earnings.get("earningsDate") or [] if d.get("raw")]
        top = x.get("topHoldings") or {}
        fees = (x.get("fundProfile") or {}).get("feesExpensesInvestment") or {}
        out = {
            "sector": val("assetProfile", "sector"), "country": val("assetProfile", "country"),
            "industry": val("assetProfile", "industry"), "market_cap": val("price", "marketCap"),   # main unit, even for .TA
            "pe": val("summaryDetail", "trailingPE"),
            "dividend_yield": val("summaryDetail", "dividendYield") or val("summaryDetail", "yield"),
            "ex_dividend": day(val("summaryDetail", "exDividendDate")), "pay_date": day(val("calendarEvents", "dividendDate")),
            "target": target * factor if target else None,
            "earnings_date": day(min(dates)) if dates else None, "earnings_estimated": bool(earnings.get("isEarningsDateEstimate")),
            "category": val("fundProfile", "categoryName"), "expense_ratio": (fees.get("annualReportExpenseRatio") or {}).get("raw"),
            "sectors": {SECTORS.get(k, k): v["raw"] for w in top.get("sectorWeightings") or [] for k, v in w.items() if v.get("raw")},
            "top": [{"symbol": h.get("symbol") or "", "name": h.get("holdingName") or h.get("symbol"), "pct": h["holdingPercent"]["raw"]}
                    for h in top.get("holdings") or [] if (h.get("holdingPercent") or {}).get("raw")],
        }
        return {k: v for k, v in out.items() if v not in (None, {}, [])}

    def screener(self, quote_type: str, field_: str, value: str, sort: str = "ticker", order: str = "ASC",
                 offset: int = 0) -> tuple[int, list[dict]]:
        body = {"size": 250, "offset": offset, "sortField": sort, "sortType": order, "quoteType": quote_type,
                "query": {"operator": "AND", "operands": [{"operator": "eq", "operands": [field_, value]}]},
                "userId": "", "userIdType": "guid"}

        def send(crumb):
            try:
                return self.client.post(self.SCREENER, params={"crumb": crumb, "lang": "en-US", "region": "US"}, json=body, timeout=40)
            except httpx.HTTPError as e:
                raise SourceError(f"Yahoo screener: {type(e).__name__}") from e
        r = self._with_crumb(send)
        if r.status_code != 200:
            raise SourceError(f"Yahoo screener answered {r.status_code}")
        with _reading("Yahoo screener"):
            res = ((r.json().get("finance") or {}).get("result") or [{}])[0]
            return res.get("total") or 0, res.get("quotes") or []


SECTORS = {"realestate": "Real Estate", "consumer_cyclical": "Consumer Cyclical", "basic_materials": "Basic Materials",
           "consumer_defensive": "Consumer Defensive", "technology": "Technology", "communication_services": "Communication Services",
           "financial_services": "Financial Services", "utilities": "Utilities", "industrials": "Industrials", "energy": "Energy",
           "healthcare": "Healthcare"}


# ---- Israeli funds -----------------------------------------------------------------------------------
def fund_currency(name: str) -> str:
    """Units are priced in agorot unless the fund's name says it is denominated in a foreign currency ('נקובה $').
    A site's "main currency" is not used: it can describe what the fund invests in rather than how it is priced."""
    if "נקוב" in name:
        if "$" in name or "דולר" in name:
            return "USD"
        if "€" in name or "אירו" in name or "יורו" in name:
            return "EUR"
    return "ILS"


class Funder:
    BASE = "https://www.funder.co.il"

    def __init__(self, client: httpx.Client | None = None):
        self.client = client or make_client()

    def _page(self, path: str) -> str | None:
        r = _get(self.client, f"{self.BASE}/{path}")
        if r.status_code == 404 or "page404" in str(r.url):
            return None
        if r.status_code != 200:
            raise SourceError(f"Funder answered {r.status_code}")
        return r.text

    def quote(self, ref: str, full: bool = True) -> Quote | None:
        page = self._page(f"fund/{ref}")
        if page is not None:
            return self.parse_fund(page, (self._page(f"fundo/{ref}") or "") if full else "", full)
        page = self._page(f"etf/{ref}")
        return self.parse_etf(page, (self._page(f"seco/{ref}/s") or "") if full else "") if page is not None else None

    @staticmethod
    def _points(page: str, var: str) -> dict[str, float]:
        m = re.search(rf"var {var}\s*=\s*(\{{\"x\":\[.*?\]\}})", page, re.S)
        try:
            return {p["c"][:10]: round(float(p["p"]) / 100, 6) for p in json.loads(m.group(1))["x"] if p.get("p")} if m else {}
        except (ValueError, KeyError, TypeError) as e:
            raise SourceError(f"Funder changed its page ({var})") from e

    @classmethod
    def parse_fund(cls, page: str, history_page: str, full: bool) -> Quote | None:
        m = re.search(r"var fundData\s*=\s*\{\"x\":\s*\[", page)
        if not m:
            raise SourceError("Funder changed its page (fundData)")
        try:
            d, _ = json.JSONDecoder(strict=False).raw_decode(page, m.end())
        except ValueError as e:
            raise SourceError("Funder changed its page (fundData)") from e
        price = d.get("sellPrice") or d.get("buyPrice")
        if not price:
            return None
        history = {**cls._points(page, "fundGraphData"), **cls._points(history_page, "tStockData2")}
        day = str(d.get("lastUpdate") or "")[:10] or (max(history) if history else datetime.now().date().isoformat())
        price = history[day] = round(price / 100, 6)
        name = (d.get("fundLongName") or d.get("fundName") or "").strip()
        fee = (d.get("nihol") or 0) + (d.get("nemanut") or 0)
        return Quote(name=name, currency=fund_currency(name), price=price, price_date=day, type="fund", exchange="Tel Aviv",
                     history=history, info={"expense_ratio": round(fee / 100, 6), "category": (d.get("kotertAlStr") or "").strip()},
                     full_history=full and bool(history_page))

    @classmethod
    def parse_etf(cls, page: str, history_page: str = "") -> Quote | None:
        title = re.search(r"<title>(.*?)</title>", page, re.S)
        history = {}
        if m := re.search(r'id="tStockDataRaw"[^>]*>(.*?)</textarea>', history_page, re.S):
            try:                                          # rows of [dd/mm/yyyy, change %, close, volume, ...]
                for row in json.loads(html.unescape(m.group(1))):
                    d, mth, y = row[0].split("/")
                    history[f"{y}-{mth}-{d}"] = round(float(row[2]) / 100, 6)
            except (ValueError, IndexError, TypeError) as e:
                raise SourceError("Funder changed its page (tStockDataRaw)") from e
        history.update(cls._points(page, "fundGraphData"))
        if not history:
            return None
        name, day = html.unescape(title.group(1)).strip() if title else "", max(history)
        return Quote(name=name, currency=fund_currency(name), price=history[day], price_date=day, type="fund", exchange="Tel Aviv",
                     history=history, full_history=True)

    def all_funds(self) -> list[tuple[str, str]]:
        page = self._page("allInOne")
        rows = re.findall(r"name=\"fundIDlist\[\]\" value=\"(\d{5,8})\" aria-label=\"([^\"]*)\"", page or "")
        if len(rows) < 100:
            raise SourceError("Funder's fund list is empty or changed")
        return [(n, re.sub(r"\s+", " ", html.unescape(name)).strip()) for n, name in rows]

    def _list(self, path: str, var: str) -> list[dict]:
        page = self._page(path) or ""
        m = re.search(rf"var {var}\s*=\s*", page)
        try:
            data, _ = json.JSONDecoder(strict=False).raw_decode(page, m.end())
            rows = data["x"] if isinstance(data, dict) else data
        except (AttributeError, ValueError, KeyError) as e:
            raise SourceError(f"Funder changed its page ({var})") from e
        if len(rows) < 100:
            raise SourceError(f"Funder's {path} is empty or changed")
        return rows

    def all_shares(self) -> list[tuple[str, str, float]]:
        """(paper number, Hebrew name, the day's turnover) of every share traded in Tel Aviv."""
        return [(str(int(r["secId"])), r["secName"].strip(), float(r.get("fVal") or 0)) for r in self._list("tradeStockList", "stocklistData")]

    def all_etfs(self) -> list[tuple[str, str]]:
        return [(str(int(r["secId"])), r["fundLongName"].strip()) for r in self._list("etfList", "fundlistData")]


class TheMarker:
    BASE = "https://finance.themarker.com"

    def __init__(self, client: httpx.Client | None = None):
        self.client = client or make_client()

    def quote(self, ref: str, full: bool = True) -> Quote | None:
        for kind in ("mtf", "etf", "stock"):
            r = _get(self.client, f"{self.BASE}/{kind}/{ref}")
            if r.status_code == 200:
                return self.parse(r.text, "stock" if "/stock/" in str(r.url) else "fund")
            if r.status_code != 404:
                raise SourceError(f"TheMarker answered {r.status_code}")
        return None

    @staticmethod
    def parse(page: str, type_: str) -> Quote | None:
        title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
        text = html.unescape(re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", page, flags=re.S))
        text = re.sub(r"[\u200e\u200f]", "", re.sub(r"\s+", " ", text))
        price = re.search(r"שער ([\d,]+(?:\.\d+)?)", text)
        change = re.search(r"% שינוי (-?[\d.]+)", text)
        when = re.search(r"נכון ל: (\d{1,2})\.(\d{1,2})\.(\d{4})", text)
        if not (title and price and when) or not float(price.group(1).replace(",", "")):
            return None
        name = re.split(r" - (?:קרנות|מניות|קרן|מניה)", html.unescape(title.group(1)))[0].strip()
        if m := re.fullmatch(r"מניית \((.+)\) \d+", name):
            name = m.group(1)
        value, day = round(float(price.group(1).replace(",", "")) / 100, 6), f"{when[3]}-{int(when[2]):02d}-{int(when[1]):02d}"
        history = {day: value}
        if change and float(change.group(1)) > -100:      # no history here, but the day change gives yesterday's price
            before = (datetime.fromisoformat(day) - timedelta(days=1)).date().isoformat()
            history[before] = round(value / (1 + float(change.group(1)) / 100), 6)
        return Quote(name=name, currency=fund_currency(name), price=value, price_date=day,
                     type=type_, exchange="Tel Aviv", history=history)
