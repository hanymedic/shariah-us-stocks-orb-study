"""D1 (the owner's decision of 15 December 2026, decision 34): for account B one trade is one entry signal.

B books a record per half when the halves exit apart and one record when both stop together. Every
per-trade figure counts one trade per signal: the records of one entry are combined into one trade
whose P&L, gross, costs and risk are the sums of its halves, R = summed P&L / summed risk, and
win or loss is read on the summed P&L. A signal is a quote-defect trade if any of its exits is.

Hand check (BookAccount, 200 shares at 100.00, stop 99.35, target 101.30):
    winner: target half 100 sh out at 101.30: gross 130, commission 1, slippage 2 + 2.026, P&L
            124.974 on risk 65; breakeven runner 100 sh out at 100.00: P&L -5.00 on risk 65.
            As one trade: P&L 119.974, risk 130, R 0.922877.
    loser:  both halves stopped together at 99.35: P&L -139.974, risk 130, R -1.076723.
    Report: 2 trades, win rate 50%, R total -0.154 (-0.153846), R mean -0.077, mean risk $130.
    The per-half reading it replaces: 3 trades, win rate 33.3%, R total +0.769, mean risk $86.67.
    Daily P&L 119.974 and -139.974, total -20.00, unchanged.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import books as B  # noqa: E402
from monday.replay import engine as R  # noqa: E402
from monday.replay import index as IDX  # noqa: E402
from monday.replay import missed as M  # noqa: E402
from monday.replay import report as RPT  # noqa: E402

DAYS = ["2024-03-04", "2024-03-05"]
META = {"offset": 0.02, "offset_cents": 2.0, "offset_bps": 2.0}


def _account(day):
    # one account per session, as the engine makes them; the engine names the session on it, so
    # the entry's id is unique over the whole run
    acct = B.BookAccount(B.B_ACCOUNT)
    acct.session = day
    acct.open("AAA", 100.00, 200, 99.35, 101.30, 11, meta=dict(META), bar=10)
    return acct


def _winner():
    acct = _account(DAYS[0])
    t1 = acct.close_part("AAA", 101.30, 30, "target", 100, i=30, extra={"half": 1})
    t2 = acct.close_part("AAA", 100.00, 60, "stop", 100, i=60, extra={"half": 2})
    return [t1, t2]


def _loser():
    acct = _account(DAYS[1])
    return [acct.close("AAA", 99.35, 25, "stop", i=25)]


def _results(quote_defect_runner=False):
    win, lose = _winner(), _loser()
    if quote_defect_runner:
        win[1] = dict(win[1], kind="quote-defect", quote_defect=True)
    out = []
    for d, ts in zip(DAYS, (win, lose)):
        r = R.DayResult(d)
        r.trades = ts
        r.entries = [{"book": "B", "symbol": "AAA", "i": 10, "minute": 11, "ask": 100.0,
                      "limit": 100.02, "offset": 0.02, "offset_cents": 2.0, "offset_bps": 2.0,
                      "below_33_33": False, "filled": True, "fill_price": 100.0,
                      "fill_how": "on_arrival"}]
        out.append(r)
    return out


def _doc(**kw):
    return RPT.build(_results(**kw), meta={"account_names": ["B"]})


def test_the_halves_are_what_the_book_records():
    win, lose = _winner(), _loser()
    assert [round(t["pnl"], 3) for t in win] == [124.974, -5.0]
    assert [t["risk"] for t in win] == [pytest.approx(65.0), pytest.approx(65.0)]
    assert lose[0]["pnl"] == pytest.approx(-139.974) and lose[0]["risk"] == pytest.approx(130.0)


def test_b_counts_one_trade_per_entry_signal():
    s = _doc()["books_summary"]["B"]
    assert (s["trades"], s["wins"], s["losses"]) == (2, 1, 1)
    assert s["win_rate_pct"] == pytest.approx(50.0)
    assert s["r_total"] == pytest.approx(-0.1538, abs=1e-4)
    assert s["r_mean"] == pytest.approx(-0.0769, abs=1e-4)
    assert s["risk_mean"] == pytest.approx(130.0, abs=0.005)
    assert s["mean_win_usd"] == pytest.approx(119.97, abs=0.005)
    assert s["mean_win_r"] == pytest.approx(0.9229, abs=1e-4)
    assert s["mean_loss_usd"] == pytest.approx(-139.97, abs=0.005)
    assert s["mean_loss_r"] == pytest.approx(-1.0767, abs=1e-4)


def test_the_money_does_not_move():
    doc = _doc()
    s, c = doc["books_summary"]["B"], doc["curves"]["B"]
    assert s["pnl"] == pytest.approx(-20.00, abs=0.005)
    assert s["gross_pnl"] == pytest.approx(0.0, abs=0.005)
    assert s["cost_total"] == pytest.approx(20.0, abs=0.005)
    assert c["independent_final"] == pytest.approx(99980.00, abs=0.005)
    assert c["worst_day"] == pytest.approx(-139.97, abs=0.005)
    days = doc["years"]["by_book"]["B"]["2024"]
    assert days["pnl"] == pytest.approx(-20.00, abs=0.005)


def test_the_per_exit_rows_are_kept():
    s = _doc()["books_summary"]["B"]
    assert len(s["trades_list"]) == 3
    assert s["exits"]["real target"]["n"] == 1
    assert s["exits"]["breakeven runner"]["n"] == 1
    assert s["exits"]["real stop"]["n"] == 1


def test_the_year_rows_count_signals():
    y = _doc()["years"]["by_book"]["B"]["2024"]
    assert (y["trades"], y["wins"]) == (2, 1)
    assert y["r"] == pytest.approx(-0.154, abs=5e-4)


def test_the_index_rows_count_signals():
    trades = [dict(t, day=r.day) for r in _results() for t in r.trades]
    rows = IDX._book_rows(trades, [])
    first = rows["B"][DAYS[0]]
    assert (first["trades"], first["wins"]) == (1, 1)
    assert first["r"] == pytest.approx(0.9229, abs=1e-4)
    assert first["risk_sum"] == pytest.approx(130.0)
    assert first["pnl"] == pytest.approx(119.97, abs=0.005)


def test_a_signal_with_a_quote_defect_exit_stays_out_of_the_averages():
    s = _doc(quote_defect_runner=True)["books_summary"]["B"]
    assert s["trades"] == 2
    assert s["quote_defect_excluded"] == 1 and s["trades_averaged"] == 1
    assert s["r_mean"] == pytest.approx(-1.0767, abs=1e-4)
    assert s["win_rate_pct"] == pytest.approx(0.0)


def test_b_filled_set_for_9_3_is_one_figure_per_signal():
    trades = [t for r in _results() for t in r.trades]
    pcts = M.filled_pcts(trades)
    # 119.974 / 20,000 and -139.974 / 20,000 in % of the signal's notional
    assert pcts == [pytest.approx(0.59987), pytest.approx(-0.69987)]
    block = M.report_block([], pcts, sessions_seen=2, trades=trades)
    assert block["b"]["filled"]["n"] == 2
    assert block["b"]["filled"]["mean_pct"] == pytest.approx(-0.05, abs=1e-9)


def test_the_engine_names_each_entry_once_for_all_its_records():
    from test_replay_ea24_candle_exit_quote import _day
    day, bars, hist, tape = _day()
    res = R.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"), books=[B.B_ACCOUNT])
    ids = [t.get("entry_id") for t in res.trades]
    assert len(ids) == 2 and ids[0] is not None and ids[0] == ids[1], ids
    assert str(day) in ids[0]
    assert len(M.per_signal(res.trades)) == 1
