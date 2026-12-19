"""One minute is one bar, whatever shape its timestamp arrived in, 2026-12-14.

The tape writes `2026-12-14T14:30:00.000Z` and the REST backfill writes `2026-12-14T14:30:00Z`, and
`LiveMarket.load` deduplicated on the raw string. After a restart the market held both copies of any
minute the two sources both covered, and VWAP (condition 3) and EMA9 (condition 4) counted that
minute's volume and its close twice. The minute is the instant, not the spelling.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from monday import signals                                          # noqa: E402
from monday.marketdata import LiveMarket                            # noqa: E402

TAPE = "2026-12-14T14:30:00.000Z"       # what the stream writes
REST = "2026-12-14T14:30:00Z"           # what the backfill writes, same minute


def _bar(t, c=100.2, v=1000):
    return {"t": t, "o": 100.0, "h": 100.5, "l": 99.5, "c": c, "v": v}


def _market(*loads):
    m = LiveMarket(["S001"])
    for rows in loads:
        m.load({"S001": rows}, {})
    return m


def test_the_same_minute_in_two_shapes_is_one_bar():
    m = _market([_bar(TAPE)], [_bar(REST, c=99.9)])
    bars = m.bars_for("S001")
    assert len(bars) == 1, "the same minute landed twice: %r" % [b["t"] for b in bars]
    assert bars[0]["c"] == 100.2, "the backfill's copy won over the tape's, and the tape is what traded"


def test_vwap_and_ema9_are_the_values_of_the_single_bar_list():
    one = _market([_bar(TAPE)]).bars_for("S001")
    two = _market([_bar(TAPE)], [_bar(REST, c=99.9, v=5000)]).bars_for("S001")
    assert signals.session_vwap(two) == signals.session_vwap(one)
    assert signals.ema([b["c"] for b in two], 9) == signals.ema([b["c"] for b in one], 9)


def test_a_mixed_shape_list_is_still_in_time_order():
    m = _market([_bar("2026-12-14T14:32:00Z", c=102.0)],
                [_bar("2026-12-14T14:30:00.000Z", c=100.0), _bar("2026-12-14T14:31:00Z", c=101.0),
                 _bar("2026-12-14T14:32:00.000Z", c=102.0)])
    assert [b["c"] for b in m.bars_for("S001")] == [100.0, 101.0, 102.0]


def test_a_backfill_still_installs_minutes_the_tape_never_saw():
    m = _market([_bar("2026-12-14T14:31:00.000Z", c=101.0)],
                [_bar("2026-12-14T14:30:00Z", c=100.0), _bar("2026-12-14T14:31:00Z", c=999.0)])
    assert [b["c"] for b in m.bars_for("S001")] == [100.0, 101.0], (
        "the backfill dropped a minute it was the only source for, or overwrote the tape's")
