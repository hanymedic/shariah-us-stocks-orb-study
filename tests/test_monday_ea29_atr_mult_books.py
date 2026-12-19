"""EA-29's remaining half, the atr_mult side: the calibrated k reaches the ATR-stop books, and a restart
reapplies it from the stored calibration instead of leaving them without one.

A2B-27 corrected this file. It was written at c8c4b74 to assert that V4 keeps its declared 1.0, on the
reading that only V2's stop is calibrated. SPEC v06 line 281 defines V4 as "all changes together: V1 +
V2 + V3" and line 279 defines V2's change as the stop width k x ATR(14), so V4 inherits k through that
composition; the replay already gives V4 the same k (monday/replay/books.py: BookSpec("V4",
stop_mode="atr") through `stop_for(..., k=k)`), and both documents in this tree say so. The two tests
below keep everything they measured - the k is applied, the log records it, a restart reapplies the
stored value, and the stop is the same width after a restart as on a fresh day - and they now require
V4 to be on that same k rather than excluded from it."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402
from monday.engine import MondayEngine     # noqa: E402


def _v4_mult(eng):
    return eng.books.books["V4"].variant.get("atr_mult")


def _v2_mult(eng):
    return eng.books.books["V2"].variant.get("atr_mult")


def test_the_calibration_sets_every_atr_stop_book_to_the_same_k(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    k = eng.apply_atr_calibration({"k": 2.5, "n": 100}, why="test")
    assert k == 2.5
    assert _v2_mult(eng) == 2.5, _v2_mult(eng)
    assert _v4_mult(eng) == 2.5, (
        "V4 kept %r: SPEC v06 line 281 makes V4 V1+V2+V3, so it takes V2's calibrated k"
        % (_v4_mult(eng),))
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    applied = [r for r in rows if r.get("event") == "atr_mult_applied"]
    assert applied and sorted(applied[-1].get("books") or []) == ["V2", "V4"], applied[-1:]


def test_a_restart_applies_the_stored_calibration_which_the_pre_open_would_have_skipped(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    eng.state["atr_calibration"] = {"k": 3.25, "n": 100}
    # the fresh day: the calibration arrives at the pre-open, which is what a restart skips
    eng.apply_atr_calibration({"k": 3.25, "n": 100}, why="fresh pre-open")
    eng.save_state(eng.clock())
    restarted = MondayEngine(eng.home, cfg=cfg, market=eng.market, clients=eng.clients,
                             clock=lambda: base.at("11:00"))
    restarted.attach_accounts()
    assert restarted.load_state(base.DAY)
    # the pre-open is what used to apply it, and a restart returns early from it
    assert restarted.state.get("preopen_done") is True
    # drive the engine's OWN post-open entry point, the one run_session calls - not the writer
    restarted.on_process_start(base.at("11:00"))
    assert _v2_mult(restarted) == 3.25, _v2_mult(restarted)
    assert _v4_mult(restarted) == _v4_mult(eng) == 3.25, (
        "the restart left V4 on %r while V2 has 3.25" % (_v4_mult(restarted),))
    # and the claim is a STOP WIDTH, not the parameter: the same ask and ATR must give the same stop
    # on the restarted day as on a fresh one
    ask, atr = 100.0, 2.0
    fresh = eng.books.books["V2"]._stop_for(ask, {"atr14": atr})
    after = restarted.books.books["V2"]._stop_for(ask, {"atr14": atr})
    assert after == fresh, (after, fresh)
    # V4's stop is that same width, not the narrower 1.0 x ATR the finding describes
    v4_after = restarted.books.books["V4"]._stop_for(ask, {"atr14": atr})
    assert v4_after == fresh, (v4_after, fresh)
    bare = round(ask - 1.0 * atr)
    assert v4_after != bare, (v4_after, bare)
