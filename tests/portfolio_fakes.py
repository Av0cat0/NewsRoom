"""Stand-ins for the price sites. Payloads are trimmed copies of real answers (December 2026)."""
from datetime import datetime, timezone

from newsroom.portfolio.prices import Funder, Quote, SourceError, TheMarker, Yahoo


def ts(day, hour=8):
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").astimezone(timezone.utc).timestamp())


def chart(symbol, currency, closes, name, kind="EQUITY", price=None, exchange="Tel Aviv", dividends=None, splits=None, adj=None):
    days = sorted(closes)
    ev = {}
    if dividends:
        ev["dividends"] = {str(ts(d)): {"amount": a, "date": ts(d)} for d, a in dividends.items()}
    if splits:
        ev["splits"] = {str(ts(d)): {"date": ts(d), "numerator": n, "denominator": m} for d, (n, m) in splits.items()}
    return {"chart": {"result": [{
        "meta": {"currency": currency, "symbol": symbol, "regularMarketPrice": price or closes[days[-1]], "instrumentType": kind,
                 "regularMarketTime": ts(days[-1], 14), "gmtoffset": 7200, "longName": name, "fullExchangeName": exchange},
        "timestamp": [ts(d) for d in days], "events": ev,
        "indicators": {"quote": [{"close": [closes[d] for d in days]}], "adjclose": [{"adjclose": [(adj or closes)[d] for d in days]}]}}]}}


class FakeYahoo(Yahoo):
    def __init__(self, charts=None, searches=None, infos=None, down=False):
        self.charts, self.searches, self.infos, self.down, self.calls = charts or {}, searches or {}, infos or {}, down, []

    def _up(self, *call):
        self.calls.append(call)
        if self.down:
            raise SourceError("Yahoo answered 500")

    def quote(self, ref, full=True, adjusted=False):
        self._up("quote", ref, full)
        data = self.charts.get(ref)
        return self.parse_chart(data, full, adjusted) if data else None

    def search(self, text):
        self._up("search", text)
        return [{"symbol": s} for s in self.searches.get(text, [])]

    def info(self, symbol):
        self._up("info", symbol)
        return self.infos.get(symbol, {})

    def screener(self, *a, **k):
        self._up("screener", *a)
        return 0, []


class FakeFunder(Funder):
    def __init__(self, pages=None, down=False, funds=None, shares=None):
        self.pages, self.down, self.funds, self.shares = pages or {}, down, funds or [], shares or []

    def _page(self, path):
        if self.down:
            raise SourceError("Funder answered 500")
        return self.pages.get(path)

    def all_funds(self):
        if self.down:
            raise SourceError("Funder answered 500")
        return self.funds

    def all_etfs(self):
        return []

    def all_shares(self):
        if self.down:
            raise SourceError("Funder answered 500")
        return self.shares


class FakeTheMarker(TheMarker):
    def __init__(self, quotes=None, down=False):
        self.quotes, self.down = quotes or {}, down

    def quote(self, ref, full=True):
        if self.down:
            raise SourceError("TheMarker answered 500")
        return self.quotes.get(ref)


FUND_PAGE = '''<script>
var fundData = {"x":[{"1day":0.85,"lastUpdate":"2026-12-24T12:00:00","fundNum":5122510,"fundName":"הראל מחקה ת\\"א 125","buyPrice":319.46,
"sellPrice":319.46,"nihol":0.2,"nemanut":0.018,"kotertAlStr":"מניות בארץ","about":"קו\nשני","fundLongName":"הראל מחקה (4A) ת\\"א 125"}]};
var fundGraphData = {"x":[{"c":"2026-12-23","p":316.76},{"c":"2026-12-24","p":319.46}]};</script>'''
FUND_HISTORY = 'var tStockData2 = {"x":[{"c":"2016-12-26","p":98.14},{"c":"2016-12-27","p":99.21}]};'
ETF_PAGE = '<title>ISHARES CORE S&amp;P 500 UCITS ETF</title> var fundGraphData = {"x":[{"c":"2026-12-24","p":264800.0}]};'
ETF_HISTORY = '<textarea id="tStockDataRaw" style="display:none">[["05/08/2019","-1.56","99620","279920"],["06/08/2019","-0.97","98650","1"]]</textarea>'
MARKER_PAGE = '''<title>מור מחקה (00) תל גוב- שקלי 2-5 - קרנות נאמנות - TheMarker Finance</title><h1>מור מחקה</h1> שער <b>147.43</b> <i>% שינוי</i>
<b>\u200e-0.07</b> נכון ל: 24.12.2026, 02:00 סוג נייר: קרן נאמנות <td>מטבע עיקרי</td><td>דולר</td>'''


def quote(name="Thing", currency="ILS", price=1.0, day="2026-12-24", **kw):
    return Quote(name=name, currency=currency, price=price, price_date=day, history={day: price}, **kw)
