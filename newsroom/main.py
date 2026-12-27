from __future__ import annotations
import argparse
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .advisor import Advisor, NewsItem
from .classify import classify
from .extract import accepted, extract_companies
from .linker import Linker, load_taxonomy
from .notify import EmailNotifier
from .portfolio.service import PortfolioService
from .report import build_update
from .scoring import build_signal
from .sources import fetch_all
from .storage import Store
from .universe import load_seed

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("newsroom")


def data_path(value: str) -> Path:
    """Resolve db/log locations. %LOCALAPPDATA%-style variables work, and the folder is created.
    The project may live in OneDrive, which must not sync a live SQLite file."""
    p = Path(os.path.expandvars(value))
    p = p if p.is_absolute() else ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def load_config(path: str | None = None) -> dict:
    with open(path or ROOT / "newsroom" / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def in_quiet_hours(cfg: dict) -> bool:
    q = cfg.get("quiet_hours")
    if not q:
        return False
    h = datetime.now().hour
    start, end = q["start"], q["end"]
    return (start <= h or h < end) if start > end else (start <= h < end)


class App:
    """Wires config, DB, TASE universe, linker and notifier together."""

    def __init__(self, cfg: dict, store: Store, notifier: EmailNotifier):
        self.cfg, self.store, self.notifier = cfg, store, notifier
        taxonomy = load_taxonomy(ROOT / cfg.get("sectors_yaml", "data/sectors.yaml"))
        store.sync_universe(load_seed(ROOT / cfg.get("universe_csv", "data/universe.csv")), taxonomy.sectors)
        self.universe = store.load_universe()
        self.linker = Linker(self.universe, taxonomy)
        self.advisor = Advisor(cfg, ROOT)

    def evaluate(self, a):
        """Link and score one article. A company named in the headline that is not in the list yet is
        added to it first, so the article links to it. None only for pure noise (see build_signal)."""
        if a.issuer and not self.universe.resolve(a.issuer):
            self.store.add_issuer(self.universe, a.issuer)  # an issuer on TASE is TASE-listed by definition
        links = self.linker.link(a)
        if not a.preset and self._discover(a, links):
            links = self.linker.link(a)  # the new companies are matchable now
        return build_signal(a, self.cfg, links)

    def _discover(self, a, links) -> bool:
        """Add companies named in the headline that the list does not know. True if any were added."""
        has_event = classify(a.title) is not None
        direct_sectors = {l.id for l in links if l.kind == "sector" and l.relation == "direct"}
        added = False
        for c in extract_companies(a.title):
            if self.universe.resolve(c.name) or not accepted(c, has_event, bool(direct_sectors)):
                continue
            sector = next(iter(direct_sectors)) if len(direct_sectors) == 1 else None
            self.store.add_company(self.universe, c.name, "news", sector)
            log.info("New company added to the list: %s (from: %s)", c.name, a.title[:80])
            added = True
        return added

    def _advise(self, uid, title, summary, event_type, companies, sectors, use_llm: bool = True) -> None:
        if not self.advisor.enabled:
            return
        try:
            adv = self.advisor.advise(NewsItem(title, summary, event_type, companies, sectors), use_llm)
            self.store.save_advice(uid, adv.as_dict())
        except Exception:  # noqa: BLE001 - advice must never break the poll
            log.exception("Advice failed for %s", title[:60])

    def _backfill_advice(self) -> None:
        """Articles stored before advice existed (or whose advice failed) get the rule-based version."""
        rows = self.store.without_advice()
        if not rows:
            return
        ents = self.store.entities([r["uid"] for r in rows])
        for r in rows:
            e = ents[r["uid"]]
            self._advise(r["uid"], r["title"], "", r["event_type"] or "general_news", e["companies"], e["sectors"],
                         use_llm=False)

    def _auto_archive(self) -> None:
        """News older than auto_archive_hours moves to the archive, unless it is highlighted."""
        hours = self.cfg.get("auto_archive_hours", 48)
        try:
            moved = self.store.auto_archive(hours)
        except Exception:  # noqa: BLE001 - housekeeping must never stop a poll
            log.exception("Auto-archive failed")
            return
        if moved:
            log.info("Auto-archived %d item(s) older than %s h.", moved, hours)

    def run_cycle(self, dry_run: bool = False) -> int:
        """One poll. Emails (new items + 24h report) only if this poll found new relevant news."""
        cfg, store = self.cfg, self.store
        self._auto_archive()
        bootstrap = store.is_empty() and cfg.get("bootstrap_silent", True)
        fresh_cut = datetime.now(timezone.utc) - timedelta(minutes=cfg.get("fresh_minutes", 20))
        min_score = cfg.get("email_min_score", 17)

        articles = fetch_all(cfg)
        if bootstrap:
            log.info("First run: recording %d existing articles silently (no email).", len(articles))
        new_relevant = new_saved = 0
        self.advisor.start_poll()
        for a in articles:
            if store.seen(a.uid):
                continue
            sig = self.evaluate(a)
            if sig is None:
                store.save(a, None)  # not about any TASE company/sector; remember it so we skip it next time
                continue
            fresh = (not bootstrap and sig.score >= min_score
                     and (a.published is None or a.published >= fresh_cut)
                     and not store.is_duplicate_story(a.title, sig.event_type, {
                         l.id for l in sig.links if l.kind == "company" and l.relation == "direct"}))
            store.save(a, sig, pending=fresh)
            self._advise(a.uid, a.title, a.summary, sig.event_type,
                         [{"id": l.id, "name": l.name, "relation": l.relation} for l in sig.links if l.kind == "company"],
                         [{"id": l.id, "name": l.name, "relation": l.relation} for l in sig.links if l.kind == "sector"])
            new_relevant += fresh
            new_saved += 1

        self._backfill_advice()
        store.set_meta("last_poll", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        store.set_meta("last_poll_new", str(new_saved))
        store.set_meta("poll_minutes", str(cfg.get("poll_minutes", 5)))

        pending = store.pending_email()
        log.info("Poll done: %d new item(s) trigger an email, %d waiting in total.", new_relevant, len(pending))
        if not pending:
            return 0
        if in_quiet_hours(cfg):
            log.info("Quiet hours: holding %d item(s).", len(pending))
            return 0
        report = store.report_rows(cfg.get("report_hours", 24))
        ents = store.entities(sorted({r["uid"] for r in pending} | {r["uid"] for r in report}))
        subject, text, body = build_update(pending, report, ents, cfg.get("report_hours", 24))
        try:
            self.notifier.send_update(subject, text, body)
        except Exception:  # noqa: BLE001 - keep the items pending; they go out with the next poll
            log.exception("Email failed; will retry next poll.")
            return 0
        if not dry_run:
            store.mark_emailed([r["uid"] for r in pending])
        return len(pending)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="newsroom")
    ap.add_argument("--once", action="store_true", help="run a single poll and exit")
    ap.add_argument("--dry-run", action="store_true", help="print the email instead of sending it")
    ap.add_argument("--test-notify", action="store_true", help="send a test email and exit")
    ap.add_argument("--no-web", action="store_true", help="poll only, do not start the web UI")
    ap.add_argument("--config")
    args = ap.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):  # Hebrew in log lines must not crash a cp1252 console
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    load_dotenv(ROOT / ".env")
    cfg = load_config(args.config)
    db_path, log_path = data_path(cfg.get("db_path", "newsroom.db")), data_path(cfg.get("log_path", "newsroom.log"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(log_path, encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    notifier = EmailNotifier(cfg, dry_run=args.dry_run)

    if args.test_notify:
        notifier.send_test()
        return 0

    app = App(cfg, Store(str(db_path)), notifier)
    if args.once:
        app.run_cycle(args.dry_run)
        return 0

    from apscheduler.schedulers.background import BackgroundScheduler
    minutes = cfg.get("poll_minutes", 5)
    sched = BackgroundScheduler(timezone=cfg.get("timezone", "Asia/Jerusalem"))
    sched.add_job(app.run_cycle, "interval", minutes=minutes, next_run_time=datetime.now(),
                  max_instances=1, coalesce=True, id="poll")
    portfolio = None
    if (cfg.get("portfolio") or {}).get("enabled", True):
        portfolio = PortfolioService(str(db_path), cfg)
        # Its own job in its own thread: slow price sources must not delay the news.
        sched.add_job(portfolio.refresh, "interval", minutes=(cfg.get("portfolio") or {}).get("refresh_minutes", 15),
                      next_run_time=datetime.now(), max_instances=1, coalesce=True, id="portfolio")
        from .portfolio import ibkr
        if ibkr.configured():          # Interactive Brokers trades, once a day (its reports are updated daily)
            sched.add_job(ibkr.sync, "interval", args=[portfolio], hours=24, next_run_time=datetime.now(),
                          max_instances=1, coalesce=True, id="ibkr")
    sched.start()
    log.info("NewsRoom started: polling every %s min. Database: %s", minutes, db_path)
    try:
        web = cfg.get("web") or {}
        if web.get("enabled", True) and not args.no_web:
            from .web import serve
            serve(cfg, str(db_path), portfolio)           # blocks; the poller keeps running in its own thread
        else:
            import time
            while True:
                time.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        log.info("Stopped.")
    finally:
        sched.shutdown(wait=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
