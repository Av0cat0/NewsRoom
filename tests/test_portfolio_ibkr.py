import xml.etree.ElementTree as ET

import httpx

from newsroom.portfolio import ibkr

TRADE = ('<Trade levelOfDetail="{lod}" assetCategory="{cat}" symbol="AAPL" isin="" listingExchange="NASDAQ" currency="USD" buySell="{side}"'
         ' tradeDate="20260115" quantity="{qty}" tradePrice="210.5" ibCommission="-1" ibCommissionCurrency="USD" transactionID="{tid}"/>')


def report(*trades):
    body = "".join(TRADE.format(**{"lod": "EXECUTION", "cat": "STK", "side": "BUY", "qty": 3, "tid": "1", **t}) for t in trades)
    return f"<FlexQueryResponse><FlexStatements><FlexStatement><Trades>{body}</Trades></FlexStatement></FlexStatements></FlexQueryResponse>"


def test_parse_keeps_share_executions_only():
    rows, skipped = ibkr.parse(ET.fromstring(report({}, {"lod": "ORDER", "tid": "9"}, {"side": "SELL", "qty": -2, "tid": "2"},
                                                    {"cat": "OPT", "tid": "3"}, {"side": "BUY (Ca.)", "tid": "4"})))
    assert [(r["external_id"], r["kind"], r["qty"], r["date"], r["fee"]) for r in rows] == \
        [("1", "buy", 3, "2026-01-15", -1), ("2", "sell", -2, "2026-01-15", -1)]
    assert len(skipped) == 2


def test_fetch_waits_until_the_report_is_ready():
    answers = ["<FlexStatementResponse><Status>Success</Status><ReferenceCode>77</ReferenceCode></FlexStatementResponse>",
               "<FlexStatementResponse><Status>Warn</Status><ErrorCode>1019</ErrorCode></FlexStatementResponse>", report({})]
    asked, waited = [], []

    def handler(request):
        asked.append(request.url.params["q"])
        return httpx.Response(200, text=answers.pop(0))
    doc = ibkr.fetch("tok", "55", httpx.Client(transport=httpx.MockTransport(handler)), sleep=waited.append)
    assert asked == ["55", "77", "77"] and waited == [5] and len(list(doc.iter("Trade"))) == 1


def test_errors_never_carry_the_token(monkeypatch, caplog):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "s3cret")
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "55")

    def handler(request):
        raise httpx.ConnectError(str(request.url), request=request)
    out = ibkr.sync(None, httpx.Client(transport=httpx.MockTransport(handler)))
    assert out == {"error": "IBKR: ConnectError"} and "s3cret" not in caplog.text


def test_not_set_up_does_nothing(monkeypatch):
    monkeypatch.delenv("IBKR_FLEX_TOKEN", raising=False)
    assert ibkr.sync(None) is None
