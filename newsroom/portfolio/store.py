"""Portfolio tables. They live in the same SQLite file as the news, with their own connection.

Prices, dividends and transactions are always in the instrument's main currency unit (shekels, not agorot).
Dates are ISO strings (YYYY-MM-DD), so they compare and sort as text."""
from __future__ import annotations
import json
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS pf_instruments(
  id INTEGER PRIMARY KEY, key TEXT UNIQUE,      -- y:LUMI.TA | f:5113022 | m:5113022 | x:<name>; helpers: bench: fx: proxy:
  role TEXT DEFAULT 'asset',                    -- asset | bench | fx | proxy
  provider TEXT, ref TEXT, symbol TEXT, paper_no TEXT, isin TEXT, name TEXT, type TEXT, exchange TEXT, currency TEXT,
  company_id TEXT, price REAL, prev_close REAL, price_date TEXT, info TEXT,
  checked_at TEXT, history_at TEXT, info_at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS pf_transactions(
  id INTEGER PRIMARY KEY, instrument_id INTEGER NOT NULL, kind TEXT NOT NULL, date TEXT NOT NULL,
  qty REAL NOT NULL, price REAL NOT NULL, fee REAL NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'manual', external_id TEXT, created_at TEXT,
  UNIQUE(source, external_id)                   -- a broker sync can send the same trade twice; manual rows have no id
);
CREATE INDEX IF NOT EXISTS ix_pf_tx ON pf_transactions(instrument_id, date);
CREATE TABLE IF NOT EXISTS pf_prices(
  instrument_id INTEGER, date TEXT, close REAL, PRIMARY KEY(instrument_id, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pf_events(
  instrument_id INTEGER, date TEXT, kind TEXT, value REAL,   -- dividend: per share; split: new shares per old one
  PRIMARY KEY(instrument_id, date, kind)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pf_cash(currency TEXT PRIMARY KEY, amount REAL);
CREATE TABLE IF NOT EXISTS pf_targets(instrument_id INTEGER PRIMARY KEY, pct REAL);
CREATE TABLE IF NOT EXISTS pf_settings(key TEXT PRIMARY KEY, value TEXT);   -- layout, currency, ... as JSON
-- Everything the search bar can suggest, downloaded from public lists and refreshed weekly.
CREATE TABLE IF NOT EXISTS pf_catalog(
  key TEXT PRIMARY KEY, symbol TEXT, paper_no TEXT, name TEXT, name_he TEXT, type TEXT, market TEXT, currency TEXT,
  weight REAL DEFAULT 0, origin TEXT
);
"""
INSTRUMENT_FIELDS = ("key", "role", "provider", "ref", "symbol", "paper_no", "isin", "name", "type", "exchange", "currency",
                     "company_id", "price", "prev_close", "price_date", "info", "checked_at", "history_at", "info_at", "error")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PortfolioStore:
    """One connection shared by the request threads and the refresh job; every method takes the lock."""

    def __init__(self, path: str):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.executescript(SCHEMA)
        self.db.commit()

    def _all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def _one(self, sql: str, args=()) -> dict | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    def _run(self, sql: str, args=()) -> sqlite3.Cursor:
        with self.lock, self.db:
            return self.db.execute(sql, args)

    # ---- instruments ---------------------------------------------------------------------------
    @staticmethod
    def _parsed(r: dict | None) -> dict | None:
        if r is not None:
            r["info"] = json.loads(r["info"] or "{}")
        return r

    def instrument(self, iid: int) -> dict | None:
        return self._parsed(self._one("SELECT * FROM pf_instruments WHERE id=?", (iid,)))

    def by_key(self, key: str) -> dict | None:
        return self._parsed(self._one("SELECT * FROM pf_instruments WHERE key=?", (key,)))

    def by_code(self, paper_no: str | None = None, isin: str | None = None) -> dict | None:
        return self._parsed(self._one("SELECT * FROM pf_instruments WHERE role='asset' AND ((? IS NOT NULL AND paper_no=?) "
                                      "OR (? IS NOT NULL AND isin=?)) ORDER BY id LIMIT 1", (paper_no, paper_no, isin, isin)))

    def instruments(self, role: str) -> list[dict]:
        return [self._parsed(r) for r in self._all("SELECT * FROM pf_instruments WHERE role=? ORDER BY id", (role,))]

    def held(self) -> list[dict]:
        """Every instrument that has at least one transaction, including fully sold ones."""
        return [self._parsed(r) for r in self._all(
            "SELECT * FROM pf_instruments WHERE id IN (SELECT instrument_id FROM pf_transactions) ORDER BY id")]

    def upsert(self, key: str, **fields) -> int:
        """Create or update an instrument; only the given fields change."""
        bad = set(fields) - set(INSTRUMENT_FIELDS)
        if bad:
            raise ValueError(f"unknown instrument fields: {bad}")
        if "info" in fields:
            fields["info"] = json.dumps(fields["info"] or {}, ensure_ascii=False)
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO pf_instruments(key) VALUES(?)", (key,))
            if fields:
                self.db.execute(f"UPDATE pf_instruments SET {', '.join(f + '=?' for f in fields)} WHERE key=?",
                                (*fields.values(), key))
            return self.db.execute("SELECT id FROM pf_instruments WHERE key=?", (key,)).fetchone()["id"]

    # ---- prices & events -----------------------------------------------------------------------
    def save_prices(self, iid: int, history: dict[str, float], replace: bool = False) -> None:
        with self.lock, self.db:
            if replace and history:
                # A split rescales the source's whole history, so a full download replaces the old rows.
                self.db.execute("DELETE FROM pf_prices WHERE instrument_id=? AND date>=?", (iid, min(history)))
            self.db.executemany("INSERT OR REPLACE INTO pf_prices VALUES(?,?,?)", [(iid, d, p) for d, p in history.items()])

    def prices(self, iid: int) -> list[tuple[str, float]]:
        with self.lock:
            return [(r[0], r[1]) for r in self.db.execute(
                "SELECT date, close FROM pf_prices WHERE instrument_id=? ORDER BY date", (iid,))]

    def save_events(self, iid: int, kind: str, events: dict[str, float]) -> None:
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO pf_events VALUES(?,?,?,?)", [(iid, d, kind, v) for d, v in events.items()])

    def events(self, iid: int, kind: str) -> list[tuple[str, float]]:
        with self.lock:
            return [(r[0], r[1]) for r in self.db.execute(
                "SELECT date, value FROM pf_events WHERE instrument_id=? AND kind=? ORDER BY date", (iid, kind))]

    # ---- transactions --------------------------------------------------------------------------
    def transactions(self, iid: int | None = None) -> list[dict]:
        where, args = ("WHERE instrument_id=?", (iid,)) if iid is not None else ("", ())
        return self._all(f"SELECT * FROM pf_transactions {where} ORDER BY date, CASE kind WHEN 'buy' THEN 0 ELSE 1 END, id", args)

    def transaction(self, tid: int) -> dict | None:
        return self._one("SELECT * FROM pf_transactions WHERE id=?", (tid,))

    def add_transaction(self, iid: int, kind: str, date: str, qty: float, price: float, fee: float = 0,
                        source: str = "manual", external_id: str | None = None) -> int | None:
        """The new row's id, or None when this source already sent this external_id."""
        cur = self._run("INSERT OR IGNORE INTO pf_transactions(instrument_id,kind,date,qty,price,fee,source,external_id,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", (iid, kind, date, qty, price, fee, source, external_id, now()))
        return cur.lastrowid if cur.rowcount else None

    def update_transaction(self, tid: int, kind: str, date: str, qty: float, price: float, fee: float) -> None:
        self._run("UPDATE pf_transactions SET kind=?, date=?, qty=?, price=?, fee=? WHERE id=?", (kind, date, qty, price, fee, tid))

    def delete_transaction(self, tid: int) -> bool:
        return self._run("DELETE FROM pf_transactions WHERE id=?", (tid,)).rowcount > 0

    # ---- cash, targets, settings ----------------------------------------------------------------
    def cash(self) -> dict[str, float]:
        return {r["currency"]: r["amount"] for r in self._all("SELECT * FROM pf_cash")}

    def set_cash(self, currency: str, amount: float) -> None:
        if amount:
            self._run("INSERT OR REPLACE INTO pf_cash VALUES(?,?)", (currency, amount))
        else:
            self._run("DELETE FROM pf_cash WHERE currency=?", (currency,))

    def targets(self) -> dict[int, float]:
        return {r["instrument_id"]: r["pct"] for r in self._all("SELECT * FROM pf_targets")}

    def set_targets(self, targets: dict[int, float]) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM pf_targets")
            self.db.executemany("INSERT INTO pf_targets VALUES(?,?)", [(i, p) for i, p in targets.items() if p])

    def setting(self, key: str, default=None):
        r = self._one("SELECT value FROM pf_settings WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value) -> None:
        if value is None:
            self._run("DELETE FROM pf_settings WHERE key=?", (key,))
        else:
            self._run("INSERT OR REPLACE INTO pf_settings VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    # ---- news (read-only, from the NewsRoom tables) ----------------------------------------------
    def news_for(self, company_ids: list[str], per_company: int = 5) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for cid in company_ids:
            rows = self._all(
                "SELECT n.uid, n.title, n.url, n.source, n.published, n.score, n.relation, a.action, a.headline "
                "FROM company_news n LEFT JOIN advice a ON a.uid = n.uid WHERE n.company_id=? "
                "ORDER BY n.published DESC LIMIT ?", (cid, per_company))
            if rows:
                out[cid] = rows
        return out
