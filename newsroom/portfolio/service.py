"""Ties the portfolio together: finds instruments, keeps prices fresh and builds what the dashboard shows."""
from __future__ import annotations
import logging
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from ..universe import norm
from . import metrics as M
from .catalog import Catalog
from .identify import Identifier, Match
from .prices import Funder, Quote, SourceError, TheMarker, Yahoo, quoted_in_agorot
from .store import PortfolioStore, now

log = logging.getLogger("newsroom.portfolio")
ROOT = Path(__file__).resolve().parent.parent.parent
BENCHMARKS = [{"key": "sp500", "name": "S&P 500", "symbol": "^SP500TR"}, {"key": "ta125", "name": "TA-125", "symbol": "^TA125.TA"},
              {"key": "world", "name": "World (MSCI ACWI)", "symbol": "ACWI"}]
SIZES = [("Mega (over $200B)", 200e9), ("Large ($10-200B)", 10e9), ("Mid ($2-10B)", 2e9), ("Small (under $2B)", 0)]
BONDS = "Bonds & money market"
_LEGAL = re.compile(r"\b(?:inc|corp|corporation|ltd|limited|plc|co|company|group|holdings?|nv|sa|ag|technologies)\b")


class InputError(ValueError):
    """Something the user typed cannot be accepted; the message is shown as is."""


def _older(stamp: str | None, hours: float) -> bool:
    return not stamp or stamp < (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class PortfolioService:
    def __init__(self, db_path: str, cfg: dict | None = None, yahoo: Yahoo | None = None, funder: Funder | None = None,
                 themarker: TheMarker | None = None, catalog: Catalog | None = None, background: bool = True):
        self.cfg = (cfg or {}).get("portfolio") or {}
        self.tz = ZoneInfo((cfg or {}).get("timezone", "Asia/Jerusalem"))
        self.store = PortfolioStore(db_path)
        self.yahoo, self.funder, self.themarker = yahoo or Yahoo(), funder or Funder(), themarker or TheMarker()
        self.identifier = Identifier(self.yahoo, self.funder, self.themarker)
        self.catalog = catalog or Catalog(self.store, self.yahoo, self.funder, ROOT)
        self.benchmarks = self.cfg.get("benchmarks") or BENCHMARKS
        self.risk_free = float(self.cfg.get("risk_free_rate", 0.04))
        self.background = background
        self._busy = threading.Lock()
        with open(ROOT / "data" / "fund_proxies.yaml", encoding="utf-8") as f:
            self.fund_rules = [{**r, "match": re.compile(r["match"])} for r in yaml.safe_load(f)["rules"]]
        self._companies: dict[str, str] | None = None       # ticker -> NewsRoom company
        if not self.catalog.count():
            self.catalog.seed()                  # something to search before the first download finishes

    def today(self) -> str:
        return datetime.now(self.tz).date().isoformat()

    # ---- finding instruments -----------------------------------------------------------------------
    def find(self, text: str) -> dict | None:
        """The instrument for a search row's key (y:AAPL, p:5122510) or for free text. Stored with its price history."""
        known = self.store.by_key(text) or (self.store.by_key("f:" + text[2:]) or self.store.by_code(paper_no=text[2:])
                                            if text.startswith("p:") else None)
        if known and known["role"] == "asset" and (known["provider"] == "manual" or not _older(known["history_at"], 24)):
            return known
        match = self.identifier.find(text[2:] if text[:2] in ("y:", "p:", "f:", "m:") else text)
        if match is None:
            return None
        self._save_match(match)
        inst = self.store.by_key(match.key)
        self.catalog.remember(inst)
        return inst

    def _save_match(self, m: Match) -> int:
        old = self.store.by_key(m.key) or {}
        iid = self.store.upsert(m.key, role="asset", provider=m.provider, ref=m.ref, symbol=m.quote.symbol,
                                paper_no=m.paper_no or old.get("paper_no"), isin=m.isin or old.get("isin"),
                                company_id=self._company(m.quote.symbol, m.quote.name, m.quote.type))
        self._save_quote(iid, m.key, m.quote, old.get("info") or {})
        return iid

    def _save_quote(self, iid: int, key: str, q: Quote, info: dict) -> None:
        fields = {"name": q.name, "type": q.type, "exchange": q.exchange, "currency": q.currency, "price": q.price,
                  "prev_close": q.prev_close, "price_date": q.price_date, "checked_at": now(), "error": None}
        if q.full_history:
            fields["history_at"] = now()
        if q.info:
            fields["info"] = {**info, **q.info}
        self.store.save_prices(iid, q.history, replace=q.full_history)
        self.store.save_events(iid, "dividend", q.dividends)
        self.store.save_events(iid, "split", q.splits)
        self.store.upsert(key, **fields)

    def add_manual(self, name: str, currency: str, type_: str, price: float) -> dict:
        """An instrument no source knows: the user keeps its price up to date."""
        name = re.sub(r"\s+", " ", name).strip()
        key = "x:" + norm(name)
        if not norm(name):
            raise InputError("Enter a name")
        if self.store.by_key(key):
            raise InputError(f"'{name}' already exists")
        iid = self.store.upsert(key, role="asset", provider="manual", name=name, type=type_, currency=currency, exchange="Manual")
        self.set_manual_price(iid, price)
        return self.store.instrument(iid)

    def set_manual_price(self, iid: int, price: float) -> None:
        inst = self.store.instrument(iid)
        if not inst or inst["provider"] != "manual":
            raise InputError("Only manually added instruments take a typed price")
        self.store.save_prices(iid, {self.today(): price})
        earlier = [p for d, p in self.store.prices(iid) if d < self.today()]
        self.store.upsert(inst["key"], price=price, prev_close=earlier[-1] if earlier else None, price_date=self.today(), checked_at=now())

    def _company(self, symbol: str | None, name: str, type_: str) -> str | None:
        """The NewsRoom company behind a share, for the news widget. Funds are skipped: 'Harel S&P 500' is not news on Harel."""
        if type_ != "stock":
            return None
        if self._companies is None:
            with open(ROOT / "data" / "instruments.yaml", encoding="utf-8") as f:
                listed = (yaml.safe_load(f) or {}).get("companies") or {}
            self._companies = {str(i["symbol"]).upper(): cid for cid, i in listed.items() if i.get("symbol")}
        with self.store.lock:
            rows = self.store.db.execute("SELECT id, name_en, name_he FROM companies").fetchall() if self._has("companies") else []
        ids = {r["id"] for r in rows}
        plain = lambda s: _LEGAL.sub("", norm(s or "")).strip()
        cid = self._companies.get((symbol or "").upper().removesuffix(".TA"))
        if cid in ids:
            return cid
        wanted = {plain(name), plain(cid or "")} - {""}
        return next((r["id"] for r in rows if {plain(r["name_en"]), plain(r["name_he"])} & wanted), None)

    def _has(self, table: str) -> bool:
        return self.store.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None

    def price_on(self, iid: int, day: str) -> float | None:
        """The price actually paid per share that day: splits made since then are undone."""
        p = M.Series(self.store.prices(iid)).at(day)
        return None if p is None else p * math.prod(r for d, r in self.store.events(iid, "split") if d > day)

    # ---- transactions --------------------------------------------------------------------------------
    def _check(self, iid: int, txs: list[M.Tx]) -> None:
        try:
            M.position(M.split_adjusted(txs, self.store.events(iid, "split")))
        except M.OversoldError as e:
            raise InputError(str(e)) from e

    def _txs(self, iid: int) -> list[M.Tx]:
        return [M.Tx(t["date"], t["kind"], t["qty"], t["price"], t["fee"], t["id"]) for t in self.store.transactions(iid)]

    def save_transaction(self, iid: int, kind: str, day: str, qty: float, price: float, fee: float = 0, tid: int | None = None,
                         source: str = "manual", external_id: str | None = None) -> int | None:
        if tid is not None:
            old = self.store.transaction(tid)
            if not old:
                raise InputError("This transaction no longer exists")
            iid = old["instrument_id"]
        if not self.store.instrument(iid):
            raise InputError("Unknown instrument")
        with self.store.lock:
            self._check(iid, [t for t in self._txs(iid) if t.id != tid] + [M.Tx(day, kind, qty, price, fee)])
            if tid is not None:
                self.store.update_transaction(tid, kind, day, qty, price, fee)
                return tid
            return self.store.add_transaction(iid, kind, day, qty, price, fee, source, external_id)

    def delete_transaction(self, tid: int) -> None:
        old = self.store.transaction(tid)
        if not old:
            raise InputError("This transaction no longer exists")
        with self.store.lock:
            self._check(old["instrument_id"], [t for t in self._txs(old["instrument_id"]) if t.id != tid])
            self.store.delete_transaction(tid)

    def import_rows(self, source: str, rows: list[dict]) -> list[dict]:
        """Trades from another system (built with Interactive Brokers' fields in mind). Each row is accepted or refused on
        its own, and a trade that was already imported is skipped, so the same file can be sent again."""
        found: dict[tuple, dict | None] = {}
        out = []
        order = sorted(range(len(rows)), key=lambda i: (rows[i]["date"], rows[i]["kind"] != "buy"))   # buys before the sells they cover
        results: dict[int, dict] = {}
        for i in order:
            r = rows[i]
            try:
                symbol = r.get("symbol") or ""
                if symbol and str(r.get("exchange", "")).upper() in ("TASE", "TLV", "TEL AVIV") and not symbol.upper().endswith(".TA"):
                    symbol += ".TA"
                cur, price, fee = r.get("currency"), r["price"], r["fee"]
                if cur == "ILA":
                    cur, price, fee = "ILS", price / 100, fee / 100
                inst = None
                for code in filter(None, (r.get("isin"), r.get("paper_no"), symbol)):
                    if (code, cur) not in found:
                        found[code, cur] = self.find(code)
                    inst = found[code, cur]
                    if inst and (not cur or inst["currency"] == cur):
                        break
                    inst = None
                if not inst:
                    raise InputError("Instrument not found" + (f" in {cur}" if cur else ""))
                tid = self.save_transaction(inst["id"], r["kind"], r["date"], r["qty"], price, fee, source=source,
                                            external_id=r.get("external_id"))
                results[i] = {"status": "added" if tid else "already imported", "instrument": inst["name"]}
            except (InputError, SourceError) as e:
                results[i] = {"status": "refused", "error": str(e)}
        for i in range(len(rows)):
            out.append(results[i])
        return out

    # ---- keeping prices fresh ------------------------------------------------------------------------
    def kick(self) -> None:
        """Refresh in the background (after adding an instrument, or when the page opens for the first time)."""
        if self.background:
            threading.Thread(target=self.refresh, name="portfolio-refresh", daemon=True).start()

    @property
    def refreshing(self) -> bool:
        return self._busy.locked()

    def refresh(self) -> None:
        """One pass: instrument lists when a week old; prices when something is held. Never raises."""
        if not self._busy.acquire(blocking=False):
            return
        try:
            if self.catalog.stale():
                self.catalog.refresh()
            held = self.store.held()
            if held:
                self._refresh_prices(held)
        except Exception:  # noqa: BLE001 - runs in the service's scheduler; the news poll must not suffer
            log.exception("Portfolio refresh failed")
        finally:
            self._busy.release()

    def ensure_base(self) -> None:
        """Exchange rates and benchmarks, before the first totals can be shown."""
        missing = [i for i in self._helpers(self.store.held()) if i["role"] != "proxy" and not i["history_at"]]
        self._update_all(missing)

    def _helpers(self, held: list[dict]) -> list[dict]:
        currencies = ({"ILS"} | {i["currency"] for i in held} | set(self.store.cash())) - {"USD", None}
        proxies = {p["proxy"] for i in held if i["type"] == "fund" and (p := self._rule(i["name"])) and p.get("proxy")
                   and not i["info"].get("sectors")}
        want = [("fx:" + c, "fx", c + "=X") for c in sorted(currencies)] + [("proxy:" + p, "proxy", p) for p in sorted(proxies)] + \
               [("bench:" + b["key"], "bench", b["symbol"]) for b in self.benchmarks]
        out = []
        for key, role, ref in want:
            self.store.upsert(key, role=role, provider="yahoo", ref=ref)
            out.append(self.store.by_key(key))
        return out

    def _refresh_prices(self, held: list[dict]) -> None:
        self._update_all([i for i in held if i["provider"] != "manual"] + self._helpers(held))

    def _update_all(self, instruments: list[dict]) -> None:
        if instruments:
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(self._update, instruments))

    def _update(self, inst: dict) -> None:
        """New prices for one instrument; if the source fails, the last good ones stay and the error is noted."""
        try:
            if inst["role"] != "proxy":
                self._update_price(inst)
            if inst["provider"] == "yahoo" and inst["role"] in ("asset", "proxy") and _older(inst["info_at"], 24):
                info = self.yahoo.info(inst["ref"])
                self.store.upsert(inst["key"], info={**inst["info"], **info}, info_at=now())
        except SourceError as e:
            log.warning("No update for %s: %s", inst["key"], e)
            self.store.upsert(inst["key"], error=str(e))
        except Exception as e:  # noqa: BLE001 - one odd answer must not stop the others
            log.exception("Update failed for %s", inst["key"])
            self.store.upsert(inst["key"], error=type(e).__name__)

    def _update_price(self, inst: dict) -> None:
        full = _older(inst["history_at"], 24)
        if inst["provider"] == "yahoo":
            args = {"adjusted": True} if inst["role"] == "bench" else {}
            q = self.yahoo.quote(inst["ref"], full, **args)
            if q and not full and set(q.splits) - {d for d, _ in self.store.events(inst["id"], "split")}:
                q = self.yahoo.quote(inst["ref"], True, **args)      # a new split rescales the whole history
        else:
            if not _older(inst["checked_at"], 2):
                return                                               # fund prices change once a day
            q = {"funder": self.funder, "themarker": self.themarker}[inst["provider"]].quote(inst["ref"], full)
        if q is None:
            raise SourceError("the source no longer lists it")
        name = {} if inst["role"] == "asset" else {"name": inst["ref"]}
        self._save_quote(inst["id"], inst["key"], q, inst["info"])
        if name:
            self.store.upsert(inst["key"], **name)

    # ---- what a fund invests in ------------------------------------------------------------------------
    def _rule(self, name: str | None) -> dict | None:
        n = norm(name or "")
        return next((r for r in self.fund_rules if r["match"].search(n)), None)

    def look_through(self, inst: dict) -> dict:
        """{sectors: {name: share}, region, top: [{symbol, name, pct}], via}. Shares may add up to less than 1."""
        info = inst["info"]
        if inst["type"] == "bond":
            return {"sectors": {BONDS: 1.0}, "region": "Israel" if inst["currency"] == "ILS" else "Unknown", "top": []}
        if inst["type"] != "fund":
            country = info.get("country") or ("Israel" if (inst["symbol"] or "").endswith(".TA") else "Unknown")
            return {"sectors": {info.get("sector") or "Unknown": 1.0}, "region": country, "top": []}
        rule, category = self._rule(inst["name"]) or {}, info.get("category") or ""
        region = rule.get("region") or self._region(category, inst)
        if rule.get("sector") or re.search(r"bond|treasury|government|money market|muni", category, re.I) or 'אג"ח' in category:
            return {"sectors": {rule.get("sector") or BONDS: 1.0}, "region": region, "top": []}
        if info.get("sectors"):
            return {"sectors": info["sectors"], "region": region, "top": info.get("top") or []}
        proxy = self.store.by_key("proxy:" + rule["proxy"]) if rule.get("proxy") else None
        if proxy and proxy["info"].get("sectors"):
            return {"sectors": proxy["info"]["sectors"], "region": region, "top": proxy["info"].get("top") or [], "via": rule["proxy"]}
        return {"sectors": {"Index fund, not split": 1.0}, "region": region, "top": []}

    @staticmethod
    def _region(category: str, inst: dict) -> str:
        for pat, region in ((r"israel|בארץ", "Israel"), (r"europe", "Europe"), (r"japan", "Japan"), (r"china", "China"), (r"india", "India"),
                            (r"emerging", "Emerging markets"), (r"global|world", "Global"), (r"foreign|international", "International"),
                            (r"large|mid|small|technology|health|financial|treasury|government|corporate|muni", "United States")):
            if re.search(pat, category, re.I):
                return region
        return "Unknown"

    # ---- the dashboard ---------------------------------------------------------------------------------
    def summary(self, ccy: str = "ILS", rng: str = "all", bench_key: str | None = None) -> dict:
        today = self.today()
        store = self.store
        insts = {i["id"]: i for i in store.held()}
        benches = [{"key": b["key"], "name": b["name"]} for b in self.benchmarks]
        bench_key = bench_key if bench_key in {b["key"] for b in benches} else benches[0]["key"]
        out = {"empty": not insts, "today": today, "ccy": ccy, "range": rng, "bench": bench_key, "benches": benches,
               "refreshing": self.refreshing, "warnings": [], "risk_free": self.risk_free}
        if not insts:
            return out
        fx = M.Fx({i["key"][3:]: M.Series(store.prices(i["id"])) for i in store.instruments("fx")})
        holdings = []
        for i in insts.values():
            if fx.rate(i["currency"], ccy) is None:
                out["warnings"].append(f"{i['name']} is left out of the totals: no {i['currency']}/{ccy} exchange rate yet.")
                continue
            holdings.append(M.Holding(i["id"], i["name"], i["currency"], i["type"], self._txs(i["id"]), M.Series(store.prices(i["id"])),
                                      i["symbol"] or "", i["price"], i["prev_close"], i["price_date"],
                                      store.events(i["id"], "dividend"), store.events(i["id"], "split"), i["info"]))
        for i in insts.values():
            if i["error"]:
                out["warnings"].append(f"{i['name']}: no fresh price ({i['error']}). Showing the price of {i['price_date']}.")
        bench_inst = store.by_key("bench:" + bench_key)
        bench = self._bench_series(bench_inst, fx, ccy)
        sp = store.by_key("bench:sp500")
        sp_series = bench if bench_key == "sp500" else self._bench_series(sp, fx, ccy)
        record = M.build_record(holdings, fx, ccy, today)
        if record is None:
            out["warnings"].append("Nothing can be calculated yet.")
            return out
        rows, totals = self._rows(holdings, insts, fx, ccy, today, record)
        values = {r["id"]: r["value"] for r in rows}
        looks = {r["id"]: self.look_through(insts[r["id"]]) for r in rows}
        by_id = {h.id: h for h in holdings}
        open_ = [by_id[r["id"]] for r in rows]
        cash = {c: a for c, a in store.cash().items()}
        cash_total = sum(a * (fx.rate(c, ccy) or 0) for c, a in cash.items())
        out["warnings"] += [f"Cash in {c} is left out: no exchange rate yet." for c in cash if fx.rate(c, ccy) is None]
        out.update(
            as_of=max((i["checked_at"] or "" for i in insts.values()), default=None),
            headline={**totals, "cash": {"total": cash_total, "items": cash}, "value": totals["holdings_value"] + cash_total},
            holdings=rows, closed=len(holdings) - len(rows),
            performance=self._performance(record, bench, rng, today, {h.id: h.name for h in holdings}, holdings, fx, ccy),
            allocation=self._allocation(rows, looks, insts, fx),
            risk=self._risk(open_, values, fx, ccy, today, bench, sp_series, record),
            income=self._income(open_, values, totals["cost"], fx, ccy, today, record, insts),
            news=self._news(rows, insts))
        return out

    def _bench_series(self, inst: dict | None, fx: M.Fx, ccy: str) -> M.Series | None:
        if not inst or not inst["currency"] or fx.rate(inst["currency"], ccy) is None:
            return None
        return M.Series([(d, p * fx.rate(inst["currency"], ccy, d)) for d, p in self.store.prices(inst["id"])])

    def _rows(self, holdings, insts, fx, ccy, today, record) -> tuple[list[dict], dict]:
        rows, year_ago = [], M.months_back(today, 12)
        t = dict(holdings_value=0.0, cost=0.0, unrealized=0.0, realized=0.0, dividends=0.0, day=0.0, bought=0.0, sold=0.0, fees=0.0)
        for h in holdings:
            inst, txs = insts[h.id], M.split_adjusted(h.txs, h.splits)
            conv = lambda amount, day, h=h: amount * fx.rate(h.currency, ccy, day)
            native, shown, rate = M.position(txs), M.position(txs, conv), fx.rate(h.currency, ccy)
            b = record.by_holding[h.id]
            divs, fees = sum(b["dividends"]), sum(conv(x.fee, x.date) for x in txs)
            t["realized"] += shown.realized
            t["dividends"] += divs
            t["fees"] += fees
            t["bought"] += sum(b["buys"])
            t["sold"] += sum(b["sells"])
            if native.qty <= 0:
                continue
            price = h.price if h.price is not None else (h.prices.last() or txs[-1].price)
            value = native.qty * price * rate
            # the last session's move; shares bought that same day only moved from what was paid for them
            new = [x for x in txs if x.kind == "buy" and x.date == h.price_date]
            old_qty = max(0.0, native.qty - sum(x.qty for x in new))
            day = (old_qty * (price - h.prev_close) if h.prev_close else 0.0) + sum(x.qty * (price - x.price) for x in new)
            day *= rate
            recent = [p for d, p in zip(h.prices.dates, h.prices.values) if d >= year_ago]
            step = max(1, len(recent) // 40)
            info = h.info
            t["holdings_value"] += value
            t["cost"] += shown.cost
            t["unrealized"] += value - shown.cost
            t["day"] += day
            rows.append({
                "id": h.id, "name": h.name, "symbol": h.symbol or inst["paper_no"] or "", "paper_no": inst["paper_no"], "type": h.type,
                "currency": h.currency, "exchange": inst["exchange"], "manual": inst["provider"] == "manual", "qty": native.qty,
                "agorot": quoted_in_agorot(h.currency, inst["exchange"], h.type),
                "avg_cost": native.avg_cost, "price": price, "price_date": h.price_date, "stale": bool(inst["error"]), "value": value,
                "value_native": native.qty * price, "day_amount": day, "day_pct": day / (value - day) if value - day else None,
                "gain_native": native.qty * price - native.cost, "gain_pct": (native.qty * price / native.cost - 1) if native.cost else None,
                "gain": value - shown.cost, "realized": shown.realized, "dividends": divs, "fees": fees, "first_buy": native.first_buy,
                "held_days": (date.fromisoformat(today) - date.fromisoformat(native.first_buy)).days,
                "low52": min(recent) if recent else None, "high52": max(recent) if recent else None,
                "spark": [round(p, 4) for p in recent[::-1][::step][::-1]] if len(recent) > 4 else [],
                "expense_ratio": info.get("expense_ratio"), "pe": info.get("pe"), "dividend_yield": info.get("dividend_yield"),
                "market_cap": info.get("market_cap"), "target": info.get("target"),
                "target_upside": info["target"] / price - 1 if info.get("target") else None,
                "earnings_date": info.get("earnings_date") if (info.get("earnings_date") or "") >= today else None})
        for r in rows:
            r["weight"] = r["value"] / t["holdings_value"] if t["holdings_value"] else 0
        rows.sort(key=lambda r: -r["value"])
        total_gain = t["unrealized"] + t["realized"] + t["dividends"]
        return rows, {
            "holdings_value": t["holdings_value"], "cost": t["cost"], "fees": t["fees"], "contributions": t["bought"] - t["sold"],
            "bought": t["bought"], "sold": t["sold"],
            "day": {"amount": t["day"], "pct": t["day"] / (t["holdings_value"] - t["day"]) if t["holdings_value"] - t["day"] else None},
            "unrealized": {"amount": t["unrealized"], "pct": t["unrealized"] / t["cost"] if t["cost"] else None},
            "total": {"amount": total_gain, "pct": total_gain / t["bought"] if t["bought"] else None, "realized": t["realized"],
                      "dividends": t["dividends"], "unrealized": t["unrealized"]}}

    def _performance(self, rec, bench, rng, today, names, holdings, fx, ccy) -> dict:
        eve = (date.fromisoformat(rec.days[0]) - timedelta(days=1)).isoformat()
        start = max(M.range_start(rng, today) or eve, eve)
        first = next((i for i, d in enumerate(rec.days) if d > start), len(rec.days) - 1)
        base = rec.index[first - 1] if first else 100.0
        days, index = rec.days[first:], [v / base * 100 for v in rec.index[first:]]
        b0 = bench.at(start) if bench and len(bench) else None
        shown = [bench.at(d) / b0 * 100 for d in days] if b0 else None
        length = (date.fromisoformat(today) - date.fromisoformat(start)).days
        flows = [] if not first else [(start, -rec.value[first - 1])]
        put, contribution = 0.0, []
        for hid, b in rec.by_holding.items():
            before = b["value"][first - 1] if first else 0.0
            gain = b["value"][-1] - before - sum(b["buys"][first:]) + sum(b["sells"][first:]) + sum(b["dividends"][first:])
            contribution.append({"id": hid, "name": names[hid], "amount": gain})
        for i in range(first, len(rec.days)):
            put = sum(b["sells"][i] + b["dividends"][i] - b["buys"][i] for b in rec.by_holding.values())
            if put:
                flows.append((rec.days[i], put))
        flows.append((today, rec.value[-1]))
        twr = index[-1] / 100 - 1
        bench_return = shown[-1] / 100 - 1 if shown else None
        yearly = lambda r: (1 + r) ** (365 / length) - 1 if r is not None and length >= 365 else None
        bench_years = {}
        if bench and len(bench):
            for y in sorted({d[:4] for d in rec.days}):
                a, z = bench.at(max(f"{int(y) - 1}-12-31", eve)), bench.at(min(f"{y}-12-31", today))
                bench_years[y] = z / a - 1 if a else None
        months = M.grouped_returns(rec, 7)
        traded = [(r, d) for r, d, t in zip(rec.returns, rec.days, rec.traded) if t]
        return {
            "start": start, "days": days, "value": rec.value[first:], "invested": rec.invested[first:], "index": index, "bench_index": shown,
            "drawdown": M.drawdowns([100.0] + index)[1:], "twr": twr, "twr_annual": yearly(twr), "bench_return": bench_return,
            "bench_annual": yearly(bench_return), "excess": twr - bench_return if bench_return is not None else None,
            # a rate per year from a few days of data is noise
            "xirr": M.xirr(flows) if length >= 30 else None, "length_days": length, "since": rec.days[0],
            "contribution": sorted(contribution, key=lambda c: -c["amount"]), "periods": M.period_returns(rec, today, bench),
            "months": months, "years": [{"year": y, "portfolio": r, "benchmark": bench_years.get(y)} for y, r in M.grouped_returns(rec, 4)],
            "rolling": M.rolling_year(rec)[::5] if len(rec.days) > 262 else [],
            "extremes": {"best_day": max(traded), "worst_day": min(traded), "best_month": max((r, m) for m, r in months),
                         "worst_month": min((r, m) for m, r in months)} if traded else None}

    def _allocation(self, rows, looks, insts, fx) -> dict:
        def grouped(share) -> list[dict]:
            acc: dict[str, float] = {}
            for r in rows:
                for name, part in share(r).items():
                    acc[name] = acc.get(name, 0) + r["weight"] * part
            return [{"name": n, "pct": p} for n, p in sorted(acc.items(), key=lambda x: -x[1])]

        def sectors(r):
            s = looks[r["id"]]["sectors"]
            total = sum(s.values())
            return {k: v / total for k, v in s.items()}

        def size(r):
            cap = insts[r["id"]]["info"].get("market_cap")
            if r["type"] != "stock":
                return {"Funds and bonds": 1}
            usd = cap * (fx.rate(r["currency"], "USD") or 0) if cap else 0
            return {next((n for n, floor in SIZES if usd > floor), "Unknown") if usd else "Unknown": 1}

        plain = lambda s: (s or "").upper().removesuffix(".TA")
        under: dict[str, dict] = {}
        for r in rows:
            parts = looks[r["id"]]["top"] if r["type"] == "fund" else [{"symbol": r["symbol"], "name": r["name"], "pct": 1.0}]
            for p in parts:
                u = under.setdefault(plain(p["symbol"]) or p["name"], {"name": p["name"], "symbol": plain(p["symbol"]), "pct": 0.0, "via": []})
                u["pct"] += r["weight"] * p["pct"]
                u["via"].append(r["symbol"] if r["type"] == "fund" else "direct")
        funds = [r for r in rows if r["type"] == "fund" and looks[r["id"]]["top"]]
        overlap = []
        for a in range(len(funds)):
            for b in range(a + 1, len(funds)):
                x, y = ({plain(p["symbol"]): p["pct"] for p in looks[funds[k]["id"]]["top"]} for k in (a, b))
                overlap.append({"a": funds[a]["name"], "b": funds[b]["name"], "pct": sum(min(x[s], y[s]) for s in x.keys() & y.keys())})
        targets = self.store.targets()
        total = sum(r["value"] for r in rows)
        kinds = {"stock": "Stocks", "fund": "Index funds & ETFs", "bond": "Bonds"}
        return {
            "types": grouped(lambda r: {kinds.get(r["type"], "Other"): 1}), "sectors": grouped(sectors),
            "regions": grouped(lambda r: {looks[r["id"]]["region"]: 1}), "currencies": grouped(lambda r: {r["currency"]: 1}),
            "sizes": sorted(grouped(size), key=lambda g: next((k for k, s in enumerate(SIZES) if s[0] == g["name"]), 9)),
            "underlying": sorted(under.values(), key=lambda u: -u["pct"])[:15],
            "overlap": sorted(overlap, key=lambda o: -o["pct"]),
            "proxied": sorted({f"{r['name']} (as {looks[r['id']]['via']})" for r in rows if looks[r["id"]].get("via")}),
            "opaque": [r["name"] for r in rows if r["type"] == "fund" and not looks[r["id"]]["top"]],
            "concentration": M.concentration([r["weight"] for r in rows]) if rows else None,
            "targets": [{"id": r["id"], "name": r["name"], "actual": r["weight"], "target": targets.get(r["id"]),
                         "trade": targets[r["id"]] * total - r["value"] if r["id"] in targets else None} for r in rows]}

    def _risk(self, holdings, values, fx, ccy, today, bench, sp, rec) -> dict:
        out: dict = {"sharpe": None, "sortino": None, "volatility": None, "record_days": sum(rec.traded), "needs_days": 60}
        daily = [r for r, t in zip(rec.returns, rec.traded) if t]
        if len(daily) >= 60:
            out["sharpe"], out["sortino"] = M.sharpe(daily, self.risk_free), M.sortino(daily, self.risk_free)
            days = [d for d, t in zip(rec.days, rec.traded) if t]
            if bench and (b := M.series_steps(bench, days)) and M.stdev(b) > 0:
                out["bench_sharpe"], out["bench_sortino"] = M.sharpe(b, self.risk_free), M.sortino(b, self.risk_free)
        be = M.behaviour(holdings, values, fx, ccy, today)
        if be is None:
            return out
        names, total = {h.id: h.name for h in holdings}, sum(values.values())
        out.update(volatility=M.volatility(be.portfolio_daily), var_pct=M.value_at_risk(be.portfolio_daily),
                   window=[be.days[0], be.days[-1]], left_out=[names[i] for i in be.left_out])
        out["var_amount"] = out["var_pct"] * total
        if bench and (b := M.series_steps(bench, be.days)):
            out["bench_volatility"] = M.volatility(b)
        enough = len(be.portfolio_weekly) >= 12
        weekly_beta = lambda s: M.beta(be.portfolio_weekly, w) if enough and s and (w := M.series_steps(s, be.week_ends)) else None
        out["beta"], sp_beta = weekly_beta(bench), weekly_beta(sp)
        if enough:
            var = M.cov(be.portfolio_weekly, be.portfolio_weekly)
            ids = sorted(be.weights, key=lambda i: -be.weights[i])
            out["contribution"] = [{"id": i, "name": names[i], "weight": be.weights[i],
                                    "share": be.weights[i] * M.cov(be.weekly[i], be.portfolio_weekly) / var if var > 1e-15 else 0} for i in ids]
            top = ids[:10]
            out["correlation"] = {"names": [names[i] for i in top],
                                  "matrix": [[1.0 if a == b else M.corr(be.weekly[a], be.weekly[b]) for b in top] for a in top]}
        if sp_beta is not None:
            out["stress_beta"] = sp_beta
            out["stress"] = [{"name": n, "market": m, "pct": max(-1.0, m * sp_beta), "amount": max(-1.0, m * sp_beta) * total}
                             for n, m in [("S&P 500 falls 10%", -0.10), ("S&P 500 falls 20%", -0.20)] + M.CRASHES]
        return out

    def _income(self, holdings, values, cost, fx, ccy, today, rec, insts) -> dict:
        months: dict[str, float] = {}
        for b in rec.by_holding.values():
            for d, a in zip(rec.days, b["dividends"]):
                if a:
                    months[d[:7]] = months.get(d[:7], 0) + a
        year_ago = M.months_back(today, 12)
        projected, per_year, by_holding, upcoming = {}, {}, [], []
        this_year = int(today[:4])
        for h in holdings:
            qty, rate = M.position(M.split_adjusted(h.txs, h.splits)).qty, fx.rate(h.currency, ccy)
            ttm = 0.0
            for d, a in h.dividends:
                amount = qty * a * rate
                if year_ago < d <= today:
                    ttm += amount
                    k = f"{int(d[:4]) + 1}-{d[5:7]}"
                    projected[k] = projected.get(k, 0) + amount
                if this_year - 6 < int(d[:4]) < this_year:
                    per_year[d[:4]] = per_year.get(d[:4], 0) + amount
            if ttm:
                by_holding.append({"id": h.id, "name": h.name, "amount": ttm, "yield": ttm / values[h.id] if values[h.id] else None})
            last = next((a for d, a in reversed(h.dividends) if d <= today), None)
            for kind, day in (("Ex-dividend", h.info.get("ex_dividend")), ("Payment", h.info.get("pay_date"))):
                if day and day >= today:
                    upcoming.append({"date": day, "kind": kind, "name": h.name, "estimate": qty * last * rate if last else None})
        annual, value = sum(b["amount"] for b in by_holding), sum(values.values())
        years = [{"year": str(y), "amount": per_year.get(str(y), 0.0)} for y in range(this_year - 5, this_year)]
        years = years[next((i for i, y in enumerate(years) if y["amount"]), len(years)):]
        growth = (years[-1]["amount"] / years[0]["amount"]) ** (1 / (len(years) - 1)) - 1 if len(years) > 1 and years[-1]["amount"] else None
        return {"received": sorted(months.items()), "received_total": sum(months.values()), "annual": annual,
                "yield": annual / value if value else None, "yield_on_cost": annual / cost if cost else None,
                "projected": sorted(projected.items()), "by_holding": sorted(by_holding, key=lambda b: -b["amount"]),
                "upcoming": sorted(upcoming, key=lambda u: u["date"]), "years": years, "growth": growth}

    def _news(self, rows, insts) -> list[dict]:
        linked = {r["id"]: insts[r["id"]]["company_id"] for r in rows if insts[r["id"]]["company_id"]}
        with self.store.lock:
            found = self.store.news_for(sorted(set(linked.values()))) if linked and self._has("company_news") else {}
        return [{"id": r["id"], "name": r["name"], "items": found[linked[r["id"]]]} for r in rows if linked.get(r["id"]) in found]
