"""B6: the replay's B runner candle exits test the spread (SPEC §7.12).

A candle exit is sent by the engine, so it waits for a usable quote, for at most three completed
candles, and a quote wider than 0.30% is defective like a missing, crossed or stale one. This drives
the whole replay day: the runner's exit candle closes under EMA9 while the quote at the send moment
is 0.5% wide, and the engine has to wait the three candles and class the exit quote-defect with the
reason "wide", rather than sell at the wide bid.
"""
import dataclasses
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as BK                               # noqa: E402
from test_replay_ea24_candle_exit_quote import _day                 # noqa: E402

OPEN_S = 9 * 3600 + 30 * 60


def _send_s(i):
    return OPEN_S + (i + 1) * 60 + 2


def test_a_wide_quote_at_the_send_moment_makes_the_runner_wait_three_candles(monkeypatch):
    from monday.replay import engine as E
    from monday.replay import quote_source as QS
    day, bars, hist, tape = _day()
    real = QS.snapshot
    wide_at = {_send_s(i) for i in range(186, 200)}

    def wide(source, sym, at):
        q = real(source, sym, at)
        if sym == "SYM00" and q is not None and at.hour * 3600 + at.minute * 60 + at.second in wide_at:
            # fresh and uncrossed, 0.5% wide: defective only by its spread
            return dataclasses.replace(q, bid=round(q.ask * 0.995, 2))
        return q

    monkeypatch.setattr(E.qs, "snapshot", wide)
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[BK.B_ACCOUNT], fill_model="ask")
    kinds = [(t.get("kind"), t.get("exit_i") or t.get("i")) for t in res.trades]
    runner = [t for t in res.trades
              if str(t.get("kind", "")).startswith("b_runner")
              or str(t.get("defect_of", "")).startswith("b_runner")]
    assert runner, kinds
    t = runner[0]
    assert t["kind"] == "quote-defect", "a 0.5%% wide quote is not a usable bid: %r" % kinds
    assert t.get("defect_reason") == "wide"
    assert t.get("waited_candles") == 3


def test_without_the_wide_quote_the_runner_sells_on_the_candle_that_said_to_leave():
    from monday.replay import engine as E
    day, bars, hist, tape = _day()
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[BK.B_ACCOUNT], fill_model="ask")
    runner = [t for t in res.trades if str(t.get("kind", "")).startswith("b_runner")]
    assert runner and runner[0]["kind"] == "b_runner_ema9"
