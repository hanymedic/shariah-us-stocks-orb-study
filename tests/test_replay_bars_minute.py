"""A bar's session minute comes from its own timestamp, never from its position (CL-5)."""
import gzip
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import bars as B          # noqa: E402
from monday.replay import signals as sig     # noqa: E402

REAL = "/downloads/2024-12-09.json-d046a4ae.gz"


def _real():
    if not os.path.exists(REAL):
        pytest.skip("the real bars file is not on this box")
    with gzip.open(REAL, "rt") as f:
        return json.load(f)


def test_the_session_minute_is_the_bars_own_timestamp():
    """The formula as the code computes it:

        i = round(((hour * 3600 + minute * 60 + second) of t in America/New_York - 09:30) / 60)

    There is no -1: the pull stamps a bar at the START of its minute, so the 09:30 bar is minute 0
    and not -1, and the 15:59 bar is 389.
    """
    assert B.session_minute("2024-12-09T14:30:00Z") == 0        # 09:30 EST
    assert B.session_minute("2024-12-09T14:31:00Z") == 1
    assert B.session_minute("2024-12-09T20:59:00Z") == 389      # 15:59 EST, the last bar
    assert B.session_minute("2022-06-14T13:30:00Z") == 0        # 09:30 EDT
    assert B.session_minute("2022-06-14T19:59:00Z") == 389      # 15:59 EDT
    # a half day closes at 13:00, so its last bar is 12:59 and its minute is 209
    assert B.session_minute("2024-11-29T17:59:00Z") == 209      # 12:59 EST
    assert B.session_minute("2024-11-29T18:00:00Z") == 210      # 13:00, past the last bar
    assert B.session_minute("2024-12-09T14:31:00.123456789Z") == 1


def test_a_real_day_is_indexed_by_the_clock_not_by_position():
    """142 of 190 symbols on this file have a gap; the loader used to shift every bar after it."""
    raw = _real()
    day = B.normalise_day(raw, day="2024-12-09")
    shifted = 0
    for sym, rows in raw.items():
        minutes = [B.session_minute(b["t"]) for b in rows]
        if minutes != list(range(len(rows))):
            shifted += 1
        for i, bar in enumerate(day[sym]):
            if bar is not None:
                assert B.session_minute(bar["t"]) == i, (sym, i, bar["t"])
        assert sum(1 for b in day[sym] if b is not None) == len(rows)
    # the file is the repro: most symbols have a gap, so most were shifted before this fix
    assert shifted > 100, shifted


def test_a_name_with_a_hole_keeps_its_later_bars_at_their_own_minutes():
    raw = _real()
    rows = raw["TPL"]
    placed = B.normalise_day({"TPL": rows}, day="2024-12-09")["TPL"]
    assert rows[0]["t"] == "2024-12-09T14:30:00Z" and rows[1]["t"] == "2024-12-09T14:37:00Z"
    assert placed[1] is None and placed[6] is None
    assert placed[7] is not None and placed[7]["t"] == rows[1]["t"]


def test_a_bar_whose_timestamp_and_index_disagree_is_refused():
    with pytest.raises(B.UnindexedBar):
        B.normalise([{"i": 0, "t": "2024-12-09T14:30:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
                     {"i": 5, "t": "2024-12-09T14:31:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
                    "2024-12-09")


def test_a_bar_with_neither_a_timestamp_nor_an_index_is_refused():
    with pytest.raises(B.UnindexedBar):
        B.normalise([{"o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "2024-12-09")


def test_a_fixture_row_with_an_explicit_index_is_still_accepted():
    rows = [{"i": 3, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]
    assert B.normalise(rows, "2025-01-02")[0]["i"] == 3


def test_the_opening_range_reads_minutes_zero_to_four_not_the_first_five_bars():
    """A name with no bar at minute 1 must not take minute 2's high into its opening range."""
    rows = [{"i": i, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 100} for i in range(10)]
    rows[5]["h"] = 99.0            # minute 5 is outside the opening range
    day = B.minute_index(B.normalise(rows), 20)
    assert sig.Series(day).orh == 10.0
    rows[1] = None
    day = B.minute_index(B.normalise(rows), 20)
    assert sig.Series(day).orh == 10.0


def test_a_mid_session_halt_leaves_the_halted_minutes_absent():
    """A halt is missing minutes, not a shorter day: the bars after it keep their own minutes."""
    rows = [{"t": "2024-12-09T%02d:%02d:00Z" % (14 + (30 + m) // 60, (30 + m) % 60),
             "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 100}
            for m in range(390) if not (100 <= m <= 109)]
    day = B.minute_index(B.normalise(rows, "2024-12-09"), 390)
    assert day[99] is not None and day[100] is None and day[109] is None
    assert day[110] is not None and day[110]["i"] == 110
    assert day[110]["t"] == rows[100]["t"]        # the first bar after the halt, at its minute


def test_a_name_whose_first_bar_is_after_0930_has_no_opening_range_from_its_first_bars():
    """CL-5: a missing minute is an absence. A name with no 09:30 bar starts at its own minute, and
    a name with no bar at all in 09:30-09:34 has no range and does not trade."""
    late = [{"t": "2024-12-09T%02d:%02d:00Z" % (14 + (30 + m) // 60, (30 + m) % 60),
             "o": 10.0, "h": 10.5, "l": 9.9, "c": 10.2, "v": 100} for m in range(7, 20)]
    day = B.minute_index(B.normalise(late, "2024-12-09"), 390)
    assert [day[i] for i in range(7)] == [None] * 7
    assert day[7] is not None and day[7]["i"] == 7
    assert sig.Series(day).orh is None            # no bar in 09:30-09:34, so no range
    one = [{"t": "2024-12-09T14:34:00Z", "o": 10.0, "h": 10.7, "l": 9.9, "c": 10.2, "v": 100}]
    day = B.minute_index(B.normalise(one, "2024-12-09"), 390)
    assert sig.Series(day).orh == pytest.approx(10.7)


def test_the_live_five_minute_bars_keeps_a_finished_sparse_bucket_and_the_one_in_progress():
    """The facts C1 is about, recorded as they are today, before any change.

    C1 asks for a finished sparse bucket to be KEPT and a bucket still in progress at the decision
    minute to be EXCLUDED. The live helper keeps both.
    """
    from monday import signals as live
    bars = [{"t": "2024-12-09T14:%02d:00Z" % m, "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 10}
            for m in (30, 31, 32, 36, 37)]
    fives = live.five_minute_bars(bars)
    assert [f["t"] for f in fives] == ["2024-12-09T09:30:00-05:00",
                                      "2024-12-09T09:35:00-05:00"]
    assert len(fives) == 2                        # the sparse 09:30 bucket and the 09:35 one
    bars.append({"t": "2024-12-09T14:41:00Z", "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 10})
    assert len(live.five_minute_bars(bars)) == 3   # the last bucket is still in progress and kept


def test_C1_is_closed_by_one_implementation_so_the_two_trees_cannot_disagree():
    """C1: a finished sparse bucket is KEPT and a bucket in progress at the decision is EXCLUDED.

    The replay used to drop any bucket with fewer than five bars while the live helper kept it, so
    the same ATR meant two different things in the two trees. Both now call
    monday.signals.five_minute_buckets, and this is the case they used to split on.
    """
    from monday import signals as live
    stamped = [{"t": "2024-12-09T14:%02d:00Z" % m, "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 10}
               for m in (30, 31, 32, 36, 37)]
    bars = [{"i": i, "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 10} for i in (0, 1, 2, 6, 7)]
    day = B.minute_index(B.normalise(bars), 390)
    assert [f["i"] for f in sig.five_minute_bars(day)] == [0, 1]     # the sparse bucket is kept
    assert [f["i"] for f in live.five_minute_bars(stamped)] == [0, 1]
    assert [f["bars"] for f in live.five_minute_bars(stamped)] == [3, 2]
    # a decision inside the second bucket excludes it, in both trees
    assert [f["i"] for f in live.five_minute_bars(stamped, now=7)] == [0]
    assert [f["i"] for f in sig.five_minute_bars(day, now=7)] == [0]
    assert [f["i"] for f in live.five_minute_bars(stamped, now=9)] == [0, 1]   # 09:35-09:39 done


def test_the_stop_atr_is_the_rolling_atr_at_the_decision_not_a_per_day_constant():
    """§8: the 14 most recent COMPLETED five-minute buckets at the decision moment."""
    from monday import signals as live
    today = [{"i": i, "o": 10.0, "h": 10.5, "l": 9.5, "c": 10.0, "v": 100} for i in range(40)]
    today[7] = None                                  # a hole inside a finished bucket
    prior = [("2025-01-%02d" % d, [{"i": i, "o": 10.0, "h": 10.01, "l": 9.99, "c": 10.0,
                                    "v": 100} for i in range(390)]) for d in range(1, 15)]
    at_20 = live.atr_at_decision(today, prior, 20)
    at_39 = live.atr_at_decision(today, prior, 39)
    assert at_20 and at_39
    assert len(live.five_minute_bars(today, now=39)) == 8
    assert len(live.five_minute_bars(today, now=34)) == 7
    assert all(b["bars"] in (4, 5) for b in live.five_minute_bars(today, now=39))
    early = live.atr_at_decision(today, prior, 2)     # no finished bucket yet: reaches back
    assert early is not None
