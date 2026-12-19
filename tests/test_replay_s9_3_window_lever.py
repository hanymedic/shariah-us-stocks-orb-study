"""SPEC v09 §9.3: the returned group's lever moves the entry window one step, 10 s -> 20 s.

`missed.decide` can make that move, but the replay hardcoded `lifetime = 10.0`, so the lever had no
effect on any replayed order. Live reads `execution.entry_window_sec` (monday/config.json); the
replay now reads the same key from the run's rules, passes it through the session's arguments, logs
it in the run's meta and report, and allows only 10 or 20.

The path built here: the ask jumps over the limit just before the order arrives and comes back to it
15 s later. A 10 s order is cancelled first; a 20 s order is still resting and fills.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402

DAY = "2025-10-02"
DECIDE_I = 20                    # the entry is decided on bar 20's close and rests in minute 21


def _day():
    from monday.replay import synth
    day_bars = synth.make_day(seed=11, symbols=1)
    px = 50.0
    for b in day_bars["SYM00"]:
        o = px
        px = px * 1.0002
        b["o"], b["c"], b["h"], b["l"] = o, px, max(o, px), min(o, px)
        b["v"] = 40000 if 20 <= b["i"] < 24 else 2000
    for b in day_bars["QQQ"]:
        b["o"] = b["c"] = b["h"] = b["l"] = 400.0
    tape = synth.tape_for(day_bars, DAY)
    t0 = (DECIDE_I + 1) * 60.0
    # decision at t0 + 2 s reads ask 50.2205 (limit 50.24); the order arrives at t0 + 2.5 s
    tape[("SYM00", DAY)][DECIDE_I + 1] = synth._Path([
        (t0 + 0.0, 50.2004, 50.2205, None),
        (t0 + 2.3, 50.28, 50.30, None),           # over the limit when the order arrives
        (t0 + 10.0, 50.28, 50.30, None),
        (t0 + 17.5, 50.21, 50.23, None),          # back to the limit 15 s after arrival
        (t0 + 30.0, 50.21, 50.23, None),
    ])
    return day_bars, synth.make_history(days=20, symbols=1), tape


def _entry(**kw):
    from monday.replay import engine as E
    day_bars, history, tape = _day()
    res = E.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")], **kw)
    first = [e for e in res.entries if e["i"] == DECIDE_I]
    assert len(first) == 1, res.entries
    return res, first[0]


def test_at_ten_seconds_the_order_is_cancelled_before_the_ask_returns():
    res, e = _entry()
    assert res.entry_window_s == 10.0
    assert e["limit"] == 50.24 and not e["filled"]
    assert e["returned_within_60s"] is True


def test_at_twenty_seconds_the_order_fills_when_the_ask_returns():
    res, e = _entry(entry_window=20)
    assert res.entry_window_s == 20.0
    assert e["filled"], "the window lever was set to 20 s and the order still rested only 10 s"
    assert e["fill_price"] == 50.23 and e["fill_how"] == "waited"
    assert e["fill_t"] == pytest.approx((DECIDE_I + 1) * 60.0 + 17.5)


def test_only_the_two_steps_are_allowed():
    from monday.replay import engine as E
    day_bars, history, tape = _day()
    with pytest.raises(ValueError):
        E.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                       books=[B.BookSpec("V0")], entry_window=15)


def test_the_run_reads_the_window_from_the_rules_and_passes_it_through(tmp_path):
    from monday.replay import cli
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"execution": {"entry_window_sec": 20}}))
    secs, src = cli.declared_window(str(rules))
    assert secs == 20.0 and "execution.entry_window_sec" in src
    assert cli.declared_window(None)[0] == 10.0
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps({"execution": {}}))
    assert cli.declared_window(str(bare))[0] == 10.0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"execution": {"entry_window_sec": 15}}))
    with pytest.raises(SystemExit):
        cli.declared_window(str(bad))
    # the session's arguments carry it to simulate_day
    store = cli._SyntheticStore(["2025-02-03"])
    day = store.days[0]
    kw = cli._session_kwargs(store, day, store.bars(day), {"tradable": None, "relvol_baseline": {}},
                             None, None, {"rules_path": str(rules)}, None, {}, [B.BookSpec("V0")])
    assert kw["entry_window"] == 20.0


def test_the_live_config_names_the_window_the_replay_reads():
    cfg = json.load(open(os.path.join(ROOT, "monday", "config.json")))
    from monday.replay import engine as E
    assert E.entry_window_s(cfg["execution"]["entry_window_sec"]) in (10.0, 20.0)


def test_the_run_logs_the_window_in_its_meta_and_report(tmp_path):
    from monday.replay import cli
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"execution": {"entry_window_sec": 20}}))
    store = cli._SyntheticStore(["2025-02-03"])
    out = str(tmp_path / "out")
    doc, md = cli.run(store.days, store, out, {"data_source": "synthetic", "synthetic": True,
                                               "rules_path": str(rules)}, quiet=True)
    assert doc["meta"]["entry_window_s"] == 20.0
    assert "execution.entry_window_sec" in doc["meta"]["entry_window_source"]
    assert "rests for at most 20 s" in md
