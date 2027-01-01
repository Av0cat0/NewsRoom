"""The portfolio's JSON API and page. The local-only and JSON-only guard in web.py covers these routes too."""
from __future__ import annotations
import logging
import math
import re
import threading
from datetime import date
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

from .metrics import RANGES
from .prices import SourceError, quoted_in_agorot
from .service import InputError, PortfolioService

log = logging.getLogger("newsroom.portfolio.api")
STATIC = Path(__file__).resolve().parent.parent / "static"


def _number(v, label: str, positive: bool = True) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise InputError(f"{label} must be a number") from None
    if isinstance(v, bool) or not math.isfinite(n) or abs(n) > 1e15 or n < 0 or (positive and n == 0):
        raise InputError(f"{label} must be {'more than 0' if positive else '0 or more'}")
    return n


def _day(v, today: str) -> str:
    try:
        d = date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise InputError("Enter a valid date") from None
    if not "1970-01-01" <= d <= today:
        raise InputError("The date cannot be in the future" if d > today else "The date is too far back")
    return d


def _currency(v) -> str:
    if not isinstance(v, str) or not re.fullmatch(r"[A-Z]{3}", v):
        raise InputError("Enter a three-letter currency, such as ILS or USD")
    return v


def _id(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise InputError("Unknown instrument")
    return v


def _instrument(i: dict) -> dict:
    return {k: i[k] for k in ("id", "key", "symbol", "paper_no", "name", "type", "exchange", "currency", "price", "price_date")} | \
           {"manual": i["provider"] == "manual", "agorot": quoted_in_agorot(i["currency"], i["exchange"], i["type"])}


def _trade(b: dict, today: str) -> dict:
    kind = str(b.get("kind") or "").lower()
    if kind not in ("buy", "sell"):
        raise InputError("Choose buy or sell")
    return {"kind": kind, "date": _day(b.get("date"), today), "qty": _number(b.get("qty"), "Quantity"),
            "price": _number(b.get("price"), "Price"), "fee": _number(b.get("fee") or 0, "Fee", positive=False)}


def import_trades(svc: PortfolioService, source: str, rows: list[dict]) -> list[dict]:
    """Check each row, add the good ones, and answer for every row in the order given."""
    clean, refused = [], {}
    for i, r in enumerate(rows):
        try:
            if not r.get("external_id"):
                raise InputError("external_id is missing: without it the same trade could be added twice")
            # brokers report sales as negative quantities and commissions as negative amounts
            size = lambda k: abs(r[k]) if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool) else r.get(k)
            text = {k: str(r[k])[:40] for k in ("isin", "paper_no", "symbol", "exchange", "external_id") if r.get(k)}
            cur = r.get("currency")
            clean.append((i, {**text, **_trade({**r, "qty": size("qty"), "fee": size("fee")}, svc.today()),
                              "currency": _currency(cur) if cur else None}))
        except InputError as e:
            refused[i] = {"status": "refused", "error": str(e)}
    done = dict(zip([i for i, _ in clean], svc.import_rows(source, [r for _, r in clean])))
    if any(d["status"] == "added" for d in done.values()):
        svc.ensure_base()
        svc.kick()
    return [done.get(i) or refused[i] for i in range(len(rows))]


def create_blueprint(svc: PortfolioService) -> Blueprint:
    bp = Blueprint("portfolio", __name__)
    store = svc.store
    favourites_lock = threading.Lock()

    def body() -> dict:
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            raise InputError("Bad request")
        return b

    @bp.errorhandler(InputError)
    def bad_input(e):
        return jsonify(error=str(e)), 400

    @bp.errorhandler(SourceError)
    def no_source(e):
        log.warning("Price source failed: %s", e)
        return jsonify(error="The price sources did not answer. Try again in a moment."), 502

    @bp.get("/portfolio")
    def page():
        return send_file(STATIC / "portfolio.html", mimetype="text/html")

    @bp.get("/api/portfolio/summary")
    def summary():
        saved = store.setting("view", {})
        pick = lambda k, default: request.args.get(k) or saved.get(k) or default
        ccy, rng = pick("ccy", svc.cfg.get("currency", "ILS")), pick("range", "all")
        out = svc.summary(ccy if ccy in ("ILS", "USD") else "ILS", rng if rng in RANGES else "all", pick("bench", None))
        if out["empty"] and svc.catalog.stale() and not svc.refreshing:
            svc.kick()                              # first visit: fetch the instrument lists while the user looks around
        return jsonify(**out, layout=store.setting("layout"), columns=store.setting("columns"),
                       favourites=store.setting("favourites", []), catalog=svc.catalog.count())

    @bp.get("/api/portfolio/search")
    def search():
        held = frozenset(i["key"] for i in store.held())
        return jsonify(rows=svc.catalog.search(request.args.get("q", "")[:80], held))

    @bp.post("/api/portfolio/find")
    def find():
        text = body().get("q")
        if not isinstance(text, str) or not text.strip() or len(text) > 80:
            raise InputError("Type a ticker or a paper number")
        inst = svc.find(text.strip())
        return jsonify(instrument=_instrument(inst) if inst else None)

    @bp.post("/api/portfolio/manual")
    def manual():
        b = body()
        if b.get("id") is not None:
            svc.set_manual_price(_id(b["id"]), _number(b.get("price"), "Price"))
            return jsonify(instrument=_instrument(store.instrument(b["id"])))
        if b.get("type") not in ("stock", "fund", "bond"):
            raise InputError("Choose a type")
        return jsonify(instrument=_instrument(svc.add_manual(str(b.get("name") or "")[:120], _currency(b.get("currency")), b["type"],
                                                             _number(b.get("price"), "Price"))))

    @bp.get("/api/portfolio/price")
    def price():
        iid = request.args.get("id", type=int)
        return jsonify(price=svc.price_on(iid, _day(request.args.get("date"), svc.today())) if iid else None)

    @bp.get("/api/portfolio/transactions")
    def transactions():
        iid = request.args.get("id", type=int)
        inst = store.instrument(iid) if iid else None
        if not inst:
            raise InputError("Unknown instrument")
        return jsonify(instrument=_instrument(inst), rows=store.transactions(iid))

    @bp.post("/api/portfolio/transaction")
    def save_transaction():
        b = body()
        t = _trade(b, svc.today())
        tid = _id(b["id"]) if b.get("id") is not None else None
        saved = svc.save_transaction(_id(b.get("instrument_id")) if tid is None else 0, t["kind"], t["date"], t["qty"], t["price"], t["fee"], tid)
        svc.ensure_base()
        svc.kick()
        return jsonify(id=saved)

    @bp.post("/api/portfolio/transaction/delete")
    def delete_transaction():
        svc.delete_transaction(_id(body().get("id")))
        return jsonify(ok=True)

    @bp.post("/api/portfolio/import")
    def import_rows():
        """{source, rows: [{isin | paper_no | symbol + exchange, currency, kind, date, qty, price, fee, external_id}]}"""
        b = body()
        source, rows = b.get("source"), b.get("rows")
        if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9_-]{2,30}", source) or source == "manual":
            raise InputError("'source' must be a short lower-case name, such as ibkr")
        if not isinstance(rows, list) or not 0 < len(rows) <= 2000 or not all(isinstance(r, dict) for r in rows):
            raise InputError("'rows' must be a list of 1 to 2000 trades")
        return jsonify(rows=import_trades(svc, source, rows))

    @bp.post("/api/portfolio/cash")
    def cash():
        b = body()
        store.set_cash(_currency(b.get("currency")), _number(b.get("amount") or 0, "Amount", positive=False))
        svc.ensure_base()
        return jsonify(ok=True)

    @bp.post("/api/portfolio/targets")
    def targets():
        t = body().get("targets")
        if not isinstance(t, dict) or not all(str(k).isdigit() for k in t):
            raise InputError("Bad request")
        parsed = {int(k): _number(v or 0, "Target", positive=False) for k, v in t.items()}
        if sum(parsed.values()) > 1.0001:
            raise InputError("Targets add up to more than 100%")
        store.set_targets(parsed)
        return jsonify(ok=True)

    @bp.post("/api/portfolio/view")
    def view():
        b, saved = body(), store.setting("view", {})
        store.set_setting("view", {**saved, **{k: b[k] for k in ("ccy", "range", "bench") if isinstance(b.get(k), str) and len(b[k]) < 20}})
        return jsonify(ok=True)

    @bp.post("/api/portfolio/layout")
    def layout():
        """The widgets on the board, or null to go back to the default."""
        items = body().get("layout")
        if items is not None:
            keys = ("x", "y", "w", "h")
            if not isinstance(items, list) or len(items) > 100 or not all(
                    isinstance(i, dict) and isinstance(i.get("id"), str) and re.fullmatch(r"[a-z0-9_]{1,30}", i["id"])
                    and all(type(i.get(k)) is int and 0 <= i[k] < 10000 for k in keys) for i in items):
                raise InputError("Bad layout")
            items = [{k: i[k] for k in ("id", *keys)} for i in items]
        store.set_setting("layout", items)
        return jsonify(ok=True)

    @bp.post("/api/portfolio/columns")
    def columns():
        cols = body().get("columns")
        if cols is not None and (not isinstance(cols, list) or len(cols) > 50 or not all(isinstance(c, str) and len(c) < 30 for c in cols)):
            raise InputError("Bad request")
        store.set_setting("columns", cols)
        return jsonify(ok=True)

    @bp.post("/api/portfolio/favourite")
    def favourite():
        """Mark or unmark one widget. Kept apart from the layout, so resetting the board does not forget it."""
        b = body()
        wid, on = b.get("id"), b.get("on")
        if not isinstance(wid, str) or not re.fullmatch(r"[a-z0-9_]{1,30}", wid) or not isinstance(on, bool):
            raise InputError("Bad request")
        with favourites_lock:                       # hearts pressed quickly one after the other arrive on different threads
            ids = [i for i in store.setting("favourites", []) if i != wid] + [wid] * on
            store.set_setting("favourites", ids[-100:])
        return jsonify(ok=True)

    @bp.post("/api/portfolio/refresh")
    def refresh():
        svc.kick()
        return jsonify(ok=True)

    return bp
