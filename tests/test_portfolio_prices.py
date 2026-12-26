import pytest
from portfolio_fakes import (ETF_HISTORY, ETF_PAGE, FUND_HISTORY, FUND_PAGE, MARKER_PAGE, FakeFunder, FakeTheMarker, FakeYahoo, chart, quote)

from newsroom.portfolio.identify import Identifier, isin_for_paper, paper_number
from newsroom.portfolio.prices import Funder, SourceError, TheMarker, Yahoo, fund_currency

LUMI = chart("LUMI.TA", "ILA", {"2026-12-24": 7567.0, "2026-12-25": 7600.0}, "Bank Leumi le-Israel B.M.", dividends={"2026-12-24": 81.4233})
TEVA_NY = chart("TEVA", "USD", {"2026-12-23": 40.55, "2026-12-24": 40.83}, "Teva Pharmaceutical Industries Limited", exchange="NYSE")
TEVA_TA = chart("TEVA.TA", "ILA", {"2026-12-25": 13300.0}, "Teva Pharmaceutical Industries Limited")
ETF_TA = chart("MTF-F52.TA", "ILA", {"2026-12-25": 9271.0}, "MTF SAL S&P 500", kind="ETF")


def identifier(**kw):
    yahoo = kw.get("yahoo") or FakeYahoo({"LUMI.TA": LUMI, "TEVA": TEVA_NY, "TEVA.TA": TEVA_TA, "MTF-F52.TA": ETF_TA},
                                         {"IL0006046119": ["LUMI.TA"], "IL0006290147": ["TEVA"], "IL0011505729": ["MTF-F52.TA"]})
    funder = kw.get("funder") or FakeFunder({"fund/5122510": FUND_PAGE, "fundo/5122510": FUND_HISTORY, "etf/1159250": ETF_PAGE,
                                             "seco/1159250/s": ETF_HISTORY})
    return Identifier(yahoo, funder, kw.get("themarker") or FakeTheMarker())


# ---- currencies and units ----------------------------------------------------------------------------
def test_tel_aviv_prices_and_dividends_are_converted_from_agorot():
    q = Yahoo.parse_chart(LUMI, True)
    assert (q.currency, q.price, q.prev_close) == ("ILS", 76.0, 75.67)
    assert q.dividends == {"2026-12-24": 0.814233}


def test_index_levels_are_not_divided():
    q = Yahoo.parse_chart(chart("TA35.TA", "ILS", {"2026-12-25": 4232.84}, "TA-35", kind="INDEX"), True)
    assert (q.currency, q.price, q.type) == ("ILS", 4232.84, "index")


def test_a_code_without_a_price_counts_as_unknown():
    data = chart("5113022.TA", "ILS", {"2026-12-25": 1.0}, None, kind="MUTUALFUND")
    data["chart"]["result"][0]["meta"]["regularMarketPrice"] = 0.0
    assert Yahoo.parse_chart(data, True) is None


def test_benchmarks_can_use_prices_with_dividends_reinvested():
    data = chart("ACWI", "USD", {"2026-12-23": 100, "2026-12-24": 101}, "ACWI", adj={"2026-12-23": 98.0, "2026-12-24": 101})
    assert Yahoo.parse_chart(data, True, adjusted=True).history["2026-12-23"] == 98.0
    assert Yahoo.parse_chart(data, True).history["2026-12-23"] == 100


def test_company_data_is_read_with_the_target_in_shekels():
    info = Yahoo.parse_info({"quoteSummary": {"result": [{
        "price": {"currency": "ILA", "marketCap": {"raw": 111567667200}}, "summaryDetail": {"trailingPE": {"raw": 10.5}, "dividendYield": {"raw": 0.0429}},
        "assetProfile": {"sector": "Financial Services", "country": "Israel"}, "financialData": {"targetMeanPrice": {"raw": 9240.0}},
        "calendarEvents": {"earnings": {"earningsDate": [{"raw": 1804068000}], "isEarningsDateEstimate": True}, "dividendDate": {}}}]}})
    assert info["target"] == 92.4 and info["market_cap"] == 111567667200 and info["earnings_date"] == "2027-03-03"
    assert "pay_date" not in info


@pytest.mark.parametrize("name,expected", [("הראל מחקה S&P 500", "ILS"), ("אי.בי.אי. מחקה A-AA שקלי 0-2-נקובה $", "USD"),
                                           ("קרן נקובה באירו", "EUR"), ('מחקה דולר/שקל', "ILS")])
def test_a_fund_is_priced_in_shekels_unless_its_name_says_otherwise(name, expected):
    assert fund_currency(name) == expected


def test_funder_fund_page():
    q = FakeFunder({"fund/5122510": FUND_PAGE, "fundo/5122510": FUND_HISTORY}).quote("5122510")
    assert (q.name, q.currency, q.price, q.price_date, q.type) == ('הראל מחקה (4A) ת"א 125', "ILS", 3.1946, "2026-12-24", "fund")
    assert q.history["2016-12-26"] == 0.9814 and q.prev_close == 3.1676 and q.full_history
    assert q.info["expense_ratio"] == 0.00218


def test_funder_etf_page_has_its_long_history():
    q = FakeFunder({"etf/1159250": ETF_PAGE, "seco/1159250/s": ETF_HISTORY}).quote("1159250")
    assert q.price == 2648.0 and q.history["2019-08-05"] == 996.2 and q.name == "ISHARES CORE S&P 500 UCITS ETF"


def test_a_changed_page_is_an_error_not_a_wrong_price():
    with pytest.raises(SourceError):
        Funder.parse_fund("<html>new design</html>", "", True)
    assert TheMarker.parse("<html>new design</html>", "fund") is None


def test_themarker_page_gives_price_and_the_day_before():
    q = TheMarker.parse(MARKER_PAGE, "fund")
    assert (q.name, q.price, q.price_date) == ("מור מחקה (00) תל גוב- שקלי 2-5", 1.4743, "2026-12-24")
    assert q.prev_close == pytest.approx(1.4743 / 0.9993, abs=1e-5)
    assert q.currency == "ILS"          # "main currency: dollar" describes its investments, not its price


# ---- identification ------------------------------------------------------------------------------------
@pytest.mark.parametrize("number,isin", [(604611, "IL0006046119"), (629014, "IL0006290147"), ("1081124", "IL0010811243"), (1150572, "IL0011505729")])
def test_isin_from_paper_number(number, isin):
    assert isin_for_paper(number) == isin and paper_number(isin) == str(number)


def test_paper_number_recognition():
    assert paper_number(" 0604611 ") == "604611"
    assert paper_number("AAPL") is None and paper_number("US0378331005") is None and paper_number("0000") is None


def test_share_by_paper_number():
    m = identifier().find("604611")
    assert (m.key, m.quote.currency, m.paper_no, m.isin) == ("y:LUMI.TA", "ILS", "604611", "IL0006046119")


def test_dual_listed_share_by_paper_number_is_the_tel_aviv_line():
    m = identifier().find("629014")
    assert (m.key, m.quote.currency, m.quote.price) == ("y:TEVA.TA", "ILS", 133.0)


def test_the_same_share_by_ticker_is_the_dollar_line():
    m = identifier().find("teva")
    assert (m.key, m.quote.currency, m.quote.price) == ("y:TEVA", "USD", 40.83)


def test_a_different_company_with_the_same_tel_aviv_ticker_is_not_used():
    y = FakeYahoo({"NYAX": chart("NYAX", "USD", {"2026-12-24": 50}, "Nayax Ltd."), "NYAX.TA": chart("NYAX.TA", "ILA", {"2026-12-24": 1}, "Other Co")},
                  {isin_for_paper(1175116): ["NYAX"]})
    assert identifier(yahoo=y).find("1175116").key == "y:NYAX"


def test_tel_aviv_etf_and_ticker_without_suffix():
    assert identifier().find("1150572").quote.type == "fund"
    assert identifier().find("LUMI").key == "y:LUMI.TA"


def test_fund_only_funder_knows():
    m = identifier().find("5122510")
    assert (m.key, m.provider, m.quote.currency) == ("f:5122510", "funder", "ILS")


def test_fallback_when_yahoo_or_funder_is_down():
    assert identifier(yahoo=FakeYahoo(down=True)).find("5122510").key == "f:5122510"
    m = identifier(funder=FakeFunder(down=True), themarker=FakeTheMarker({"5113022": quote()})).find("5113022")
    assert m.key == "m:5113022"


def test_unknown_is_none_but_an_outage_is_an_error():
    assert identifier().find("99999999") is None and identifier().find("no such!") is None
    with pytest.raises(SourceError):
        identifier(funder=FakeFunder(down=True)).find("99999999")
