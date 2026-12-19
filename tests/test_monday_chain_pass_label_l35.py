"""L35: a chain figure carries the kind of pass that produced it.

`Chain.report(tail=True)` verifies only the records written since the last checkpoint, returns
`records_in_head_chain: None` because it did not measure that, and returns `total_records` as the day's
cumulative count. All three facts are invisible in the number: a monitor reading `records: 6` cannot
tell whether six records were recomputed or six hundred were, and `null` reads as "nothing in the head
chain". So the pass labels itself, and the label travels with the figure into the heartbeat, the
watchdog document and the portal.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.chain import Chain          # noqa: E402
from monday import watchdog             # noqa: E402


def _chain(tmp_path, n=5):
    os.makedirs(os.path.join(str(tmp_path), "log"), exist_ok=True)
    ch = Chain(os.path.join(str(tmp_path), "log"), ["decisions.jsonl"])
    for i in range(n):
        ch.append("decisions.jsonl", {"kind": "x", "i": i})
    return ch


def test_a_full_pass_says_it_was_full(tmp_path):
    ch = _chain(tmp_path)
    rep = ch.report()
    assert rep["verified"] == "full" and rep["verified_since_checkpoint"] is None
    assert rep["total_records"] == 5 and rep["records_in_head_chain"] == 5


def test_a_tail_pass_says_what_it_verified_and_still_reports_the_day_total(tmp_path):
    ch = _chain(tmp_path)
    ch.report()                                  # the checkpoint a cycle continues from
    for i in range(5, 8):
        ch.append("decisions.jsonl", {"kind": "x", "i": i})
    rep = ch.report(tail=True)
    assert rep["verified"] == "tail"
    assert rep["verified_since_checkpoint"] == 3, "the pass must say how much it actually checked"
    assert rep["total_records"] == 8, "the day's total is cumulative, not the tail's share"
    assert rep["records_in_head_chain"] is None, "a tail pass does not measure it and must not invent it"


def test_the_heartbeat_carries_the_label(tmp_path):
    import test_monday_engine as base
    eng, cfg, symbols = base.build(tmp_path)
    eng.on_minute(base.at("10:00"))
    hb = json.load(open(os.path.join(eng.home, "heartbeat.json")))
    assert hb.get("chain_verified") in ("tail", "full"), hb.get("chain_verified")
    assert "records_verified_now" in hb
    if hb["chain_verified"] == "tail":
        assert isinstance(hb["records_verified_now"], int)


def test_the_watchdog_document_carries_the_label_through(tmp_path):
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    with open(os.path.join(home, "heartbeat.json"), "w") as f:
        json.dump({"at": "2026-12-14 10:00:00 ET", "at_epoch": 0, "pid": os.getpid(),
                   "chain_ok": True, "chain_head": "abc", "records": 8,
                   "chain_verified": "tail", "records_verified_now": 3}, f)
    doc = watchdog.state(home, now=0.0)
    assert doc["chain"]["verified"] == "tail"
    assert doc["chain"]["records_verified_now"] == 3
    assert doc["chain"]["records"] == 8
