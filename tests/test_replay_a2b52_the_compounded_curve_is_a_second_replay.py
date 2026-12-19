"""A2B-52: the compounded curve is a second replay, not the first run's returns scaled.

The defect, as its author put it: `daily_curves` multiplied each session's return - a return computed
on the starting capital - into a running total, and kept the share counts the independently funded run
chose. Those shares were sized off a fixed 100,000, so compounding the returns assumes each day traded
with the previous day's capital while the position sizes say otherwise. The headline compounded figure,
and everything derived from it including max drawdown, was therefore not what the strategy would have
produced.

Whole shares and per-trade costs break the proportionality the scaling assumes. After a 1,000 loss, the
next entry at 1,990 exits at 2,000: scaling reports 99,091.00, the book's own sizing and costs on
99,000 give 99,082.73. Over five years the gap compounds too, because it is a difference in the
account's balance at every later session.

So the fix is not a different formula over the trade log. The log holds the shares a fixed 100,000
bought, not the shares a different equity would have bought, and it does not hold the entries a smaller
account would have been refused. The compounded figure has to be traded: every session replayed with
the compounded equity as its start, so the book's own sizing (whole shares, the cash guard, the 20%
position and 40% deployment cap), its own costs and its own slot limits decide what happens.

What these tests hold, in the order the fix matters:

1. The number. `test_the_compounded_figure_is_the_book_replayed_at_the_previous_sessions_equity`
   computes the account with nothing but `simulate_day` - day two started at day one's ending equity -
   and requires the report to print it. The fixture is chosen so the two implementations disagree in
   the shares themselves (21 at a fixed 100,000, 22 at the carried equity), which is the discriminator:
   a fixture where both agree proves nothing about either.
2. The drawdown, which is derived from the curve and was therefore wrong with it.
3. The honest interim. A run that did not replay the account prints no compounded figure at all, and
   says "not measured"; it never prints the scaled estimate in that column.
4. The reasoning the label commit (46253b6) wrote, which the fix must not delete: the scaled estimate is
   kept, named, and is still described as not the account, with the auditor's two figures.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import engine as E         # noqa: E402
from monday.replay import report as RPT       # noqa: E402
from monday.replay import synth               # noqa: E402

START = 100000.0
DAY_ONE, DAY_TWO = "2025-11-26", "2025-11-28"


def _session(day, base=900.0, entry_bar=165, n_bars=210, gap=1.030):
    """One 13:00 session that fills a single entry and exits it through the target on a gap.

    The entry is decided at 12:15 (bar 165) and fills at the next minute's open, which is the ask the
    decision read; the bar after the fill opens `gap` away from the fill, through the target when gap
    is above 1 and through the stop when it is below, so the exit is that open. The price
    is high on purpose: at 900 a 20% position is 21 whole shares, so a session's gain moves the next
    session's share count by a whole share, and the two implementations cannot agree by accident.
    """
    def minute(i, o, c, vol):
        return {"i": i, "t": "%sT%02d:%02d:00-05:00" % (day, 9 + (30 + i) // 60, (30 + i) % 60),
                "o": o, "h": max(o, c) + 0.05 * base / 100.0, "l": min(o, c) - 0.05 * base / 100.0,
                "c": c, "v": vol, "vw": c}

    fill = base * 1.006 * 1.0002 * 1.005        # the ask the decision reads: the next minute's open
    bars, qqq = [], []
    for i in range(n_bars):
        if i < entry_bar:
            bars.append(minute(i, base, base, 2000))
        elif i == entry_bar:
            # the breakout: a green bar above the opening range, on 2.5x the baseline volume
            bars.append(minute(i, base * 1.004, base * 1.006, 5000))
        elif i == entry_bar + 1:
            # the fill minute: holds, and no target is available on the bar the fill happened in
            bars.append(minute(i, fill, fill, 2000))
        else:
            # opens through the target or the stop: the exit is the bar's open, a gap through the level
            bars.append(minute(i, fill * gap, fill * gap, 2000))
        qqq.append(minute(i, 400.0, 400.0, 90000))
    day_bars = {"SYM00": bars, "QQQ": qqq}
    return day, day_bars, synth.make_history(days=20, symbols=1), synth.tape_for(day_bars, day)


def _run(day, start=START, gap=1.030):
    d, bars, hist, tape = _session(day, gap=gap)
    return E.simulate_day(d, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                          books=[B.BookSpec("V0")], fill_model="ask", start=start)


def _pnl(res):
    return sum(t["pnl"] for t in res.trades)


def _shares(res):
    return [t["shares"] for t in res.trades]


def _independent(days):
    return [_run(d) for d in days]


def _replayed(days, start=START, gaps=None):
    """The second pass, driven the way the CLI drives it: the same day inputs, one session at a time."""
    from monday.replay import compound as C     # imported here: the pass is what this test adds
    gaps = gaps or {}
    run = C.CompoundRun([B.BookSpec("V0")], start=start)
    for d in days:
        _day, bars, hist, tape = _session(d, gap=gaps.get(d, 1.030))
        run.day(d, bars, hist, dict(tape=tape, qqq=bars.get("QQQ"), fill_model="ask"))
    return run.block()


def _doc(ind, days, gaps=None):
    """The report, carrying the compounded pass.

    The fallback is deliberate: on the code before this fix the report cannot carry a pass, and building
    it without one is what makes the assertions below fail on the NUMBER - the scaled estimate where the
    account should be - instead of on an unexpected keyword. A test that goes red on a signature proves
    nothing about the defect.
    """
    try:
        return RPT.build(ind, meta={}, compound=_replayed(days, gaps=gaps))
    except (ImportError, TypeError):
        return RPT.build(ind, meta={})


def _oracle(days):
    """The compounded account computed with nothing but simulate_day: each session at the last equity.

    This is the number the report has to print, and it does not touch the fix: it is the definition.
    """
    ind = _independent(days)
    equity = START
    for res in ind[:-1]:
        equity += _pnl(res)
    last = _run(days[-1], start=equity)
    return ind, equity + _pnl(last), last


def _scaled(ind):
    """What the defect printed: each session's return on the starting capital, multiplied up."""
    curve = START
    for res in ind:
        curve *= (1 + _pnl(res) / START)
    return curve


def _drawdown(path):
    """(deepest drawdown %, the peak and the trough it ran from and to), computed here from the path."""
    peak, worst, at_peak, at_trough = None, 0.0, None, None
    for v in path:
        peak = v if peak is None else max(peak, v)
        if peak:
            dd = v / peak - 1.0
            if dd < worst:
                worst, at_peak, at_trough = dd, peak, v
    return worst * 100.0, at_peak, at_trough


# ------------------------------------------------------------------ the number (1)
def test_the_compounded_figure_is_the_book_replayed_at_the_previous_sessions_equity():
    """The headline. Day two trades the equity day one ended with, so its own sizing picks the shares."""
    days = [DAY_ONE, DAY_TWO]
    ind, expected, second = _oracle(days)
    # the fixture must discriminate: the carried equity buys a different whole number of shares. If it
    # did not, this test would pass under the scaling as well and would prove nothing.
    assert _shares(ind[1]) != _shares(second), (
        "the fixture proves nothing: the carried equity bought %s shares, the fixed 100,000 bought %s"
        % (_shares(second), _shares(ind[1])))
    scaled = _scaled(ind)
    assert expected != pytest.approx(scaled, rel=1e-9), "the fixture proves nothing: the two agree"

    doc = _doc(ind, days)
    c = doc["curves"]["V0"]
    assert c["compounded_resized"] is True, c.get("compounded_basis")
    assert "replayed" in (c["compounded_basis"] or "")
    assert c["compounded_final"] == pytest.approx(expected, abs=0.01), (
        "the compounded figure is %s; the book replayed at the previous session's equity ends at %.2f "
        "and the scaled estimate at %.2f. The difference is the whole-share and cost rounding the "
        "scaling ignores (A2B-52)" % (c["compounded_final"], expected, scaled))
    assert c["compounded_final"] != pytest.approx(scaled, rel=1e-9), (
        "the report printed the scaled estimate as the compounded account")
    # and the pass itself bought the shares the oracle bought, not the independent run's
    block = _replayed(days)
    assert block["books"]["V0"]["shares_by_day"][DAY_TWO] == _shares(second)


def test_the_compounded_max_drawdown_is_the_drawdown_the_account_took():
    """Everything derived from the curve was wrong with it, drawdown included."""
    # a win, then a session that gaps through its stop: the account's own path turns down
    days = [DAY_ONE, DAY_TWO, "2025-12-01"]
    gaps = {DAY_TWO: 0.970}
    ind = [_run(d, gap=gaps.get(d, 1.030)) for d in days]
    block = _replayed(days, gaps=gaps)
    path = block["books"]["V0"]["equity"]
    dd_pct, dd_peak, dd_trough = _drawdown(path)
    assert dd_pct < 0, "the fixture proves nothing: the account never drew down"
    doc = _doc(ind, days, gaps=gaps)
    c = doc["curves"]["V0"]
    assert c["compounded_max_drawdown_pct"] == pytest.approx(dd_pct, abs=1e-3)   # rounded to 3 dp
    assert c["compounded_dd_peak"] == pytest.approx(dd_peak, abs=0.01)
    assert c["compounded_dd_trough"] == pytest.approx(dd_trough, abs=0.01)
    # and it is not the scaled estimate's drawdown: that curve holds the independent run's shares, so
    # its trough is a different number whenever the whole-share rounding moved them
    scaled = _scaled(ind)
    assert c["scaled_on_start_final"] == pytest.approx(scaled, abs=0.01)
    assert c["compounded_final"] != pytest.approx(scaled, rel=1e-9)


# ------------------------------------------------------------------ the honest interim (3)
def test_a_run_that_did_not_replay_the_account_prints_no_compounded_figure():
    days = [DAY_ONE, DAY_TWO]
    ind = _independent(days)
    doc = RPT.build(ind, meta={})
    c = doc["curves"]["V0"]
    assert c["compounded_final"] is None
    assert c["compounded_max_drawdown_pct"] is None
    assert c["compounded_resized"] is None
    assert c["compounded_status"] == "not measured"
    assert doc["compound"]["measured"] is False
    md = RPT.render(doc)
    assert "NOT measured" in md
    # the scaled estimate is still carried, under its own name, so the comparison survives - and it is
    # not printed in the compounded column
    assert c["scaled_on_start_final"] == pytest.approx(_scaled(ind), abs=0.01)
    assert "%s" % c["scaled_on_start_final"] not in md.split("## Curves")[-1]


def test_a_pass_over_other_sessions_is_refused_rather_than_shifted():
    """A pass over a different day list would put one session's equity beside another's P&L."""
    days = [DAY_ONE, DAY_TWO]
    ind = _independent(days)
    block = _replayed([DAY_ONE])            # one session: not this run's two
    doc = RPT.build(ind, meta={}, compound=block)
    assert doc["compound"]["measured"] is False
    assert "differ" in (doc["compound"]["error"] or "")
    assert doc["curves"]["V0"]["compounded_final"] is None


# ------------------------------------------------------------------ the label's reasoning (4)
def test_the_page_keeps_the_reasoning_the_label_commit_wrote():
    """46253b6 named the gap; the fix replaces the label but must not delete why the two differ."""
    days = [DAY_ONE, DAY_TWO]
    ind = _independent(days)
    md = RPT.render(RPT.build(ind, meta={}, compound=_replayed(days)))
    assert "it is a second replay" in md
    assert "99,091.00 scaled against 99,082.73" in md, (
        "the auditor's two figures are the evidence that the two curves are different numbers")
    assert "do NOT re-size the shares" not in md, (
        "the page still says the compounded curve does not re-size the shares, which the fix changed")


def test_the_checklist_row_answers_the_re_sized_curve_with_the_replay():
    days = [DAY_ONE, DAY_TWO]
    ind = _independent(days)
    md = RPT.render(RPT.build(ind, meta={}, compound=_replayed(days)))
    row = [ln for ln in md.split("\n") if "previous day ended with" in ln]
    assert row, "the §11.5 checklist lost its compounded-curve line"
    assert "second replay" in row[0]
