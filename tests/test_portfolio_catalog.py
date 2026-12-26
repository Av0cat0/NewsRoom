import pytest
from portfolio_fakes import FakeFunder, FakeYahoo

from newsroom.portfolio.catalog import Catalog, parse_symdir
from newsroom.portfolio.prices import Funder, SourceError
from newsroom.portfolio.service import ROOT
from newsroom.portfolio.store import PortfolioStore

NASDAQ = """Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares
AAPL|Apple Inc. - Common Stock|Q|N|N|100|N|N
APP|Applovin Corporation - Class A Common Stock|Q|N|N|100|N|N
ZAZZT|Tick Pilot Test Stock Class A Common Stock|G|Y|N|100|N|N
ACMEW|Acme Corp - Warrants|G|N|N|100|N|N
File Creation Time: 1224202618:01|||||||"""
OTHER = """ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol
APLE|Apple Hospitality REIT, Inc. Common Shares|N|APLE|N|100|N|APLE
BRK.B|Berkshire Hathaway Inc. Common Stock|N|BRK.B|N|100|N|BRK.B
VOO|Vanguard S&P 500 ETF|P|VOO|Y|100|N|VOO
ABR$D|Arbor Realty Trust Preferred|N|ABRpD|N|100|N|ABR-D"""
FUNDS = [("5122510", 'הראל מחקה ת"א 125'), ("5122627", "MTF מחקה S&P 500"), ("1146646", "קסם ETF תל גוב כללי")]


@pytest.fixture()
def cat(tmp_path):
    c = Catalog(PortfolioStore(str(tmp_path / "t.db")), FakeYahoo(), FakeFunder(funds=FUNDS, shares=[("604611", "לאומי", 5e9), ("629014", "טבע", 6e9)]), ROOT)
    c._us = lambda: parse_symdir(NASDAQ, "Nasdaq") + parse_symdir(OTHER)
    c._tel_aviv = lambda: [{"key": "y:LUMI.TA", "symbol": "LUMI.TA", "name": "Bank Leumi le-Israel B.M.", "type": "stock", "market": "Tel Aviv",
                            "currency": "ILS", "origin": "yahoo_tlv"}]
    c._us_sizes = lambda: {"AAPL": 5e12, "APP": 2e11, "APLE": 3e9}
    c.refresh()
    return c


def codes(cat, q, **kw):
    return [r["symbol"] or r["paper_no"] for r in cat.search(q, **kw)]


def test_symbol_files_skip_tests_warrants_and_preferred_shares():
    rows = {r["symbol"]: r for r in parse_symdir(NASDAQ, "Nasdaq") + parse_symdir(OTHER)}
    assert set(rows) == {"AAPL", "APP", "APLE", "BRK-B", "VOO"}
    assert rows["AAPL"]["name"] == "Apple Inc." and rows["VOO"]["type"] == "fund" and rows["VOO"]["market"] == "NYSE Arca"


def test_exact_ticker_first_then_beginnings_then_larger_companies(cat):
    assert codes(cat, "app") == ["APP", "AAPL", "APLE"]
    assert codes(cat, "a")[:1] == ["AAPL"] and codes(cat, "apple") == ["AAPL", "APLE"]


def test_a_later_word_matches_but_the_middle_of_a_word_does_not(cat):
    assert codes(cat, "hospitality") == ["APLE"] and codes(cat, "ospital") == []


def test_paper_number_and_hebrew(cat):
    assert set(codes(cat, "5122")) == {"5122510", "5122627"}
    assert codes(cat, "לאומי") == ["604611"] == codes(cat, "6046")
    assert codes(cat, "הראל מחקה") == ["5122510"] and codes(cat, 'ת"א 125') == ["5122510"]


def test_tel_aviv_ticker_without_its_suffix_is_exact(cat):
    assert codes(cat, "lumi")[0] == "LUMI.TA"


def test_what_you_hold_comes_first(cat):
    assert codes(cat, "apple", held=frozenset({"y:APLE"}))[0] == "APLE"


def test_nothing_typed_and_nonsense(cat):
    assert cat.search("  ") == [] and cat.search("%_'\"") == []


def test_a_failed_download_keeps_the_old_list(cat):
    before = cat.count()
    cat.funder.down = True
    cat._us_sizes = lambda: {}
    report = cat.refresh()
    assert report["funder"].startswith("failed") and cat.count() == before and codes(cat, "5122510") == ["5122510"]


def test_a_lookup_is_remembered_with_both_its_codes(cat):
    cat.remember({"key": "y:KSM-F86.TA", "ref": "KSM-F86.TA", "symbol": "KSM-F86.TA", "paper_no": "1146646", "name": "KSM Government Bonds Fund",
                  "type": "fund", "exchange": "Tel Aviv", "currency": "ILS"})
    assert codes(cat, "1146646") == ["KSM-F86.TA"] == codes(cat, "ksm") == codes(cat, "קסם ETF")
    cat.refresh()
    assert codes(cat, "1146646") == ["KSM-F86.TA"]


def test_a_looked_up_share_replaces_its_number_only_row_for_good(cat):
    cat.remember({"key": "y:LUMI.TA", "ref": "LUMI.TA", "symbol": "LUMI.TA", "paper_no": "604611", "name": "Bank Leumi le-Israel B.M.",
                  "type": "stock", "exchange": "Tel Aviv", "currency": "ILS"})
    for _ in range(2):
        assert codes(cat, "6046") == codes(cat, "לאומי") == codes(cat, "lumi") == ["LUMI.TA"]
        cat.refresh()


def test_hebrew_names_work_before_the_first_download(tmp_path):
    c = Catalog(PortfolioStore(str(tmp_path / "n.db")), FakeYahoo(), FakeFunder(), ROOT)
    c.seed()
    assert "LUMI.TA" in codes(c, "לאומי") and codes(c, "lumi") == ["LUMI.TA"]


def test_share_list_page():
    rows = ",".join('{"secId":"%d","secName":"חברה %d","fVal":1.0}' % (i, i) for i in range(1000, 1200))
    f = FakeFunder({"tradeStockList": 'var stocklistData = {"x":[%s]};' % rows, "etfList": "<html>changed</html>"})
    assert Funder.all_shares(f)[0] == ("1000", "חברה 1000", 1.0)
    with pytest.raises(SourceError):
        Funder.all_etfs(f)
