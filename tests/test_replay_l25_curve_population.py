"""L25: one population per statistic, and the curve's population is the one in the table.

`daily_curves` builds its curve over every session the replay ran, including the sessions that traded
nothing, and says so. The statistics beside it were computed over `by_day.values()`, which holds only the
days with at least one trade, and `render` printed them next to the all-session count. On a book that
trades 300 of 1,250 sessions the printed day mean was about four times the true per-session mean - the
level was the error, not the significance: the SE falls by the same factor as the mean, and the t is
essentially invariant (about 2.99 trading-only against 2.96 all-session on the reviewer's simulation).

The test that matters is a book whose two sessions are not both trading days: with one of them flat, the
two populations give different means, so the assertion can tell them apart. A one-session book cannot.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import report as R          # noqa: E402


def _trade(book, pnl, risk):
    return {"book": book, "pnl": pnl, "r": pnl / risk, "risk": risk, "gross": pnl,
            "symbol": "SYM00", "exit_class": "stop", "offset_over_r": 0.0}


def _entry(book):
    return {"book": book, "symbol": "SYM00", "i": 20, "minute": 21, "filled": True,
            "offset_cents": 1.0, "offset_bps": 2.0, "below_33_33": False}


class _Res:
    def __init__(self, day, trades, entries):
        self.day = day
        self.trades = trades
        self.entries = entries
        self.decisions = []
        self.ambiguous = 0
        self.synthetic_path = False


def test_a_book_that_trades_one_of_two_sessions_has_a_day_mean_of_half_that_day():
    days = [_Res("2025-01-02", [_trade("V0", 1000.0, 1000.0)], [_entry("V0")]),
            _Res("2025-01-03", [], [])]
    doc = R.build(days, meta={"data_source": "sip"})
    c = doc["curves"]["V0"]
    assert (c["days"], c["days_traded"], c["day_pnl_mean"]) == (2, 1, 500.0), c
    row = [ln for ln in R.render(doc).splitlines() if ln.startswith("| V0 | all sessions |")]
    assert row and "| 2 | 1 | 500.00 |" in row[0], row


def test_the_trading_day_figures_are_a_labelled_second_row():
    days = [_Res("2025-01-02", [_trade("V0", 1000.0, 1000.0)], [_entry("V0")]),
            _Res("2025-01-03", [], [])]
    doc = R.build(days, meta={"data_source": "sip"})
    c = doc["curves"]["V0"]
    assert c["traded_day_pnl_mean"] == 1000.0
    text = R.render(doc)
    assert "| book / account | population | sessions traded | day mean $" in text
    assert any(ln.startswith("| V0 | trading sessions | 1 |") for ln in text.splitlines()), text[-1500:]


def test_the_population_label_follows_the_data():
    """Without a session list the curve holds trading days only, and the label must say so."""
    curves = R.daily_curves([dict(_trade("V0", 1000.0, 1000.0), day="2025-01-02")], ["V0"])
    assert curves["V0"]["population"] == "trading sessions", curves["V0"]["population"]
    curves2 = R.daily_curves([dict(_trade("V0", 1000.0, 1000.0), day="2025-01-02")], ["V0"],
                             sessions=["2025-01-02", "2025-01-03"])
    assert curves2["V0"]["population"] == "all sessions"
