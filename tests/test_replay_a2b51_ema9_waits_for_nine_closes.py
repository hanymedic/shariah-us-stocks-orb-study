"""A2B-51: the replay waits for nine actual closes before EMA9 exists, as live does.

Live gates EMA9 on `len(closes) >= period` (signals.py), so with eight closes it has none. The replay
seeded the recursion at the first close and emitted a number at the eighth, so condition 3 could pass in the
replay on a minute live would not judge: eight closes 100.0 to 100.8 gave live None and the replay
100.39732736000003.

The spec does not settle the warm-up period. This is the owner's ruling (2026-12-13): the replay waits
for nine ACTUAL closes, a missing minute does not count toward the warm-up, and from the ninth close on both
implementations agree. The replay exists to answer whether live could have entered with the data available
at that moment, and at eight closes the answer is no.
"""
import pytest

from monday import signals as live
from monday.replay import signals as rep

CLOSES = [100.0, 100.2, 100.1, 100.4, 100.3, 100.6, 100.5, 100.8]


def _bars(closes):
    return [{"i": i, "o": c, "h": c, "l": c, "c": c, "v": 1000} for i, c in enumerate(closes)]


def test_eight_closes_have_no_ema9_and_nine_agree_with_live():
    eight = rep.Series(_bars(CLOSES))
    assert eight.at(len(CLOSES) - 1)["ema9"] is None, (
        "the replay emitted an EMA at the eighth close: %r" % (eight.at(len(CLOSES) - 1)["ema9"],))
    assert len(CLOSES) < 9, "live gates EMA9 on len(closes) >= period (signals.py:217)"
    nine = CLOSES + [101.0]
    assert rep.Series(_bars(nine)).at(len(nine) - 1)["ema9"] == pytest.approx(live.ema(nine[-40:], 9),
                                                                              rel=0, abs=0), (
        "the two implementations disagree at the ninth close: %r vs %r"
        % (rep.Series(_bars(nine)).at(len(nine) - 1)["ema9"], live.ema(nine[-40:], 9)))


def test_a_missing_minute_inside_the_window_is_not_counted_as_a_close():
    """Nine PRESENT closes are required: a gap inside the window delays availability rather than filling it."""
    bars = [{"i": 0, "o": CLOSES[0], "h": CLOSES[0], "l": CLOSES[0], "c": CLOSES[0], "v": 1000}, None]
    bars += [{"i": i, "o": c, "h": c, "l": c, "c": c, "v": 1000}
             for i, c in zip(range(2, 9), CLOSES[1:])]          # eight present closes over nine minutes
    series = rep.Series(bars)
    assert len([b for b in bars if b is not None]) == 8
    assert series.at(8)["ema9"] is None, (
        "a minute with no bar was counted toward the warm-up: the replay emitted %r at the ninth MINUTE "
        "with only eight closes" % (series.at(8)["ema9"],))
    # the ninth present close arrives and the value is live's
    bars9 = bars + [{"i": 9, "o": 101.0, "h": 101.0, "l": 101.0, "c": 101.0, "v": 1000}]
    present = [b["c"] for b in bars9 if b is not None]
    assert rep.Series(bars9).at(9)["ema9"] == pytest.approx(live.ema(present[-40:], 9), rel=0, abs=0)
