import math
import random
from datetime import date, timedelta

import pytest

from newsroom.portfolio import metrics as M
from newsroom.portfolio.metrics import Fx, Holding, Series, Tx

USD = Fx({"ILS": Series([("2026-01-01", 4.0), ("2026-01-07", 3.0)])})       # shekels per dollar


def holding(txs, prices, hid=1, ccy="USD", **kw):
    return Holding(hid, f"H{hid}", ccy, kw.pop("type", "stock"), [Tx(*t) for t in txs], Series(prices), **kw)


# ---- cost, gains, splits --------------------------------------------------------------------------------
def test_average_cost_and_realized_gain():
    # 10 @ 100 + 10 @ 120 with fees 10 -> cost 2210, average 110.5; selling 5 @ 130 (fee 5) realizes 645 - 552.5
    p = M.position([Tx("2026-01-05", "buy", 10, 100, 4), Tx("2026-01-06", "buy", 10, 120, 6), Tx("2026-01-07", "sell", 5, 130, 5)])
    assert (p.qty, p.cost, p.realized) == (15, pytest.approx(1657.5), pytest.approx(92.5))
    assert p.avg_cost == pytest.approx(110.5)


def test_selling_everything_resets_cost_and_the_holding_period():
    p = M.position([Tx("2026-01-05", "buy", 10, 100), Tx("2026-01-06", "sell", 10, 110), Tx("2026-02-02", "buy", 1, 50)])
    assert (p.qty, p.cost, p.realized, p.first_buy) == (1, 50, 100, "2026-02-02")


def test_selling_more_than_held_is_refused():
    with pytest.raises(M.OversoldError):
        M.position([Tx("2026-01-05", "buy", 1, 100), Tx("2026-01-06", "sell", 2, 100)])


def test_split_restates_older_transactions_only():
    t = M.split_adjusted([Tx("2020-08-28", "buy", 10, 400), Tx("2020-09-01", "buy", 10, 130)], [("2020-08-31", 4.0)])
    assert [(x.qty, x.price) for x in t] == [(40, 100), (10, 130)]


def test_a_split_is_not_a_gain():
    h = holding([("2026-01-05", "buy", 1, 400)], [("2026-01-05", 100), ("2026-01-06", 100), ("2026-01-07", 100)], splits=[("2026-01-07", 4.0)])
    r = M.build_record([h], USD, "USD", "2026-01-07")
    assert r.value == [400, 400, 400] and r.index[-1] == pytest.approx(100)


# ---- returns ------------------------------------------------------------------------------------------------
def test_time_weighted_return_ignores_deposits():
    # +10%, then a large purchase, then +10%: 21% whatever was added
    h = holding([("2026-01-05", "buy", 1, 100), ("2026-01-07", "buy", 100, 110)],
                [("2026-01-05", 100), ("2026-01-06", 110), ("2026-01-07", 121)])
    r = M.build_record([h], USD, "USD", "2026-01-07")
    # day 3: value 12221, base 110 + 11000
    assert r.returns == [0, pytest.approx(0.1), pytest.approx(12221 / 11110 - 1)]
    assert r.index[-1] == pytest.approx(121) and r.invested[-1] == pytest.approx(11100)


def test_a_sale_is_not_a_loss():
    h = holding([("2026-01-05", "buy", 10, 100), ("2026-01-06", "sell", 5, 100)], [("2026-01-05", 100), ("2026-01-06", 100)])
    r = M.build_record([h], USD, "USD", "2026-01-06")
    assert r.value == [1000, 500] and r.returns == [0, 0]


def test_dividend_goes_to_who_held_it_the_evening_before():
    prices = [("2026-01-05", 100), ("2026-01-06", 98), ("2026-01-07", 98)]
    held = holding([("2026-01-05", "buy", 10, 100)], prices, dividends=[("2026-01-06", 2.0)])
    late = holding([("2026-01-06", "buy", 10, 98)], prices, dividends=[("2026-01-06", 2.0)])
    a, b = (M.build_record([h], USD, "USD", "2026-01-07") for h in (held, late))
    assert sum(a.by_holding[1]["dividends"]) == 20 and a.index[-1] == pytest.approx(100)     # price drop = dividend
    assert sum(b.by_holding[1]["dividends"]) == 0


def test_exchange_rate_of_each_day_is_used():
    h = holding([("2026-01-05", "buy", 1, 100)], [("2026-01-05", 100), ("2026-01-07", 100)])
    r = M.build_record([h], USD, "ILS", "2026-01-07")
    assert r.value == [400, 400, 300] and r.index[-1] == pytest.approx(75)
    cost = M.position(h.txs, lambda a, d: a * USD.rate("USD", "ILS", d)).cost
    assert cost == 400


def test_different_holidays_carry_the_last_price_forward():
    a = holding([("2026-01-05", "buy", 1, 10)], [("2026-01-05", 10), ("2026-01-07", 12)], 1)
    b = holding([("2026-01-05", "buy", 1, 20)], [("2026-01-05", 20), ("2026-01-06", 21)], 2)
    assert M.build_record([a, b], USD, "USD", "2026-01-07").value == [30, 31, 33]


def test_weekend_trade_and_prices_older_than_the_source_knows():
    h = holding([("2026-01-04", "buy", 2, 50)], [("2026-01-07", 55)])            # a Sunday, before the first known price
    r = M.build_record([h], USD, "USD", "2026-01-07")
    assert r.days[0] == "2026-01-05" and r.value == [100, 100, 110] and r.returns[0] == 0


def test_missing_exchange_rate_is_an_error_not_a_zero():
    with pytest.raises(ValueError):
        M.build_record([holding([("2026-01-05", "buy", 1, 1)], [("2026-01-05", 1)], ccy="EUR")], USD, "USD", "2026-01-06")


def test_xirr():
    assert M.xirr([("2025-01-01", -100), ("2026-01-01", 110)]) == pytest.approx(0.10, abs=1e-6)
    # 100 for a year and 100 for half a year, worth 215: solves 100(1+r) + 100(1+r)^0.5 = 215
    r = M.xirr([("2025-01-01", -100), ("2025-07-02", -100), ("2026-01-01", 215)])
    assert 100 * (1 + r) + 100 * (1 + r) ** (183 / 365) == pytest.approx(215, abs=1e-4)
    assert M.xirr([("2025-01-01", -100), ("2026-01-01", 50)]) == pytest.approx(-0.5, abs=1e-6)
    assert M.xirr([("2025-01-01", -100)]) is None


def test_periods_longer_than_the_portfolio_are_left_empty():
    h = holding([("2026-01-05", "buy", 1, 100)], [("2026-01-05", 100), ("2026-01-06", 100), ("2026-01-16", 110)])
    rows = {p["label"]: p["portfolio"] for p in M.period_returns(M.build_record([h], USD, "USD", "2026-01-17"), "2026-01-17")}
    assert rows["1 day"] == pytest.approx(0.1)            # Saturday: still Friday's move
    assert rows["1 week"] == pytest.approx(0.1) and rows["Since start"] == pytest.approx(0.1)
    assert rows["1 month"] is None and rows["1 year"] is None


def test_monthly_returns_compound_to_the_total():
    rnd, d, p, prices = random.Random(1), date(2025, 1, 1), 100.0, []
    while d <= date(2025, 6, 30):
        p *= 1 + rnd.gauss(0, 0.01)
        prices.append((d.isoformat(), p))
        d += timedelta(days=1)
    r = M.build_record([holding([("2025-01-01", "buy", 1, prices[0][1])], prices)], USD, "USD", "2025-06-30")
    months = M.grouped_returns(r, 7)
    assert len(months) == 6 and math.prod(1 + x for _, x in months) * 100 == pytest.approx(r.index[-1])


# ---- risk -----------------------------------------------------------------------------------------------------
def test_risk_statistics_by_hand():
    d = [0.01, -0.02, 0.03, 0.0]                          # mean 0.005; squared deviations sum to 0.0013
    sd = math.sqrt(0.0013 / 3)
    assert M.volatility(d) == pytest.approx(sd * math.sqrt(252))
    assert M.sharpe(d, 0.0) == pytest.approx(0.005 / sd * math.sqrt(252))
    assert M.sharpe(d, 0.0252) == pytest.approx((0.005 - 0.0001) / sd * math.sqrt(252))
    assert M.sortino(d, 0.0) == pytest.approx(0.005 / 0.01 * math.sqrt(252))        # one loss of 2% in 4 days -> 1%
    assert M.sharpe([0.0, 0.0], 0.0) is None


def test_beta_and_correlation():
    m = [0.01, -0.02, 0.03, 0.0]
    assert M.beta([2 * x + 0.001 for x in m], m) == pytest.approx(2) and M.corr([-x for x in m], m) == pytest.approx(-1)
    assert M.beta(m, [0.0] * 4) is None and M.corr(m, [0.0] * 4) is None


def test_value_at_risk():
    assert M.value_at_risk([x / 1000 for x in range(-50, 51)]) == pytest.approx(0.045)
    assert M.value_at_risk([0.01, 0.02]) == 0.0


def test_drawdown():
    assert M.drawdowns([100, 120, 90, 120, 132]) == [0, 0, pytest.approx(-0.25), 0, 0]


def test_concentration():
    c = M.concentration([0.25] * 4)
    assert c["effective"] == pytest.approx(4) and c["top5"] == 1 and M.concentration([1.0])["effective"] == 1


def test_todays_mix_is_weighted_and_short_histories_are_left_out():
    days = M.weekdays("2025-12-01", "2026-12-24")
    rnd = random.Random(2)
    a, b, pa, pb = [], [], 100.0, 50.0
    for d in days:
        x = rnd.gauss(0, 0.01)
        pa, pb = pa * (1 + x), pb * (1 + 2 * x)
        a.append((d, pa))
        b.append((d, pb))
    hs = [holding([], a, 1), holding([], b, 2), holding([], b[-10:], 3)]
    be = M.behaviour(hs, {1: 300.0, 2: 100.0, 3: 50.0}, USD, "USD", "2026-12-24")
    assert be.left_out == [3] and be.weights == {1: 0.75, 2: 0.25}
    assert be.portfolio_daily[5] == pytest.approx(1.25 * be.daily[1][5], rel=1e-6)
    assert M.beta(be.portfolio_daily, be.daily[1]) == pytest.approx(1.25, rel=1e-6)
    shares = [be.weights[i] * M.cov(be.weekly[i], be.portfolio_weekly) / M.cov(be.portfolio_weekly, be.portfolio_weekly) for i in (1, 2)]
    assert sum(shares) == pytest.approx(1)                # risk contributions add up to the whole


def test_date_helpers():
    assert M.months_back("2026-03-31", 1) == "2026-02-28" and M.months_back("2026-01-15", 12) == "2025-01-15"
    assert M.range_start("ytd", "2026-05-05") == "2025-12-31" and M.range_start("all", "2026-05-05") is None
