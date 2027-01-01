"""Try every news and price source once a day, and open a GitHub issue for one that stopped working.

  python tools/check_sources.py              the daily check; does nothing when today's check is already done
  python tools/check_sources.py --dry-run    check now and only print: no issue, nothing remembered

install_source_check.ps1 runs it every hour, so a day that starts offline is checked later. There is no AI in it.
Issues are public: they hold the source's name, the kind of failure and dates. The price checks ask for well-known
securities, never for what the owner holds. Exit code: 0 done, 1 GitHub did not take a report, 3 no internet."""
from __future__ import annotations
import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from newsroom import tase                                                          # noqa: E402
from newsroom.main import data_path, load_config                                   # noqa: E402
from newsroom.portfolio.catalog import Catalog                                     # noqa: E402
from newsroom.portfolio.prices import Funder, Quote, SourceError, TheMarker, Yahoo, make_client      # noqa: E402
from newsroom.portfolio.service import BENCHMARKS                                  # noqa: E402
from newsroom.sources import fetch_feed                                            # noqa: E402

log = logging.getLogger("newsroom.source_check")
TRIES, PAUSE = 3, 180            # a failure counts when all tries fail, this many seconds apart
LIMITED_DAYS = 3                 # "too many requests" passes by itself, so it is reported only after this many days in a row
RECENT = 2                       # days; a source with no story newer than this is quiet today
QUIET_DAYS = 5                   # quiet on this many checked days in a row; `quiet_days` in config.yaml changes it per source
OLD_PRICE = 10                   # days; longer than any holiday of the exchanges
RECENTLY_CLOSED = 3              # days without a new report after an issue is closed: the fix may not be deployed yet
MANY = 5                         # more broken sources than this share one issue
ONLINE = "http://www.msftconnecttest.com/connecttest.txt"      # what Windows itself asks to see if there is internet
OK, FAILED, LIMITED, QUIET = "ok", "failed", "limited", "quiet"


@dataclass
class Source:
    name: str
    host: str                                # sources of one host are asked one after the other, and reported together
    ask: Callable[[], bool]                  # True: has recent data; False: answers, but has nothing recent; or raises
    quiet_days: int = QUIET_DAYS


@dataclass
class Result:
    kind: str
    text: str = ""


# ---- what is checked -----------------------------------------------------------------------------------------
def news_sources(cfg: dict, client: httpx.Client) -> list[Source]:
    def recent(articles) -> bool:
        limit = datetime.now(timezone.utc) - timedelta(days=RECENT)
        return any(a.published is None or a.published >= limit for a in articles)

    out = []
    for src in cfg["sources"]:
        if not src.get("enabled", True):
            continue
        read = fetch_feed
        if src.get("type") == "tase_offerings":
            if not os.environ.get("TASE_API_KEY"):
                continue                     # not set up here, so not broken
            read, host = tase.read, httpx.URL(tase.BASE).host
        else:
            host = httpx.URL(src["url"]).host
        out.append(Source(src["name"], host, lambda s=src, r=read: recent(r(s, client)), src.get("quiet_days", QUIET_DAYS)))
    return out


def price_sources(cfg: dict, client: httpx.Client) -> list[Source]:
    yahoo, funder, themarker = Yahoo(client), Funder(client), TheMarker(client)
    benchmarks = (cfg.get("portfolio") or {}).get("benchmarks") or BENCHMARKS

    def priced(quote: Quote | None, currency: str | None = None) -> bool:
        if quote is None:
            raise SourceError("no price for a well-known security")
        if currency and quote.currency != currency:
            raise SourceError(f"the currency is {quote.currency} instead of {currency}")
        if (age := (date.today() - date.fromisoformat(quote.price_date)).days) > OLD_PRICE:
            raise SourceError(f"the last price is {age} days old")
        return True

    def some(found) -> bool:
        if not found:
            raise SourceError("an empty answer for a well-known security")
        return True

    y, f = "query1.finance.yahoo.com", "www.funder.co.il"
    return [
        Source("Yahoo: US prices", y, lambda: priced(yahoo.quote("AAPL", full=False), "USD")),
        Source("Yahoo: Tel Aviv prices", y, lambda: priced(yahoo.quote("LUMI.TA", full=False), "ILS")),
        Source("Yahoo: dollar rate", y, lambda: priced(yahoo.quote("ILS=X", full=False))),
        *[Source(f"Yahoo: {b['name']}", y, lambda s=b["symbol"]: priced(yahoo.quote(s, full=False, adjusted=True))) for b in benchmarks],
        Source("Yahoo: search", y, lambda: some(yahoo.search("AAPL"))),
        Source("Yahoo: company data", y, lambda: some(yahoo.info("AAPL").get("sector"))),
        Source("Yahoo: Tel Aviv list", y, lambda: some(yahoo.screener("EQUITY", "exchange", "TLV")[1])),
        Source("Funder: fund prices", f, lambda: priced(funder.quote("5122510"), "ILS")),
        Source("Funder: fund list", f, lambda: some(funder.all_funds())),
        Source("Funder: share list", f, lambda: some(funder.all_shares())),
        Source("Funder: ETF list", f, lambda: some(funder.all_etfs())),
        Source("TheMarker: fund prices", "finance.themarker.com", lambda: priced(themarker.quote("5122510"), "ILS")),
        Source("Nasdaq: US list", "www.nasdaqtrader.com", lambda: some(Catalog(None, yahoo, funder, ROOT, client)._us())),
    ]


# ---- asking --------------------------------------------------------------------------------------------------
def online(client: httpx.Client) -> bool:
    try:
        return "Microsoft" in client.get(ONLINE, timeout=10).text
    except httpx.HTTPError:
        return False


def ask(source: Source) -> Result:
    """The text goes into a public issue, so it is made here: an error's own message can hold an address with a key."""
    try:
        return Result(OK) if source.ask() else Result(QUIET, "answers, but has no recent story")
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        return Result(LIMITED if code == 429 else FAILED, f"answers with error {code}")
    except SourceError as e:                 # our own words, see newsroom/portfolio/prices.py
        return Result(LIMITED if "429" in str(e) else FAILED, str(e))
    except httpx.HTTPError as e:
        return Result(FAILED, f"does not answer ({type(e).__name__})")
    except Exception as e:  # noqa: BLE001 - whatever a changed answer causes is what we are looking for
        return Result(FAILED, f"sends something unreadable ({type(e).__name__})")


def ask_all(sources: list[Source], sleep=time.sleep) -> dict[str, Result]:
    """Every source, and again for those that failed. Different hosts side by side, one host never twice at once."""
    results: dict[str, Result] = {}
    for attempt in range(TRIES):
        hosts: dict[str, list[Source]] = {}
        for s in sources:
            if attempt == 0 or results[s.name].kind in (FAILED, LIMITED):
                hosts.setdefault(s.host, []).append(s)
        if not hosts:
            break
        if attempt:
            sleep(PAUSE)
        with ThreadPoolExecutor(6) as pool:
            for part in pool.map(lambda group: {s.name: ask(s) for s in group}, hosts.values()):
                results |= part
    return results


# ---- deciding ------------------------------------------------------------------------------------------------
def remember(days: dict, sources: list[Source], results: dict[str, Result], today: str) -> dict:
    """{source: {kind: [days it was seen on since the source last worked]}}. Days without a check do not count."""
    new = {}
    for s in sources:
        kind = results[s.name].kind
        if kind != OK:
            new[s.name] = {**days.get(s.name, {})}
            new[s.name][kind] = sorted({*new[s.name].get(kind, []), today})
    return new


def due(days: dict, sources: list[Source], results: dict[str, Result]) -> list[Source]:
    def limit(s: Source) -> int:
        return {FAILED: 1, LIMITED: LIMITED_DAYS, QUIET: s.quiet_days}[results[s.name].kind]
    return [s for s in sources if s.name in days and len(days[s.name][results[s.name].kind]) >= limit(s)]


def reports(broken: list[Source], results: dict[str, Result], days: dict) -> list[tuple[str, str]]:
    """(title, text) of each issue. One cause should give one issue: a host's sources go together, and so does everything
    when a lot is broken at once."""
    groups: dict[str, list[Source]] = {}
    for s in broken:
        groups.setdefault("all" if len(broken) > MANY else s.host, []).append(s)
    out = []
    for host, group in groups.items():
        what = group[0].name if len(group) == 1 else f"{len(group)} sources" + ("" if host == "all" else f" at {host}")
        lines = [f"- **{s.name}**: {results[s.name].text} (since {min(days[s.name][results[s.name].kind])})" for s in group]
        out.append((f"Source check: {what} stopped working", "\n".join([
            "The daily source check (`tools/check_sources.py`) found:", "", *lines, "",
            "To see it now: `python tools/check_sources.py --dry-run`. Not approved to start until the owner says so.", "",
            *[mark(s.name) for s in group]])))
    return out


def mark(name: str) -> str:
    return f"<!-- source-check: {name} -->"


# ---- GitHub --------------------------------------------------------------------------------------------------
def gh(*args: str, stdin: str | None = None) -> str:
    r = subprocess.run(["gh", *args], cwd=ROOT, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise OSError(f"gh {' '.join(args[:2])} failed: {r.stderr.strip()[:200]}")
    return r.stdout


def already_reported(now: datetime) -> set[str]:
    """Sources with an open issue, or one closed a moment ago. Only the owner's issues: anyone can write one here."""
    names = set()
    for i in json.loads(gh("issue", "list", "--author", "@me", "--state", "all", "--limit", "500", "--json", "body,closedAt")):
        if not i["closedAt"] or now - datetime.fromisoformat(i["closedAt"]) < timedelta(days=RECENTLY_CLOSED):
            names |= set(re.findall(r"<!-- source-check: (.+?) -->", i["body"] or ""))
    return names


# ---- the run ------------------------------------------------------------------------------------------------
def check(sources: list[Source], state_file: Path, client: httpx.Client, dry_run: bool = False, sleep=time.sleep) -> int:
    today = date.today().isoformat()
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if state.get("done") == today and not dry_run:
        return 0
    if not online(client):
        log.info("No internet; trying again later")
        return 3
    results = ask_all(sources, sleep)
    if any(r.kind == FAILED for r in results.values()) and not online(client):
        log.info("The internet went away during the check; trying again later")
        return 3
    days = remember(state.get("days", {}), sources, results, today)
    for s in sources:
        r = results[s.name]
        seen = f", day {len(days[s.name][r.kind])}" if r.kind != OK else ""
        log.log(logging.INFO if r.kind == OK else logging.WARNING, "%-26s %s%s", s.name, r.text or "works", seen)
    broken = due(days, sources, results)
    if dry_run:
        for title, text in reports(broken, results, days):
            log.info("Would report, unless an issue is open:\n%s\n%s", title, text)
        return 0

    # Remembered before GitHub is asked: a failure there must not lose the day. "done" comes last, so the next hour tries again.
    save = lambda **extra: state_file.write_text(json.dumps({"days": days, **extra}, ensure_ascii=False, indent=1), encoding="utf-8")
    save()
    if broken:
        try:
            known = already_reported(datetime.now(timezone.utc))
            for title, text in reports([s for s in broken if s.name not in known], results, days):
                log.info("Opened %s", gh("issue", "create", "--title", title, "--body-file", "-", stdin=text).strip())
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            log.error("Not reported, trying again later: %s", e)
            return 1
    save(done=today)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="check now and only print")
    args = ap.parse_args(argv)
    load_dotenv(ROOT / ".env")
    cfg = load_config()
    folder = data_path(cfg.get("db_path", "newsroom.db")).parent
    handlers: list[logging.Handler] = [] if args.dry_run else [logging.FileHandler(folder / "source-check.log", encoding="utf-8")]
    if sys.stdout:                           # the scheduled task has no console
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        client = make_client()
        with httpx.Client() as news:
            return check(news_sources(cfg, news) + price_sources(cfg, client), folder / "source-check.json", client, args.dry_run)
    except Exception:
        log.exception("The source check itself failed")
        raise


if __name__ == "__main__":
    sys.exit(main())
