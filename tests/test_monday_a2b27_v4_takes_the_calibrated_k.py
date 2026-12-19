"""A2B-27: V4's stop width is k x ATR, the same k V2 gets - not the 1.0 it declared.

SPEC v06 line 281 defines V4 as "all changes together: V1 + V2 + V3", and line 279 defines V2's change
as the stop width "k x ATR(14) on 5-minute bars", with k set before 09:30 so that the median stop width
across the pool is 0.65%. V4 inherits k through that composition. c8c4b74 wrote the calibration to V2
only and left V4 at the 1.0 in config.json, on a reading the spec does not support: the two documents in
this tree (docs/BUILD-REPORT-2026-12-12.md, docs/MONDAY-ENGINE.md) and the replay all say V4 takes k -
monday/replay/books.py declares V4 `stop_mode="atr"` and `stop_for(spec, entry, atr, k)` returns
`entry - k * atr` for it. The live books were the only place V4 kept 1.0.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.engine import MondayEngine                           # noqa: E402

K = 0.42          # a k no book would ever declare, so a 1.0 cannot be mistaken for the calibrated one


@pytest.fixture()
def engine(tmp_path):
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    eng = MondayEngine(str(tmp_path), cfg=cfg, clients={"A": fakes.FakeAccountClient("A"),
                                                        "B": fakes.FakeAccountClient("B")})
    return eng


def test_v4_takes_the_calibrated_k_like_v2(engine):
    engine.apply_atr_calibration({"k": K, "source": "test"}, why="test")
    v2 = engine.books.books["V2"].variant
    v4 = engine.books.books["V4"].variant
    assert float(v2["atr_mult"]) == pytest.approx(K), v2.get("atr_mult")
    assert float(v4["atr_mult"]) == pytest.approx(K), (
        "V4 kept %r: the spec defines V4 as V1 + V2 + V3, so it inherits V2's calibrated stop width"
        % (v4.get("atr_mult"),))
    assert v4.get("atr_mult_source") == "calibrated", v4.get("atr_mult_source")


def test_v4s_stop_price_is_k_times_the_atr(engine):
    engine.apply_atr_calibration({"k": K, "source": "test"}, why="test")
    book = engine.books.books["V4"]
    stop = book._stop_for(100.0, {"atr14": 1.0})
    assert stop == 100 - K, "V4's stop is %r: that is not k x ATR" % (stop,)


def test_a_book_with_no_k_yet_takes_no_entries(engine):
    """The guard that makes the calibration load-bearing rather than decorative, on V4 too."""
    book = engine.books.books["V4"]
    assert book.variant.get("atr_mult") in (None, 0, 0.0), book.variant.get("atr_mult")
