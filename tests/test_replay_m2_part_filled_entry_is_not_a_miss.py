"""M2: a B entry that filled in any part is not a miss.

§9.1: the missed book opens on a cancelled entry. B sends its two halves as two orders (§6.7, B5);
when the first half does not fill and the second does, the position exists and holds its slot, so the
signal was not missed. The replay recorded the entry with `filled: False` (the first half's) and the
missed book read that alone, so the signal was counted both as a trade and as a miss (§9.1, §9.2).
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import books as BK                               # noqa: E402
from monday.replay import engine as E                               # noqa: E402
from monday.replay import missed as M                               # noqa: E402
from test_replay_ea24_candle_exit_quote import _day                 # noqa: E402

ENTRY_MINUTE = 166
SEND = ENTRY_MINUTE * 60 + 2.0


def _second_half_only(events):
    # the same edit as B5's stop-only case: the first half misses, the second fills at +10.8 s
    events.append((SEND + 0.2, 101.46, 101.50, 101.50))
    for n, e in enumerate(events):
        if SEND < e[0] <= SEND + 12.0:
            events[n] = (e[0], 101.46, 101.50, 101.50)
    events.append((SEND + 10.8, 101.26, 101.30, 101.30))


def test_an_entry_whose_second_half_filled_opens_no_missed_row():
    day, bars, hist, tape = _day()
    path = tape[("SYM00", day)][ENTRY_MINUTE]
    _second_half_only(path.events)
    path.events.sort(key=lambda e: e[0])
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"), books=[BK.B_ACCOUNT])
    e = [x for x in res.entries if x["book"] == "B"][0]
    assert e["filled"] is False and e["second_half"]["filled"] is True
    assert res.trades, "the second half's position traded"
    rows, _filled = M.aggregate([res], {day: bars})
    assert rows == [], "a filled second half is a trade, not a miss: %r" % rows


def test_build_skips_an_entry_with_any_filled_half():
    bars = [{"i": i, "o": 100.0, "h": 100.1, "l": 99.9, "c": 100.0, "v": 1000} for i in range(30)]
    base = {"book": "B", "symbol": "AAA", "i": 3, "minute": 4, "limit": 100.02, "filled": False,
            "first_ask_after_cancel": 100.05, "returned_within_60s": False}
    part = dict(base, second_half={"filled": True, "fill_price": 100.01})
    none = dict(base, second_half={"filled": False, "fill_price": None})
    assert M.build([part], {"AAA": bars}) == []
    assert len(M.build([none], {"AAA": bars})) == 1
