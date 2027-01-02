"""The remembered list of instruments behind the search bar.

Downloaded from public lists, kept in pf_catalog and searched in memory, so typing sends nothing out.
Row keys: y:<Yahoo symbol>, or p:<paper number> for Israeli funds (looked up by number when picked)."""
from __future__ import annotations
import csv
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import yaml

from ..universe import norm
from .prices import Funder, SourceError, Yahoo, make_client, quoted_in_agorot
from .store import PortfolioStore

log = logging.getLogger("newsroom.portfolio.catalog")
NASDAQ = "https://www.nasdaqtrader.com/dynamic/SymDir/"
COLS = ("key", "symbol", "paper_no", "name", "name_he", "type", "market", "currency", "weight", "origin")
MARKETS = {"N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe", "V": "IEX"}
_NOISE = re.compile(r"\s*[-,]?\s*(?:Class [A-Z] )?(?:Common (?:Stock|Shares?)|Ordinary Shares?|Capital Stock)\b.*$", re.I)
_DERIVED = re.compile(r"\b(?:warrants?|rights?|units?)\b", re.I)


def parse_symdir(text: str, listed_on: str | None = None) -> list[dict]:
    """Nasdaq Trader's pipe-separated symbol files (nasdaqlisted.txt, otherlisted.txt)."""
    lines = [l for l in text.splitlines() if l and not l.startswith("File Creation Time")]
    out = []
    for r in csv.DictReader(lines, delimiter="|"):
        symbol, name = (r.get("Symbol") or r.get("ACT Symbol") or "").strip(), (r.get("Security Name") or "").strip()
        etf = r.get("ETF") == "Y"
        if not symbol or r.get("Test Issue") == "Y" or "$" in symbol or (not etf and _DERIVED.search(name)):
            continue                                   # test rows, preferred shares, warrants, rights, units
        symbol = symbol.replace(".", "-")              # Yahoo writes BRK.B as BRK-B
        out.append({"key": "y:" + symbol, "symbol": symbol, "name": _NOISE.sub("", name) or name, "type": "fund" if etf else "stock",
                    "market": listed_on or MARKETS.get(r.get("Exchange"), "US"), "currency": "USD", "origin": "nasdaqtrader"})
    return out


def seed_rows(root: Path) -> list[dict]:
    """Hebrew and English names of the Tel Aviv companies the project already knows, so 'לאומי' finds LUMI."""
    with open(root / "data" / "universe.csv", encoding="utf-8", newline="") as f:
        companies = {r["id"]: r for r in csv.DictReader(f)}
    with open(root / "data" / "instruments.yaml", encoding="utf-8") as f:
        listed = (yaml.safe_load(f) or {}).get("companies") or {}
    out = []
    for cid, i in listed.items():
        if i.get("symbol") and "TASE" in str(i.get("market", "")) and cid in companies:
            c = companies[cid]
            out.append({"key": f"y:{i['symbol']}.TA", "symbol": f"{i['symbol']}.TA", "name": c["name_en"], "name_he": c["name_he"],
                        "type": "stock", "market": "Tel Aviv", "currency": "ILS", "origin": "seed"})
    return out


class Catalog:
    def __init__(self, store: PortfolioStore, yahoo: Yahoo, funder: Funder, root: Path, client: httpx.Client | None = None):
        self.store, self.yahoo, self.funder, self.root = store, yahoo, funder, root
        self.client = client or make_client()
        self._rows: list[tuple] | None = None          # (row, codes, normalised names)
        self._refreshing = threading.Lock()

    # ---- downloading ---------------------------------------------------------------------------
    def stale(self, days: float = 7) -> bool:
        done = self.store.setting("catalog_at")
        return not done or done < (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    def _us(self) -> list[dict]:
        rows = []
        for name, listed_on in (("nasdaqlisted.txt", "Nasdaq"), ("otherlisted.txt", None)):
            try:
                r = self.client.get(NASDAQ + name, timeout=30)
            except httpx.HTTPError as e:
                raise SourceError(f"nasdaqtrader: {type(e).__name__}") from e
            if r.status_code != 200:
                raise SourceError(f"nasdaqtrader answered {r.status_code}")
            part = parse_symdir(r.text, listed_on)
            if len(part) < 500:
                raise SourceError(f"nasdaqtrader: {name} is empty or changed")
            rows += part
        return rows

    @staticmethod
    def _by_number(number: str, name: str, type_: str, origin: str, weight: float = 0) -> dict:
        # no currency yet: it is read from the security itself when it is picked
        return {"key": "p:" + number, "paper_no": number, "name": name, "name_he": name, "type": type_, "market": "Tel Aviv",
                "currency": None, "weight": weight, "origin": origin}

    def _funds(self) -> list[dict]:
        return [self._by_number(n, name, "fund", "funder") for n, name in self.funder.all_funds() + self.funder.all_etfs()]

    def _shares(self) -> list[dict]:
        return [self._by_number(n, name, "stock", "funder_shares", turnover * 10) for n, name, turnover in self.funder.all_shares()]

    def _yahoo_pages(self, quote_type: str, field: str, value: str, limit: int, **sort) -> list[dict]:
        out, offset = [], 0
        while offset < limit:
            total, quotes = self.yahoo.screener(quote_type, field, value, offset=offset, **sort)
            out += quotes
            offset += 250
            if not quotes or offset >= total:
                break
        return out

    def _tel_aviv(self) -> list[dict]:
        rows = []
        for quote_type in ("EQUITY", "ETF"):
            for q in self._yahoo_pages(quote_type, "exchange", "TLV", 5000):
                s = q["symbol"]
                if re.search(r"-[WR]\d+\.TA$", s):      # warrants and rights
                    continue
                rows.append({"key": "y:" + s, "symbol": s, "name": q.get("longName") or q.get("shortName") or s.removesuffix(".TA"),
                             "type": Yahoo.type_of(q.get("quoteType") or quote_type, s), "market": "Tel Aviv", "currency": "ILS",
                             "weight": (q.get("marketCap") or 0) / 3.5, "origin": "yahoo_tlv"})
        if len(rows) < 200:
            raise SourceError("Yahoo's Tel Aviv list is empty or changed")
        return rows

    def _us_sizes(self) -> dict[str, float]:
        """Size of the largest US companies and ETFs: lets 'mic' suggest Microsoft before a tiny namesake. It only affects
        the order of suggestions, so a failure here is not an error and the sizes already known are kept."""
        out = {}
        for kind, limit, sort, key in (("EQUITY", 1500, "intradaymarketcap", "marketCap"), ("ETF", 750, "fundnetassets", "netAssets")):
            try:
                for q in self._yahoo_pages(kind, "region", "us", limit, sort=sort, order="DESC"):
                    out[q["symbol"]] = q.get(key) or 0
            except (SourceError, KeyError, ValueError) as e:
                log.warning("Sizes (%s) not updated: %s", kind, e)
        return out

    def refresh(self) -> dict[str, str]:
        """Update every list. A list that fails keeps its previous rows. Returns {list: outcome}."""
        if not self._refreshing.acquire(blocking=False):
            return {}
        try:
            report, ok = {}, True
            jobs = {"nasdaqtrader": self._us, "yahoo_tlv": self._tel_aviv, "funder": self._funds, "funder_shares": self._shares}
            with ThreadPoolExecutor(5) as pool:
                sizes = pool.submit(self._us_sizes)
                pending = {origin: pool.submit(job) for origin, job in jobs.items()}
            for origin, result in pending.items():
                try:
                    rows = result.result()
                    self._replace(origin, rows)
                    report[origin] = f"{len(rows)} instruments"
                except (SourceError, KeyError, ValueError) as e:
                    log.warning("Instrument list %s not updated: %s", origin, e)
                    report[origin], ok = f"failed: {e}", False
            rows = [(w, "y:" + s) for s, w in sizes.result().items()]
            with self.store.lock, self.store.db:
                self.store.db.executemany("UPDATE pf_catalog SET weight=? WHERE key=?", rows)
            self.seed()
            if ok:
                self.store.set_setting("catalog_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
            log.info("Instrument lists: %s", report)
            return report
        finally:
            self._refreshing.release()

    def _replace(self, origin: str, rows: list[dict]) -> None:
        with self.store.lock, self.store.db:
            sizes = dict(self.store.db.execute("SELECT key, weight FROM pf_catalog WHERE origin=? AND weight>0", (origin,)).fetchall())
            rows = [r if r.get("weight") else {**r, "weight": sizes.get(r["key"], 0)} for r in rows]
            self.store.db.execute("DELETE FROM pf_catalog WHERE origin=?", (origin,))
            self._insert(rows, keep_lookups=True)
            self.store.db.execute("DELETE FROM pf_catalog WHERE key LIKE 'p:%' AND paper_no IN "
                                  "(SELECT paper_no FROM pf_catalog WHERE key LIKE 'y:%' AND paper_no IS NOT NULL)")
        self._rows = None

    def _insert(self, rows: list[dict], keep_lookups: bool = False) -> None:
        if keep_lookups:
            known = {r["key"] for r in self.store.db.execute("SELECT key FROM pf_catalog WHERE origin='lookup'")}
            rows = [r for r in rows if r["key"] not in known]
        self.store.db.executemany(
            f"INSERT OR REPLACE INTO pf_catalog({','.join(COLS)}) VALUES({','.join('?' * len(COLS))})",
            [tuple(r.get(c) if c != "weight" else r.get(c) or 0 for c in COLS) for r in rows])

    def seed(self) -> None:
        """Hebrew names onto the Tel Aviv rows (creating them if the big lists have not been downloaded yet). Once the
        list of shares by number is here it has all the Hebrew names, and a second set would show everything twice."""
        with self.store.lock, self.store.db:
            if self.store.db.execute("SELECT 1 FROM pf_catalog WHERE origin='funder_shares' LIMIT 1").fetchone():
                self.store.db.execute("UPDATE pf_catalog SET name_he=NULL WHERE key LIKE 'y:%' AND origin!='lookup'")
                self._rows = None
                return
            for r in seed_rows(self.root):
                cur = self.store.db.execute("UPDATE pf_catalog SET name_he=? WHERE key=?", (r["name_he"], r["key"]))
                if not cur.rowcount:
                    self._insert([r])
        self._rows = None

    def remember(self, inst: dict) -> None:
        """An instrument found by a live lookup joins the list, now with both its symbol and its paper number."""
        if not inst["key"].startswith(("y:", "f:", "m:")):
            return
        key = inst["key"] if inst["key"].startswith("y:") else "p:" + inst["ref"]
        with self.store.lock, self.store.db:
            old = self.store.db.execute("SELECT * FROM pf_catalog WHERE key=?", (key,)).fetchone()
            old = dict(old) if old else {}
            twin = self.store.db.execute("SELECT name, weight FROM pf_catalog WHERE key=?", (f"p:{inst['paper_no']}",)).fetchone()
            weight = old.get("weight") or (twin["weight"] if twin else 0)
            self._insert([{**old, "weight": weight, "key": key, "symbol": inst["symbol"], "paper_no": inst["paper_no"] or old.get("paper_no"),
                           "name": inst["name"], "name_he": old.get("name_he") or (twin["name"] if twin else None), "type": inst["type"],
                           "market": inst["exchange"] or old.get("market"), "currency": inst["currency"], "origin": "lookup"}])
            if key.startswith("y:") and inst["paper_no"]:
                self.store.db.execute("DELETE FROM pf_catalog WHERE key=?", (f"p:{inst['paper_no']}",))    # same security twice
        self._rows = None

    # ---- searching -----------------------------------------------------------------------------
    def _load(self) -> list[tuple]:
        rows = self._rows
        if rows is None:
            rows = []
            for r in self.store._all("SELECT * FROM pf_catalog"):
                codes = [c.lower() for c in (r["symbol"], (r["symbol"] or "").removesuffix(".TA"), r["paper_no"]) if c]
                rows.append((r, codes, [" " + norm(n) for n in (r["name"], r["name_he"]) if n]))
            self._rows = rows
        return rows

    def search(self, text: str, held: frozenset[str] = frozenset(), limit: int = 12) -> list[dict]:
        """Instruments that begin with `text`. Order: exact code, then a code or name that begins with it, then any later
        word of the name; what you already hold comes first within each group, then larger companies."""
        q = text.strip().lower()
        if not q:
            return []
        qn, code = norm(q), q.lstrip("0") if q.isdigit() else q
        groups = {"stock": 0, "fund": 0, "index": 1, "bond": 2}
        hits = []
        for r, codes, names in self._load():
            if code in codes:
                rank = 0
            elif any(c.startswith(code) for c in codes) or (qn and any(n.startswith(" " + qn) for n in names)):
                rank = 1
            elif qn and any(" " + qn in n for n in names):
                rank = 2
            else:
                continue
            hits.append(((rank, r["key"] not in held, groups.get(r["type"], 1), -(r["weight"] or 0), len(r["name"] or ""), r["key"]), r))
        hits.sort(key=lambda h: h[0])
        return [{**{c: r[c] for c in COLS if c not in ("weight", "origin")}, "held": r["key"] in held,
                 "agorot": quoted_in_agorot(r["currency"], r["market"], r["type"])} for _, r in hits[:limit]]

    def count(self) -> int:
        return len(self._load())
