"""Trades from Interactive Brokers through the Flex Web Service: a read-only report of past trades, not a trading connection.

Set IBKR_FLEX_TOKEN and IBKR_FLEX_QUERY_ID in .env (see README). The token is sent only to IBKR and is never logged.
Run by hand:  python -m newsroom.portfolio.ibkr"""
from __future__ import annotations
import logging
import os
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from .api import import_trades
from .prices import SourceError
from .service import PortfolioService

log = logging.getLogger("newsroom.portfolio.ibkr")
URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/"
NOT_READY = {"1009": 5, "1019": 5, "1018": 10}       # error code -> seconds to wait before asking again
TEL_AVIV = {"TASE"}


def configured() -> tuple[str, str] | None:
    token, query = os.getenv("IBKR_FLEX_TOKEN", "").strip(), os.getenv("IBKR_FLEX_QUERY_ID", "").strip()
    return (token, query) if token and query else None


def _xml(text: str) -> ET.Element:
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text:
        raise SourceError("IBKR sent an unexpected document")
    try:
        return ET.fromstring(text)
    except ET.ParseError as e:
        raise SourceError("IBKR sent something that is not XML") from e


def fetch(token: str, query: str, client: httpx.Client, sleep=time.sleep, tries: int = 6) -> ET.Element:
    def ask(step: str, q: str) -> ET.Element:
        for attempt in range(tries):
            try:
                r = client.get(URL + step, params={"t": token, "q": q, "v": "3"}, headers={"User-Agent": "Java"}, timeout=30)
            except httpx.HTTPError as e:
                raise SourceError(f"IBKR: {type(e).__name__}") from None        # the message would contain the token
            if r.status_code != 200:
                raise SourceError(f"IBKR answered {r.status_code}")
            doc = _xml(r.text)
            if doc.tag == "FlexQueryResponse" or doc.findtext("Status") == "Success":
                return doc
            code = doc.findtext("ErrorCode") or "?"
            if code not in NOT_READY or attempt == tries - 1:
                raise SourceError(f"IBKR error {code}: {doc.findtext('ErrorMessage') or 'no message'}")
            sleep(NOT_READY[code])
        raise SourceError("IBKR: no answer")

    reference = ask("SendRequest", query).findtext("ReferenceCode")
    if not reference:
        raise SourceError("IBKR gave no reference code")
    doc = ask("GetStatement", reference)
    if doc.tag != "FlexQueryResponse":
        raise SourceError("IBKR did not return the report")
    return doc


def _number(v: str | None) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse(doc: ET.Element) -> tuple[list[dict], list[str]]:
    """The report's trades as import rows, plus a line for each trade left out."""
    trades = list(doc.iter("Trade"))
    if any(t.get("levelOfDetail") == "EXECUTION" for t in trades):     # otherwise each trade would be counted twice
        trades = [t for t in trades if t.get("levelOfDetail") == "EXECUTION"]
    rows, skipped = [], []
    for t in trades:
        symbol, side = t.get("symbol") or "?", (t.get("buySell") or "").upper()
        if t.get("assetCategory") not in ("STK", "FUND", None):
            skipped.append(f"{symbol}: {t.get('assetCategory')} is not a share or fund")
            continue
        if side not in ("BUY", "SELL"):                                  # cancellations read "BUY (Ca.)"
            skipped.append(f"{symbol}: '{side}' is not a plain buy or sell")
            continue
        day = (t.get("tradeDate") or "")[:10]
        if len(day) >= 8 and day[:8].isdigit():
            day = f"{day[:4]}-{day[4:6]}-{day[6:8]}"
        fee = _number(t.get("ibCommission")) or 0
        if t.get("ibCommissionCurrency") not in (None, "", t.get("currency")):
            skipped.append(f"{symbol} {day}: fee in {t.get('ibCommissionCurrency')} left out, the trade itself is added")
            fee = 0
        exchange = t.get("listingExchange") or ""
        rows.append({"external_id": t.get("transactionID") or t.get("tradeID"), "isin": t.get("isin"), "symbol": t.get("symbol"),
                     "exchange": "TASE" if exchange in TEL_AVIV else exchange, "currency": t.get("currency"),
                     "kind": side.lower(), "date": day, "qty": _number(t.get("quantity")),
                     "price": _number(t.get("tradePrice")), "fee": fee})
    return rows, skipped


def sync(svc: PortfolioService, client: httpx.Client | None = None, sleep=time.sleep) -> dict | None:
    """Fetch the report and add the trades not seen before. None = IBKR is not set up."""
    keys = configured()
    if not keys:
        return None
    try:
        with client or httpx.Client() as c:
            rows, skipped = parse(fetch(*keys, c, sleep=sleep))
    except SourceError as e:
        log.warning("IBKR trades not updated: %s", e)
        return {"error": str(e)}
    results = import_trades(svc, "ibkr", rows) if rows else []
    refused = [f"{row['symbol']} {row['date']}: {r['error']}" for row, r in zip(rows, results) if r["status"] == "refused"]
    added = sum(r["status"] == "added" for r in results)
    log.info("IBKR: %d trade(s) added, %d already there, %d refused, %d left out", added,
             len(results) - added - len(refused), len(refused), len(skipped))
    for line in refused + skipped:
        log.warning("IBKR: %s", line)
    return {"added": added, "already": len(results) - added - len(refused), "refused": refused, "skipped": skipped}


if __name__ == "__main__":
    from dotenv import load_dotenv
    from ..main import ROOT, data_path, load_config
    load_dotenv(Path(ROOT) / ".env")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not configured():
        sys.exit("Set IBKR_FLEX_TOKEN and IBKR_FLEX_QUERY_ID in .env first (see README).")
    cfg = load_config()
    service = PortfolioService(str(data_path(cfg.get("db_path", "newsroom.db"))), cfg)
    service.background = False
    outcome = sync(service)
    print(outcome)
    sys.exit(1 if "error" in outcome else 0)
