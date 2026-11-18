from __future__ import annotations
import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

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
        """Link and score one article; None when it has nothing to do with a TASE company or sector."""
        if a.issuer and not self.universe.resolve(a.issuer):
            self.store.add_issuer(self.universe, a.issuer)  # an issuer on TASE is TASE-listed by definition
        return build_signal(a, self.cfg, self.linker.link(a))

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
