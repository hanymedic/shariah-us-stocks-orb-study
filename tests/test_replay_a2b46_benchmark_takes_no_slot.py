"""A2B-46: the benchmark cannot take one of the hundred stock slots.

`compute_ranking` ranks every name in the prior sessions' history, and the store carries QQQ bars for the
benchmark. QQQ is the highest-traded name in any store, so it ranked first and `tradable = ranked[:100]`
held QQQ plus 99 stocks - while `simulate_day` builds its symbol list as everything except QQQ. The day
therefore had 99 eligible stocks, not 100: the hundredth stock by traded value was excluded every day, and
§3 defines the top hundred from the STOCK pool.
"""
import pytest

from monday.replay import engine as E


def _bars(px=50.0, minutes=20, vol=2000):
    out, p = [], px
    for i in range(minutes):
        o = p
        p = p * 1.0005
        out.append({"t": "09:%02d" % i, "o": o, "h": max(o, p), "l": min(o, p), "c": p, "v": vol})
    return out


def _history(days, stocks=100, with_benchmark=True):
    hist = {}
    for d in days:
        row = {"S%03d" % i: _bars(px=50.0 + i) for i in range(stocks)}
        if with_benchmark:
            row["QQQ"] = _bars(px=400.0, vol=20000)      # the highest traded value in the store
        hist[d] = row
    return hist


def test_the_benchmark_is_not_in_the_tradable_set():
    days = ["2021-01-%02d" % d for d in range(1, 22)]
    rank = E.compute_ranking(_history(days), "2021-01-22")
    assert "QQQ" in rank["values"], "the fixture is pointless unless the benchmark is ranked at all"
    assert "QQQ" not in rank["tradable"], (
        "the benchmark holds one of the hundred slots: %d stocks are tradable, and the hundredth stock "
        "by traded value is excluded from the day" % (len(rank["tradable"] - {"QQQ"}),))
    assert len(rank["tradable"]) == 100, sorted(rank["tradable"])[:3]
    assert "S000" in rank["tradable"], (
        "the weakest of the hundred stocks was displaced by the benchmark")


def test_a_hundred_stocks_rank_a_hundred_stocks_without_a_benchmark():
    """The control: with no benchmark row in the history nothing changes."""
    days = ["2021-01-%02d" % d for d in range(1, 22)]
    rank = E.compute_ranking(_history(days, with_benchmark=False), "2021-01-22")
    assert len(rank["tradable"]) == 100 and "S000" in rank["tradable"]
