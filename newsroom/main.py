from __future__ import annotations
import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .classify import classify
from .extract import accepted, extract_companies
from .linker import Linker, load_taxonomy
from .notify import EmailNotifier
from .report import build_update
from .scoring import build_signal
from .sources import fetch_all
from .storage import Store
from .universe import load_seed

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("newsroom")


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

    def run_cycle(self, dry_run: bool = False) -> int:
        """One poll. Emails (new items + 24h report) only if this poll found new relevant news."""
        cfg, store = self.cfg, self.store
        bootstrap = store.is_empty() and cfg.get("bootstrap_silent", True)
        fresh_cut = datetime.now(timezone.utc) - timedelta(minutes=cfg.get("fresh_minutes", 20))
        min_score = cfg.get("email_min_score", 25)

        articles = fetch_all(cfg)
        if bootstrap:
            log.info("First run: recording %d existing articles silently (no email).", len(articles))
        new_relevant = 0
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
            new_relevant += fresh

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
    ap.add_argument("--config")
    args = ap.parse_args(argv)

    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(ROOT / "newsroom.log", encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config(args.config)
    notifier = EmailNotifier(cfg, dry_run=args.dry_run)

    if args.test_notify:
        notifier.send_test()
        return 0

    app = App(cfg, Store(str(ROOT / cfg.get("db_path", "newsroom.db"))), notifier)
    if args.once:
        app.run_cycle(args.dry_run)
        return 0

    from apscheduler.schedulers.blocking import BlockingScheduler
    sched = BlockingScheduler(timezone=cfg.get("timezone", "Asia/Jerusalem"))
    sched.add_job(app.run_cycle, "interval", minutes=cfg.get("poll_minutes", 10),
                  next_run_time=datetime.now(), max_instances=1, coalesce=True, id="poll")
    log.info("NewsRoom started: polling every %s min.", cfg.get("poll_minutes", 10))
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
