"""L4: the in-play set is declared at 09:35, not built empty at 09:25 and frozen for the session.

The set is the top twenty names by relative volume over the first five minutes. It was built on the
first call, which is the 09:25 cycle - before a single bar of the day exists. Every name's first-five
minute volume was zero, so the ranking was a tie broken by symbol name, and because the ranking is
computed once it stayed that set for the rest of the session: V1 and V4 traded whatever the
alphabetical tie-break had produced, not the stocks in play.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from test_monday_engine import build, at, DAY                    # noqa: E402


def preopen_rows(eng):
    return [json.loads(x) for x in open(os.path.join(eng.log_dir, "preopen.jsonl"))]


def test_nothing_is_in_play_before_the_five_minute_window_exists(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["open5_history"] = {s: {"mean_open5_volume": 1000.0, "sessions": 14} for s in symbols}
    eng.on_minute(at("09:25"))                      # the first cycle of the session: no bars yet
    declared = [r for r in preopen_rows(eng) if r.get("kind") == "inplay_declared"]
    assert declared == [], "the set was declared before a bar of the day existed"
    assert eng._inplay_fn(at("09:25"))("S001") is False


def test_a_0935_cycle_with_no_bar_of_the_window_defers_instead_of_declaring_an_empty_set(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["open5_history"] = {s: {"mean_open5_volume": 1000.0, "sessions": 14} for s in symbols}
    eng.on_minute(at("09:36"))                      # past 09:35, and the feed has delivered nothing
    declared = [r for r in preopen_rows(eng) if r.get("kind") == "inplay_declared"]
    assert declared == [], "an empty set was declared and frozen for the session"
    assert eng._inplay_fn(at("09:36"))("S001") is False
    assert eng.state.get("inplay_deferred"), "the deferral was not recorded"


def test_the_set_is_declared_at_0935_from_the_real_ratios(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    names = ["S%03d" % n for n in range(1, 41)]
    eng.state["open5_history"] = {s: {"mean_open5_volume": 1000.0, "sessions": 14} for s in names}
    eng.on_minute(at("09:25"))                      # would have frozen an empty set before the fix
    # the first five minutes, each name trading a different volume: S040 is the busiest
    bars = {}
    for i, sym in enumerate(names):
        bars[sym] = fakes.rising_bars(DAY, start="09:30", n=5, vol=100.0 * (i + 1), last_vol=100.0 * (i + 1))
    eng.market.load(bars, {s: (99.9, 100.0, at("09:36")) for s in names}, minute=at("09:36"))
    eng.on_minute(at("09:36"))
    fn = eng._inplay_fn(at("09:36"))
    inside = [s for s in names if fn(s)]
    assert len(inside) == 20, inside
    assert "S040" in inside and "S001" not in inside, inside
    declared = [r for r in preopen_rows(eng) if r.get("kind") == "inplay_declared"]
    assert len(declared) == 1, "the set must be declared exactly once"
    assert declared[0]["pool_with_ratio"] == 40
    assert declared[0]["ranked"][0]["symbol"] == "S040"
