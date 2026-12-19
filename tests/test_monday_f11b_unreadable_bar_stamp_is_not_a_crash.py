"""F11b: a bar whose stamp cannot be read does not crash a restart's backfill (SPEC v10 §2.3, 62f2beb).

`LiveMarket.load` installs each symbol's bars and then records the symbol's last trade. Before 62f2beb
that line was `parse_iso(last["t"])`, so a single unreadable stamp raised out of `load` after that
symbol's bars were already installed, and every symbol after it in the backfill was never loaded: a
restart's recovery aborted halfway. The rule is that such a stamp leaves the symbol's last-trade time
unset and nothing else changes. No test held it; these fail on the pre-62f2beb marketdata.py.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from monday.marketdata import LiveMarket                            # noqa: E402


def _bar(t, c, v=1000):
    return {"t": t, "o": c, "h": c, "l": c, "c": c, "v": v, "vw": c}


def _backfill():
    m = LiveMarket(["S001", "S002"])
    rows = {
        "S001": [_bar("2026-12-14T14:30:00Z", 100.0), _bar("not-a-time", 100.5)],
        "S002": [_bar("2026-12-14T14:30:00Z", 50.0), _bar("2026-12-14T14:31:00Z", 50.2)],
    }
    added = m.load(rows, {})
    return m, added


def test_load_does_not_raise_and_installs_every_symbol():
    m, added = _backfill()
    assert added == {"S001": 2, "S002": 2}, added
    assert [b["c"] for b in m.bars_for("S002")] == [50.0, 50.2], (
        "the symbol after the unreadable stamp was never loaded")


def test_the_unreadable_stamp_leaves_the_last_trade_time_unset():
    m, _ = _backfill()
    price, when = m.last_trade["S001"]
    assert price == 100.5 and when is None, m.last_trade["S001"]
    # the readable symbol still carries an instant, not a string
    p2, t2 = m.last_trade["S002"]
    assert p2 == 50.2 and t2 is not None and not isinstance(t2, str), m.last_trade["S002"]


def test_the_snapshot_of_that_symbol_still_reads():
    m, _ = _backfill()
    snap = m.snapshot("S001")
    assert snap["last"] == 100.5 and snap["bars"] == 2, snap
