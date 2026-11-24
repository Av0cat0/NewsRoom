from __future__ import annotations
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from .models import Article, Signal
from .universe import Company, Universe, infer_sector, norm, split_aliases

SCHEMA = """
CREATE TABLE IF NOT EXISTS sectors(
  id TEXT PRIMARY KEY, name_en TEXT, name_he TEXT
);
CREATE TABLE IF NOT EXISTS companies(
  id TEXT PRIMARY KEY, name_en TEXT, name_he TEXT, sector_id TEXT, parent_id TEXT,
  origin TEXT                      -- seed (universe.csv) | tase_api (auto-added from TASE offerings)
);
CREATE TABLE IF NOT EXISTS company_aliases(
  company_id TEXT, alias TEXT, weak INTEGER DEFAULT 0, PRIMARY KEY(company_id, alias)
);
CREATE TABLE IF NOT EXISTS articles(
  uid TEXT PRIMARY KEY, source TEXT, title TEXT, url TEXT, published TEXT, fetched_at TEXT,
  event_type TEXT, score REAL, amount_usd REAL, why TEXT,
  relevant INTEGER DEFAULT 0,      -- linked to at least one TASE company or sector
  pending_email INTEGER DEFAULT 0, -- fresh + above threshold, waiting to be mailed
  emailed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_articles_fetched ON articles(fetched_at);
CREATE TABLE IF NOT EXISTS article_companies(
  uid TEXT, company_id TEXT, relation TEXT, reason TEXT, PRIMARY KEY(uid, company_id)
);
CREATE TABLE IF NOT EXISTS article_sectors(
  uid TEXT, sector_id TEXT, relation TEXT, reason TEXT, PRIMARY KEY(uid, sector_id)
);
CREATE INDEX IF NOT EXISTS ix_ac_company ON article_companies(company_id);

-- One row per (company, article): an article about 3 companies gives 3 rows, a company in 2 articles gives 2.
CREATE TABLE IF NOT EXISTS company_news(
  company_id TEXT, company_name TEXT, sector_id TEXT, uid TEXT,
  relation TEXT, reason TEXT,
  title TEXT, url TEXT, source TEXT, published TEXT, event_type TEXT, score REAL,
  PRIMARY KEY(company_id, uid)
);
CREATE INDEX IF NOT EXISTS ix_cn_uid ON company_news(uid);
CREATE INDEX IF NOT EXISTS ix_cn_time ON company_news(published);
CREATE INDEX IF NOT EXISTS ix_as_sector ON article_sectors(sector_id);

-- News the user has dealt with in the web UI. A snapshot, so the archive grid needs nothing else; the row in
-- `articles` stays (it is what stops the poller treating the story as new again).
CREATE TABLE IF NOT EXISTS archived_articles(
  uid TEXT PRIMARY KEY, archived_at TEXT, title TEXT, url TEXT, source TEXT, published TEXT,
  event_type TEXT, score REAL, companies TEXT, sectors TEXT    -- companies/sectors: JSON [{name, relation}]
);
-- Suggested action per article (rules or LLM), shown in the web grid.
CREATE TABLE IF NOT EXISTS advice(
  uid TEXT PRIMARY KEY, action TEXT, direction TEXT, headline TEXT, instruments TEXT,  -- instruments: JSON list
  rationale TEXT, risks TEXT, horizon TEXT, confidence REAL, source TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

-- One row per (article, company-or-sector) for analysis: SELECT * FROM v_news_entities WHERE ...
CREATE VIEW IF NOT EXISTS v_news_entities AS
SELECT a.uid, COALESCE(a.published, a.fetched_at) AS news_time, a.source, a.title, a.url, a.event_type, a.score,
       'company' AS entity_type, c.id AS entity_id, c.name_en AS entity_name, c.sector_id AS sector_id,
       x.relation, x.reason
FROM articles a JOIN article_companies x ON x.uid = a.uid JOIN companies c ON c.id = x.company_id
UNION ALL
SELECT a.uid, COALESCE(a.published, a.fetched_at), a.source, a.title, a.url, a.event_type, a.score,
       'sector', s.id, s.name_en, s.id, x.relation, x.reason
FROM articles a JOIN article_sectors x ON x.uid = a.uid JOIN sectors s ON s.id = x.sector_id;
"""
_TOK = re.compile(r"\w{3,}", re.UNICODE)


def tokens(title: str) -> set[str]:
    return {t.lower() for t in _TOK.findall(title)}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str):
        # The poller thread and the web server each use a Store; WAL lets them read while the other writes.
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=10000")
        cols = [r["name"] for r in self.db.execute("PRAGMA table_info(articles)")]
        if cols and "relevant" not in cols:  # pre-linking schema: keep the old rows, start a fresh table
            self.db.execute("ALTER TABLE articles RENAME TO articles_v1")
            self.db.execute("DROP INDEX IF EXISTS ix_fetched")
        self.db.executescript(SCHEMA)
        self._backfill_company_news()

    _COMPANY_NEWS_SQL = (
        "INSERT OR IGNORE INTO company_news(company_id,company_name,sector_id,uid,relation,reason,"
        "title,url,source,published,event_type,score) "
        "SELECT c.id, c.name_en, c.sector_id, a.uid, x.relation, x.reason, a.title, a.url, a.source, "
        "COALESCE(a.published, a.fetched_at), a.event_type, a.score "
        "FROM article_companies x JOIN articles a ON a.uid=x.uid JOIN companies c ON c.id=x.company_id")

    def _backfill_company_news(self) -> None:
        """Databases created before company_news existed: fill it from the links already stored."""
        if self.db.execute("SELECT 1 FROM company_news LIMIT 1").fetchone() is None:
            self.db.execute(self._COMPANY_NEWS_SQL)
            self.db.commit()

    # ---- universe ----------------------------------------------------------------------------
    def sync_universe(self, seed_rows: list[dict], sectors: dict[str, tuple[str, str]]) -> None:
        """Make the DB match data/universe.csv + sectors.yaml (auto-added companies are kept)."""
        for sid, (en, he) in sectors.items():
            self.db.execute("INSERT OR REPLACE INTO sectors VALUES(?,?,?)", (sid, en, he))
        for r in seed_rows:
            if r["sector"] and r["sector"] not in sectors:
                raise ValueError(f"universe.csv: company {r['id']!r} has unknown sector {r['sector']!r}")
            self.db.execute("INSERT OR REPLACE INTO companies VALUES(?,?,?,?,?,?)",
                            (r["id"], r["name_en"], r["name_he"], r["sector"] or None, r["parent"] or None, "seed"))
            self.db.execute("DELETE FROM company_aliases WHERE company_id=?", (r["id"],))
            rows = [(r["id"], a, 0) for a in split_aliases(r["aliases"])] + \
                   [(r["id"], a, 1) for a in split_aliases(r["weak_aliases"])]
            self.db.executemany("INSERT OR IGNORE INTO company_aliases VALUES(?,?,?)", rows)
        self.db.commit()

    def load_universe(self) -> Universe:
        u = Universe()
        aliases: dict[str, tuple[list[str], list[str]]] = {}
        for r in self.db.execute("SELECT company_id, alias, weak FROM company_aliases"):
            aliases.setdefault(r["company_id"], ([], []))[r["weak"]].append(r["alias"])
        for r in self.db.execute("SELECT * FROM companies"):
            strong, weak = aliases.get(r["id"], ([], []))
            u.add(Company(r["id"], r["name_en"] or "", r["name_he"] or "", r["sector_id"], r["parent_id"], r["origin"]),
                  strong, weak)
        return u

    def add_company(self, universe: Universe, name: str, origin: str, sector: str | None = None) -> str:
        """Add a company the project has not seen before and make it matchable straight away.
        origin: 'tase_api' (issuer in the TASE offerings feed) or 'news' (name found in a headline)."""
        name = name.strip()
        cid = ("tase_" if origin == "tase_api" else "news_") + re.sub(r"\W+", "_", norm(name)).strip("_")
        sector = sector or infer_sector(name)  # best effort; a non-seed origin marks the sector as inferred
        he = name if re.match(r"[א-ת]", name) else ""
        c = Company(cid, name, he, sector, None, origin)
        self.db.execute("INSERT OR IGNORE INTO companies VALUES(?,?,?,?,?,?)", (cid, name, he, sector, None, origin))
        self.db.commit()
        universe.add(c)
        return cid

    def add_issuer(self, universe: Universe, name: str) -> str:
        """An issuer seen on TASE but not in the list: it is TASE-listed by definition, so add it."""
        return self.add_company(universe, name, "tase_api")

    # ---- articles ----------------------------------------------------------------------------
    def is_empty(self) -> bool:
        return self.db.execute("SELECT 1 FROM articles LIMIT 1").fetchone() is None

    def seen(self, uid: str) -> bool:
        return self.db.execute("SELECT 1 FROM articles WHERE uid=?", (uid,)).fetchone() is not None

    def save(self, a: Article, sig: Signal | None, pending: bool = False) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO articles(uid,source,title,url,published,fetched_at,event_type,score,amount_usd,why,relevant,pending_email) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (a.uid, a.source, a.title, a.url, a.published.isoformat() if a.published else None, _now(),
             sig.event_type if sig else None, sig.score if sig else None, sig.amount_usd if sig else None,
             sig.why if sig else None, 1 if sig else 0, 1 if pending else 0))
        if sig:
            for l in sig.links:
                table, col = ("article_companies", "company_id") if l.kind == "company" else ("article_sectors", "sector_id")
                self.db.execute(f"INSERT OR IGNORE INTO {table}(uid,{col},relation,reason) VALUES(?,?,?,?)",
                                (a.uid, l.id, l.relation, l.reason))
            self.db.execute(self._COMPANY_NEWS_SQL + " WHERE x.uid=?", (a.uid,))
        self.db.commit()

    def is_duplicate_story(self, title: str, event_type: str, company_ids: set[str] = frozenset(),
                           hours: int = 48, threshold: float = 0.55) -> bool:
        """Was a near-identical headline about the same company/event already emailed?
        Two headlines only count as one story if they don't name different companies - otherwise
        templated titles ('TASE upcoming bond offering: X') would swallow each other."""
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        mine = tokens(title)
        if not mine:
            return False
        for r in self.db.execute(
                "SELECT uid, title FROM articles WHERE emailed_at IS NOT NULL AND event_type=? AND fetched_at>=?",
                (event_type, since)):
            other = tokens(r["title"])
            if not other or len(mine & other) / len(mine | other) < threshold:
                continue
            theirs = {x["company_id"] for x in self.db.execute(
                "SELECT company_id FROM article_companies WHERE uid=? AND relation='direct'", (r["uid"],))}
            if company_ids and theirs and not (company_ids & theirs):
                continue
            return True
        return False

    # ---- email queue & report ----------------------------------------------------------------
    def pending_email(self):
        return self.db.execute(
            "SELECT * FROM articles WHERE pending_email=1 AND emailed_at IS NULL ORDER BY score DESC").fetchall()

    def mark_emailed(self, uids: list[str]) -> None:
        self.db.executemany("UPDATE articles SET emailed_at=?, pending_email=0 WHERE uid=?", [(_now(), u) for u in uids])
        self.db.commit()

    def report_rows(self, hours: int = 24):
        """Everything relevant from the last `hours` (by publish time, else fetch time)."""
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        return self.db.execute(
            "SELECT * FROM articles WHERE relevant=1 AND COALESCE(published, fetched_at) >= ? "
            "ORDER BY score DESC", (since,)).fetchall()

    def entities(self, uids: list[str]) -> dict[str, dict[str, list[dict]]]:
        out: dict[str, dict[str, list[dict]]] = {u: {"companies": [], "sectors": []} for u in uids}
        for i in range(0, len(uids), 500):
            chunk = uids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for r in self.db.execute(
                    f"SELECT x.uid, c.id AS id, c.name_en AS name, x.relation, x.reason FROM article_companies x "
                    f"JOIN companies c ON c.id=x.company_id WHERE x.uid IN ({marks}) ORDER BY x.relation, c.name_en", chunk):
                out[r["uid"]]["companies"].append(dict(r))
            for r in self.db.execute(
                    f"SELECT x.uid, s.id AS id, s.name_en AS name, x.relation, x.reason FROM article_sectors x "
                    f"JOIN sectors s ON s.id=x.sector_id WHERE x.uid IN ({marks}) ORDER BY x.relation, s.name_en", chunk):
                out[r["uid"]]["sectors"].append(dict(r))
        return out

    # ---- web UI: grid, archive, advice -------------------------------------------------------
    def _decorate(self, rows: list[sqlite3.Row]) -> list[dict]:
        uids = [r["uid"] for r in rows]
        ents, adv = self.entities(uids), self.advice_for(uids)
        out = []
        for r in rows:
            d = dict(r)
            e = ents.get(r["uid"], {"companies": [], "sectors": []})
            d["companies"] = [{"name": c["name"], "relation": c["relation"]} for c in e["companies"]]
            d["sectors"] = [{"name": s["name"], "relation": s["relation"]} for s in e["sectors"]]
            d["advice"] = adv.get(r["uid"])
            out.append(d)
        return out

    def grid_rows(self, days: float = 7, include_noise: bool = False, limit: int = 5000) -> list[dict]:
        """Active news for the web grid: everything not archived, newest first."""
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = self.db.execute(
            "SELECT uid, title, url, source, published, fetched_at, event_type, score, relevant FROM articles "
            "WHERE COALESCE(published, fetched_at) >= ? AND (relevant=1 OR ?) "
            "AND uid NOT IN (SELECT uid FROM archived_articles) "
            "ORDER BY COALESCE(published, fetched_at) DESC LIMIT ?", (since, 1 if include_noise else 0, limit)).fetchall()
        return self._decorate(rows)

    def archive(self, uid: str) -> bool:
        a = self.db.execute("SELECT * FROM articles WHERE uid=?", (uid,)).fetchone()
        if a is None:
            return False
        e = self.entities([uid])[uid]
        pick = lambda items: json.dumps([{"name": i["name"], "relation": i["relation"]} for i in items], ensure_ascii=False)
        self.db.execute(
            "INSERT OR REPLACE INTO archived_articles VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, _now(), a["title"], a["url"], a["source"], a["published"] or a["fetched_at"], a["event_type"],
             a["score"], pick(e["companies"]), pick(e["sectors"])))
        self.db.commit()
        return True

    def unarchive(self, uid: str) -> bool:
        cur = self.db.execute("DELETE FROM archived_articles WHERE uid=?", (uid,))
        self.db.commit()
        return cur.rowcount > 0

    def archived_rows(self, limit: int = 5000) -> list[dict]:
        out = []
        rows = self.db.execute("SELECT * FROM archived_articles ORDER BY archived_at DESC LIMIT ?", (limit,)).fetchall()
        adv = self.advice_for([r["uid"] for r in rows])
        for r in rows:
            d = dict(r)
            d["companies"], d["sectors"] = json.loads(d["companies"] or "[]"), json.loads(d["sectors"] or "[]")
            d["advice"] = adv.get(r["uid"])
            out.append(d)
        return out

    def save_advice(self, uid: str, adv: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO advice VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (uid, adv["action"], adv["direction"], adv["headline"], json.dumps(adv["instruments"], ensure_ascii=False),
             adv["rationale"], adv["risks"], adv.get("horizon", ""), adv["confidence"], adv["source"], _now()))
        self.db.commit()

    def advice_for(self, uids: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for i in range(0, len(uids), 500):
            chunk = uids[i:i + 500]
            for r in self.db.execute(
                    f"SELECT * FROM advice WHERE uid IN ({','.join('?' * len(chunk))})", chunk):
                d = dict(r)
                d["instruments"] = json.loads(d["instruments"] or "[]")
                out[r["uid"]] = d
        return out

    def without_advice(self, days: float = 7, limit: int = 200) -> list[sqlite3.Row]:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        return self.db.execute(
            "SELECT uid, title, event_type FROM articles WHERE relevant=1 AND COALESCE(published, fetched_at) >= ? "
            "AND uid NOT IN (SELECT uid FROM advice) ORDER BY score DESC LIMIT ?", (since, limit)).fetchall()

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, value))
        self.db.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default
