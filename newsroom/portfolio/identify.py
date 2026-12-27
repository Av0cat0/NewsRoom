"""From what the user typed (paper number, ISIN or ticker) to one security, its currency and its prices."""
from __future__ import annotations
import logging
import re
from dataclasses import dataclass

from .prices import Funder, Quote, SourceError, TheMarker, Yahoo

log = logging.getLogger("newsroom.portfolio.identify")


def isin_for_paper(number: str) -> str:
    """604611 -> IL0006046119: country, the number padded to nine digits, and the ISIN (Luhn) check digit."""
    body = "IL" + str(int(number)).zfill(9)
    digits = "".join(str(int(ch, 36)) for ch in body)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 == 0 else 1)
        total += n // 10 + n % 10
    return body + str(-total % 10)


def paper_number(text: str) -> str | None:
    """The paper number in '604611', '0604611' or 'IL0006046119'; None if the text is something else."""
    t = text.strip().upper()
    if re.fullmatch(r"\d{4,9}", t):
        return str(int(t)) if int(t) else None
    m = re.fullmatch(r"IL(\d{9})\d", t)
    return str(int(m.group(1))) if m and int(m.group(1)) else None


@dataclass
class Match:
    key: str
    provider: str
    ref: str
    quote: Quote
    paper_no: str | None = None
    isin: str | None = None


def _same_company(a: str, b: str) -> bool:
    word = lambda s: (re.findall(r"[a-z0-9]+", s.lower()) or [""])[0]
    return word(a) == word(b) != ""


class Identifier:
    def __init__(self, yahoo: Yahoo, funder: Funder, themarker: TheMarker):
        self.yahoo, self.funder, self.themarker = yahoo, funder, themarker

    def find(self, text: str) -> Match | None:
        """None = no source knows it. SourceError = it was not found, but a source was also unreachable."""
        text = text.strip()
        number = paper_number(text)
        if number:
            return self._by_paper(number)
        if re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]{9}\d", text):
            return self._by_isin(text.upper())
        return self._by_symbol(text.upper())

    def _yahoo(self, symbol: str, **extra) -> Match | None:
        q = self.yahoo.quote(symbol)
        return Match("y:" + (q.symbol or symbol), "yahoo", q.symbol or symbol, q, **extra) if q else None

    def _by_paper(self, number: str) -> Match | None:
        """A paper number means the Tel Aviv listing. Yahoo answers a dual-listed share (Teva, ICL) with the New York
        line, which would give dollars, so its Tel Aviv line is looked up first."""
        isin = isin_for_paper(number)
        ids = {"paper_no": number, "isin": isin}
        failed: SourceError | None = None
        foreign: Match | None = None
        try:
            found = self.yahoo.search(isin)
            symbols = [q["symbol"] for q in found]
            for s in [s for s in symbols if s.endswith(".TA")]:
                if m := self._yahoo(s, **ids):
                    return m
            for q in found:
                abroad = self._yahoo(q["symbol"], **ids)
                if abroad and "." not in q["symbol"]:
                    local = self._yahoo(q["symbol"] + ".TA", **ids)
                    if local and local.quote.currency == "ILS" and _same_company(local.quote.name, abroad.quote.name):
                        return local
                foreign = foreign or abroad
        except SourceError as e:
            log.warning("Yahoo lookup of paper %s failed: %s", number, e)
            failed = e
        for key, provider, source in (("f:", "funder", self.funder), ("m:", "themarker", self.themarker)):
            try:
                if q := source.quote(number):
                    return Match(key + number, provider, number, q, **ids)
            except SourceError as e:
                log.warning("%s lookup of paper %s failed: %s", provider, number, e)
                failed = e
        if foreign is None and failed:
            raise failed
        return foreign

    def _by_isin(self, isin: str) -> Match | None:
        for q in self.yahoo.search(isin):
            if m := self._yahoo(q["symbol"], isin=isin):
                return m
        return None

    def _by_symbol(self, symbol: str) -> Match | None:
        if not re.fullmatch(r"[A-Z0-9.^=\-]{1,20}", symbol):
            return None
        for s in [symbol] + ([] if "." in symbol else [symbol + ".TA"]):
            if m := self._yahoo(s):
                return m
        return None
