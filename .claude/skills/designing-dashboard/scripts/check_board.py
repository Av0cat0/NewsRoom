"""Look at the dashboard in a real browser: every widget, light, dark and phone, plus the news page.

    python .claude/skills/designing-dashboard/scripts/check_board.py [--widget ID ...] [--shots FOLDER]

Exit 0 = nothing failed. It starts its own server on a free port with a temporary database and invented prices, so it needs
no network and never touches the live service. The browser is refused every address except that server.
Needs Microsoft Edge and `python -m pip install playwright` (a tool for this check only, so it is not in requirements-dev.txt).
"""
import argparse
import logging
import os
import random
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.environ["ANTHROPIC_API_KEY"] = ""             # set before .env is read, so the check can never spend API credit

PHONE, DESK = {"width": 390, "height": 800}, {"width": 1440, "height": 950}
RULES = """() => {
  const out = [], ids = Object.keys(WIDGETS), cols = Object.keys(COLUMNS);
  for (const i of [...ids, ...cols]) if (!HELP[i] || !HELP[i].what) out.push(i + ": no explanation in metric-help.js");
  for (const i of ids) {
    const w = WIDGETS[i];
    if (!w.group || !w.title || !(w.at || w.size)) out.push(i + ": needs group, title and at or size");
    if (!w.draw && !(w.chart && w.table)) out.push(i + ": needs draw(), or chart() together with table()");
    if (w.at && w.at[0] + w.at[2] > 12) out.push(i + ": starter place is wider than the 12 columns");
  }
  const s = defaultLayout();
  s.forEach((a, k) => s.slice(k + 1).forEach((b) => { if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) out.push(`${a.id} and ${b.id} overlap on the starter board`); }));
  return out;
}"""
SHOW = """(only) => {                          // put widgets on the board at their own size, without saving the layout
  let x = 0, y = 0, row = 0;
  fillBoard(Object.entries(WIDGETS).filter(([id]) => !only.length || only.includes(id)).map(([id, w]) => {
    const [a, b] = w.at ? w.at.slice(2) : w.size;
    if (x + a > 12) { x = 0; y += row; row = 0; }
    const place = {id, x, y, w: a, h: b}; x += a; row = Math.max(row, b); return place;
  }));
}"""
DRAWN = """() => [...document.querySelectorAll('.grid-stack-item')].flatMap((n) => {
  const id = n.getAttribute('gs-id'), body = n.querySelector('.w-body'), out = [], text = body.innerText;
  if (!body.children.length) out.push(id + ': is empty');
  if (text.includes('could not be drawn')) out.push(id + ': could not be drawn');
  if (/\\b(NaN|undefined|null|Infinity)\\b/.test(text)) out.push(id + ': shows ' + text.match(/\\b(NaN|undefined|null|Infinity)\\b/)[0]);
  for (const b of body.querySelectorAll('.big')) if (b.scrollWidth > b.clientWidth + 1) out.push(id + ': the main number is cut off');
  const h = n.querySelector('h3'); if (h.scrollWidth > h.clientWidth + 1) out.push(id + ': the title is cut off');
  return out;
})"""
CONTROLS = """() => {                         // every control follows references/interactions.md
  const out = [], seen = (e) => e.offsetWidth > 0, name = (e) => (e.getAttribute('aria-label') || e.textContent || e.id || e.className).trim().slice(0, 40);
  for (const e of document.querySelectorAll('input[type=checkbox], [aria-pressed]')) if (seen(e) && !e.closest('.glide') && !e.classList.contains('squash')) out.push(`toggle without squash: ${name(e)}`);
  for (const e of document.querySelectorAll('[aria-pressed], [role=tab]')) { const p = e.parentElement; if (seen(e) && !p.classList.contains('glide') && [...p.children].filter((c) => c.matches('[role=tab]') || (c.matches('[aria-pressed]') && !c.classList.contains('squash'))).length > 1) out.push(`option list without a gliding pill: ${name(p)}`); }
  for (const e of document.querySelectorAll('.glide')) if (seen(e) && e.querySelectorAll('.pill').length !== 1) out.push(`option list shows no choice: ${name(e)}`);
  for (const e of document.querySelectorAll('button')) if (seen(e) && /\\bdelete\\b|reset layout/i.test(e.textContent) && !e.classList.contains('hold')) out.push(`confirm button without hold: ${name(e)}`);
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);      // amounts of money; typed boxes, buttons, tooltips and size classes are not
  while (texts.nextNode()) { const t = texts.currentNode, p = t.parentElement; if (/[₪$€£]\\s?\\d/.test(t.data) && seen(p) && !p.closest('.amount, button, option, script, .tip, .pop, .warnings, .bars .n, small.what, .news')) out.push(`amount without pop-in: ${t.data.trim().slice(0, 40)}`); }
  return [...new Set(out)];
}"""
DIALOGS = {"add widget": "widgetsDialog()", "buy or sell": "tradeDialog({id: 0, name: 'Test', currency: 'ILS', price: 1})", "price on its way": "tradeDialog({name: 'Test', currency: 'ILS', price: null}, {find: () => new Promise(() => {})})", "add it yourself": "manualDialog('Test')", "cash": "cashDialog()",
           "transactions": "transactionsDialog(D.holdings[0].id)", "columns": "columnsMenu(document.getElementById('customize'))"}
CONTRAST = """() => {
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const lum = (h) => { const c = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((v) => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]; };
  const out = [];
  for (const [a, b] of [['--ink', '--panel'], ['--muted', '--panel'], ['--good', '--panel'], ['--bad', '--panel'], ['--accent', '--panel'], ['--ink', '--bg'], ['--muted', '--bg'], ['--on-accent', '--accent']]) {
    const x = lum(css(a)), y = lum(css(b)), r = (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
    if (!(r >= 4.5)) out.push(`${a} on ${b} has contrast ${r.toFixed(2)}, needs 4.5`);
  }
  return out;
}"""


def walk(days, start, drift, swing, seed):
    """Invented prices that move like real ones."""
    rnd, p, out = random.Random(seed), start, {}
    for d in days:
        p *= 1 + drift + rnd.gauss(0, swing)
        out[d] = round(p, 4)
    return out


def start_server(folder):
    import newsroom.main as main
    from conftest import FakeNotifier, make_article
    from portfolio_fakes import FUND_PAGE, FakeFunder, FakeTheMarker, FakeYahoo, chart
    from werkzeug.serving import make_server

    from newsroom.portfolio.metrics import weekdays
    from newsroom.portfolio.service import PortfolioService
    from newsroom.storage import Store
    from newsroom.web import create_app

    today = date.today().isoformat()
    ago = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
    days = weekdays(ago(1100), today)
    paid = {next(d for d in days if d >= ago(n)): 45.0 + 5 * i for i, n in enumerate((1000, 820, 640, 460, 280, 100))}
    yahoo = FakeYahoo({
        "LUMI.TA": chart("LUMI.TA", "ILA", walk(days, 3500, .0007, .013, 1), "Bank Leumi le-Israel B.M.", dividends=paid),
        "AAPL": chart("AAPL", "USD", walk(days, 170, .0005, .016, 2), "Apple Inc.", exchange="NasdaqGS"),
        "INTC": chart("INTC", "USD", walk(days, 45, -.0009, .02, 3), "Intel Corporation", exchange="NasdaqGS"),
        "VOO": chart("VOO", "USD", walk(days, 430, .0005, .009, 4), "Vanguard S&P 500 ETF", kind="ETF", exchange="NYSEArca"),
        "ILS=X": chart("ILS=X", "ILS", walk(days, 3.6, 0, .003, 5), "USD/ILS", kind="CURRENCY"),
        "^SP500TR": chart("^SP500TR", "USD", walk(days, 10000, .0005, .009, 6), "S&P 500 (TR)", kind="INDEX"),
        "^TA125.TA": chart("^TA125.TA", "ILS", walk(days, 2000, .0006, .01, 7), "TA-125", kind="INDEX"),
        "ACWI": chart("ACWI", "USD", walk(days, 95, .0004, .009, 8), "ACWI", kind="ETF")},
        {"IL0006046119": ["LUMI.TA"], "US0378331005": ["AAPL"]},
        {"AAPL": {"sector": "Technology", "country": "United States", "market_cap": 4e12, "pe": 31.2, "target": 330.0, "dividend_yield": .004},
         "INTC": {"sector": "Technology", "country": "United States", "market_cap": 9e10},
         "LUMI.TA": {"sector": "Financial Services", "country": "Israel", "market_cap": 1.1e11, "pe": 9.1},
         "VOO": {"category": "Large Blend", "sectors": {"Technology": .4, "Healthcare": .3, "Energy": .3},
                 "top": [{"symbol": "AAPL", "name": "Apple Inc", "pct": .08}, {"symbol": "INTC", "name": "Intel Corp", "pct": .02}]}})
    history = "var tStockData2 = {\"x\":[%s]};" % ",".join(f'{{"c":"{d}","p":{p}}}' for d, p in walk(days, 230, .0004, .008, 9).items())

    cfg, path = main.load_config(), str(Path(folder) / "check.db")
    app = main.App(cfg, Store(path), FakeNotifier())
    main.fetch_all = lambda cfg: [make_article("seed", minutes_ago=500)]
    app.run_cycle()                              # the first poll is silent
    main.fetch_all = lambda cfg: [
        make_article("בנק לאומי מדווח על זינוק של 30% ברווח הנקי ברבעון", "הדוחות הכספיים של הבנק", source="globes"),
        make_article("Bank Leumi raises its dividend after record quarterly profit", "Board approves payout", source="reuters", minutes_ago=9)]
    app.run_cycle()
    svc = PortfolioService(path, cfg, yahoo, FakeFunder({"fund/5122510": FUND_PAGE, "fundo/5122510": history}), FakeTheMarker(), background=False)
    web = create_app(app.store, cfg, portfolio=svc)
    api = web.test_client()

    def post(what, **body):
        r = api.post("/api/portfolio/" + what, json=body)
        assert r.status_code == 200, f"preparing the board failed at {what}: {r.get_data(as_text=True)[:300]}"
        return r.get_json()

    ids = {}
    for q, kind, n, qty in (("604611", "buy", 900, 100), ("AAPL", "buy", 800, 10), ("AAPL", "sell", 200, 3), ("INTC", "buy", 600, 40), ("VOO", "buy", 850, 5), ("5122510", "buy", 500, 2000)):
        ids[q] = i = post("find", q=q)["instrument"]["id"]
        post("transaction", instrument_id=i, kind=kind, date=ago(n), qty=qty, price=svc.price_on(i, ago(n)))
    post("cash", currency="ILS", amount=1000)
    post("targets", targets={str(ids["VOO"]): .5, str(ids["AAPL"]): .2})
    svc.refresh()                                # sectors, sizes and other company details
    server = make_server("127.0.0.1", 0, web, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, app, svc


def check(url, shots, only, playwright):
    problems, stage = [], ["start"]
    browser = playwright.chromium.launch(channel="msedge")

    def note(found):
        problems.extend(f"[{stage[0]}] {f}" for f in found)

    def page_for(size, scheme):
        ctx = browser.new_context(viewport=size, color_scheme=scheme, reduced_motion="reduce")
        ctx.set_default_timeout(10000)

        def gate(route):
            if route.request.url.startswith((url, "data:", "blob:")):
                return route.continue_()
            note([f"asks another site for {route.request.url[:100]}"])
            return route.abort()
        ctx.route("**/*", gate)
        page = ctx.new_page()
        page.on("pageerror", lambda e: note([f"script error: {e}"]))
        page.on("console", lambda m: note([f"console: {m.text[:200]}"]) if m.type == "error" else None)
        return page

    def sideways(page):
        return ["the page scrolls sideways"] if page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth") else []

    def shoot(page, name):
        page.evaluate("scrollTo(0, 0)")
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / f"{name}.png"), full_page=True)

    for name, size, scheme in (("light", DESK, "light"), ("dark", DESK, "dark"), ("phone", PHONE, "light")):
        stage[0] = "board, " + name
        page = page_for(size, scheme)
        page.goto(url + "portfolio")
        page.wait_for_selector(".grid-stack-item canvas")
        if name == "light":
            unknown = [w for w in only if not page.evaluate("(w) => w in WIDGETS", w)]
            if unknown:
                sys.exit(f"No such widget: {', '.join(unknown)}. Known: {', '.join(page.evaluate('Object.keys(WIDGETS)'))}")
            note(page.evaluate(RULES))
        if name != "phone":
            note(page.evaluate(CONTRAST))
        shoot(page, f"board-{name}")
        note(sideways(page))
        page.evaluate(SHOW, only)
        page.wait_for_timeout(500)
        note(page.evaluate(DRAWN))
        note(sideways(page))
        shoot(page, f"{'chosen' if only else 'all'}-widgets-{name}")
        if name == "light":
            for button in page.locator(".tbl").all():
                button.click()
            page.wait_for_timeout(200)
            note(page.evaluate("[...document.querySelectorAll('.tbl')].map(t => t.closest('.grid-stack-item')).filter(n => !n.querySelector('table')).map(n => n.getAttribute('gs-id') + ': its numbers button shows no table')"))
            page.evaluate("setEditing(true)")
            note(page.evaluate(CONTROLS))
            for what, call in DIALOGS.items():
                stage[0] = "board, " + what
                page.evaluate(call)
                page.wait_for_timeout(350)
                note(page.evaluate(CONTROLS))
                page.evaluate("document.querySelectorAll('dialog[open]').forEach((d) => d.close())")
        stage[0] = "news page, " + name
        page.goto(url)
        page.wait_for_load_state("networkidle")
        note(page.evaluate(CONTROLS))
        note(sideways(page))
        shoot(page, f"news-{name}")
        page.context.close()
    browser.close()
    return problems


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--widget", action="append", default=[], metavar="ID", help="show only this widget in the widget pictures (repeatable)")
    ap.add_argument("--shots", help="folder for the pictures (default: a new temporary folder)")
    args = ap.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright is missing: python -m pip install playwright")
    shots = Path(args.shots or tempfile.mkdtemp(prefix="newsroom-shots-")).resolve()
    shots.mkdir(parents=True, exist_ok=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)         # no line per request
    began = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory(prefix="newsroom-check-", ignore_cleanup_errors=True) as folder:
        server, app, svc = start_server(folder)
        try:
            with sync_playwright() as p:
                problems = list(dict.fromkeys(check(f"http://127.0.0.1:{server.server_port}/", shots, args.widget, p)))
        finally:
            server.shutdown()
    print(*(f"FAIL {p}" for p in problems), sep="\n")
    print(f"{len(problems)} problem(s) in {(datetime.now(timezone.utc) - began).seconds} s. Pictures, to be looked at: {shots}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
