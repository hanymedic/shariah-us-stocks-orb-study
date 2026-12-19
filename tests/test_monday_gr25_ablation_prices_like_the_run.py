"""GR-25: the ablation prices with the run's own functions and reads the one seal at the data root.

The run (monday/replay/engine.py) prices a stop at the first usable recorded bid at or below the stop in
the trigger minute, and on the fill bar only from quotes after the fill (SPEC §8.2, §7.8, §11.4); it
prices the flatten at the bid standing at the flatten bar's close, from the last bar at or before it
(§11.6). The ablation read one bid half a second into the minute, before the fall and before the fill,
and read the flatten's quote at the start of its minute. The seal is one file at the data root,
`<store>/HOLDOUT-SEAL.json` (§11.5); the ablation read it from `--home`, so a seal elsewhere set the
boundary.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import ablation                                         # noqa: E402
from monday.replay import holdout as H                              # noqa: E402
from monday.replay.quote_source import RecordedPath                 # noqa: E402
from test_monday_ablation import (CFG, DAY, all_seven, bars_row, cand, dump_row, flat_bars,   # noqa: E402
                                  shard, write_gz, write_tape)


def _tape(per_minute):
    """{minute: [(seconds, bid, ask, last), ...]} for AAA on DAY, in the run's own shape."""
    per = {m: RecordedPath(sorted([list(e) for e in evs], key=lambda e: e[0]), None)
           for m, evs in per_minute.items()}
    return {DAY: {("AAA", DAY): per}}


def test_a_stop_sells_at_the_first_bid_at_or_below_it_not_the_bid_at_the_start_of_the_minute():
    # the order fills at 100.00 on arrival in minute 30; minute 31 falls through the stop (99.35)
    bars = ([fakes.minute_bar(DAY, "10:00", 100.0, 100.05, 99.95, 100.0, 1000),
             fakes.minute_bar(DAY, "10:01", 100.0, 100.0, 99.0, 99.1, 1000)]
            + flat_bars(DAY, "10:01", px=99.1))
    tape = _tape({30: [(30 * 60 + 2.2, 99.98, 100.0, None), (30 * 60 + 5.0, 99.98, 100.0, None)],
                  31: [(31 * 60 + 0.2, 99.90, 99.92, None),       # before the fall: above the stop
                       (31 * 60 + 30.0, 99.10, 99.12, None)]})    # the first bid at or below it
    t = ablation.run_variant([cand("AAA", "10:00", all_seven())], {DAY: {"AAA": bars}},
                             ablation.CONDITIONS, CFG, tape)[0]
    assert t["rule"] == "stop" and t["at"] == "10:02", t
    assert t["exit"] == pytest.approx(99.10), t
    assert t["fill_source"] == "bid"


def test_on_the_fill_bar_a_quote_from_before_the_fill_is_not_the_stops_bid():
    # the fill bar's low reaches the stop; the only bid under the stop printed before the fill
    bars = [fakes.minute_bar(DAY, "10:00", 100.0, 100.10, 99.30, 100.05, 1000)] + flat_bars(DAY, "10:00")
    tape = _tape({30: [(30 * 60 + 0.2, 99.29, 99.31, None), (30 * 60 + 2.2, 99.98, 100.0, None),
                       (30 * 60 + 5.0, 99.98, 100.0, None)]})
    t = ablation.run_variant([cand("AAA", "10:00", all_seven())], {DAY: {"AAA": bars}},
                             ablation.CONDITIONS, CFG, tape)[0]
    assert t["rule"] == "stop" and t["ambiguous"] is True
    assert t["exit"] == pytest.approx(99.35) and t["fill_source"] == "level", t


def test_the_flatten_sells_at_the_bid_standing_at_the_flatten_bars_close():
    bars = flat_bars(DAY, "10:00")
    flat_i = 379
    tape = _tape({30: [(30 * 60 + 2.2, 99.98, 100.0, None), (30 * 60 + 5.0, 99.98, 100.0, None)],
                  flat_i: [(flat_i * 60 + 0.2, 99.90, 99.92, None),
                           (flat_i * 60 + 58.0, 99.70, 99.72, None)]})
    t = ablation.run_variant([cand("AAA", "10:00", all_seven())], {DAY: {"AAA": bars}},
                             ablation.CONDITIONS, CFG, tape)[0]
    assert t["rule"] == "time" and t["at"] == "15:50"
    assert t["exit"] == pytest.approx(99.70), t


# ------------------------------------------------------------------ the seal at the data root
def _dump(tmp_path):
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_tape(tmp_path, "2025-02-01")


def _seal(where, start):
    where.mkdir(exist_ok=True)
    rules = where / "rules.json"
    rules.write_text('{"frozen": "rules"}')
    H.seal(str(rules), str(where), start)


def _args(tmp_path, *extra):
    return ["--candidates", str(tmp_path), "--bars", str(tmp_path), "--tape", str(tmp_path / "tape"),
            "--dev-days", "1", "--out", str(tmp_path / "a.json"),
            "--report", str(tmp_path / "a.md")] + list(extra)


def test_the_boundary_is_the_data_roots_seal(tmp_path):
    import json
    _dump(tmp_path)
    _seal(tmp_path, "2025-12-12")
    assert ablation.main(_args(tmp_path)) == 0
    assert json.load(open(tmp_path / "a.json"))["inputs"]["holdout_start"] == "2025-12-12"


def test_a_seal_in_home_with_none_at_the_data_root_is_refused(tmp_path, capsys):
    _dump(tmp_path)
    _seal(tmp_path / "home", "2025-12-12")
    assert ablation.main(_args(tmp_path, "--home", str(tmp_path / "home"))) == 2
    assert not (tmp_path / "a.json").exists()


def test_a_home_seal_that_disagrees_with_the_data_root_is_refused(tmp_path, capsys):
    _dump(tmp_path)
    _seal(tmp_path, "2025-12-12")
    _seal(tmp_path / "home", "2026-06-01")
    assert ablation.main(_args(tmp_path, "--home", str(tmp_path / "home"))) == 2
    assert not (tmp_path / "a.json").exists()
    assert "disagrees" in capsys.readouterr().err


def test_an_unsealed_holdout_is_still_refused(tmp_path):
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01"), bars_row("2026-01-05")])
    write_tape(tmp_path, "2025-02-01")
    _seal(tmp_path, "2025-12-12")
    H.unseal(str(tmp_path), H.sha256_of(str(tmp_path / "rules.json")) if hasattr(H, "sha256_of")
             else __import__("hashlib").sha256(open(tmp_path / "rules.json", "rb").read()).hexdigest())
    assert H.is_unsealed(str(tmp_path))
    assert ablation.main(_args(tmp_path)) == 2
    assert not (tmp_path / "a.json").exists()


def test_a_flatten_with_no_bar_of_its_own_is_priced_at_the_last_close_never_at_the_entry():
    # the position fills; the name never prints another bar, so the flatten has no bar of its own
    bars = [fakes.minute_bar(DAY, "10:00", 100.0, 100.45, 99.95, 100.40, 1000)]
    tape = _tape({30: [(30 * 60 + 2.2, 99.98, 100.0, None), (30 * 60 + 5.0, 99.98, 100.0, None)]})
    day_bars = {DAY: {"AAA": [None] * 30 + bars}}
    trades = ablation.run_variant([cand("AAA", "10:00", all_seven())], day_bars,
                                  ablation.CONDITIONS, CFG, tape)
    # the fill bar's close is the last close at or before the flatten: priced there, not at the entry
    assert len(trades) == 1 and trades[0]["rule"] == "time"
    assert trades[0]["fill_source"] == "close-no-bid" and trades[0]["exit"] == pytest.approx(100.40)
