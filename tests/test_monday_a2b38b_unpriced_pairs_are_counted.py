"""A2B-38 follow-up: a pair that was never priced must not read as the two paths agreeing.

The third check built the case: a record registered at 100.0, one observed minute whose bid is None,
then force_close_all. Both legs exit at the entry, every fill_source says "the entry (no quote was ever
seen)", and the published record carries difference_b_minus_a 0.0 - a number indistinguishable from the
two paths agreeing, distinguished only by a per-exit label nobody counts. The replay counts its
unresolved exits; the ledger counted nothing.

The fix is counting, not pricing: the exit price is unchanged, and the count is carried on the record and
printed in the report beside the paired ledger's totals.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import report                                        # noqa: E402
from monday.chain import Chain                                   # noqa: E402
from monday.ledger import PairedLedger                           # noqa: E402

TODAY = "2026-12-14"


def unpriced_pair(tmp_path):
    """The third check's case, exactly: no quote was ever seen, then the close."""
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    led = PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", None, 100.0, 100.2, 100.1,
                bar_open=100.0, bar_low=100.0, bar_high=100.0, close=100.0)
    done = led.force_close_all("15:50")
    assert len(done) == 1
    return led, done[0]


def test_the_record_says_how_many_of_its_exits_were_unpriced(tmp_path):
    led, rec = unpriced_pair(tmp_path)
    assert rec["difference_b_minus_a"] == 0.0
    assert rec["unpriced_exits"] == 3, rec["unpriced_exits"]      # A, B's first half, B's second half
    sources = {x["fill_source"] for x in rec["a"]["exits"] + rec["b"]["exits"]}
    assert sources == {"the entry (no quote was ever seen)"}, sources
    assert led.unpriced_pairs == 1, "the ledger's own count"


def test_the_report_prints_the_count_and_calls_it_what_it_is(tmp_path):
    """The count is worth nothing if nothing reads it: assert the line the report writes."""
    home = tmp_path / "home"
    (home / "log").mkdir(parents=True)
    ledger_home = tmp_path / "ledger"
    ledger_home.mkdir()
    led, rec = unpriced_pair(ledger_home)
    with open(home / "log" / "paired.jsonl", "w") as f:
        f.write(json.dumps(rec) + "\n")
    (home / "state.json").write_text(json.dumps({"session_date": TODAY,
                                                 "accounts": {"A": {"equity": 100000.0, "realized": 0.0,
                                                                    "closed": []}}}))
    summary = report.write(str(home))
    assert summary["paired"]["unpriced"]["pairs"] == 1, summary["paired"]
    assert summary["paired"]["unpriced"]["exits"] == 3, summary["paired"]
    text = open(os.path.join(str(home), "reports", "report.md")).read()
    assert "never priced from a quote: 1 pairs, 3 exits" in text, text[-1200:]


def test_a_priced_pair_is_not_counted(tmp_path):
    """The control: a pair that filled and exited on quotes is not an unpriced pair."""
    home = tmp_path / "home2"
    (home / "log").mkdir(parents=True)
    ch = Chain(str(tmp_path / "c2"), ("paired.jsonl",))
    os.makedirs(str(tmp_path / "c2"), exist_ok=True)
    led = PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "15:49", 100.50, 100.50, 100.2, 100.1)
    rec = led.force_close_all("15:50")[0]
    assert rec["unpriced_exits"] == 0, rec
    assert led.unpriced_pairs == 0
    with open(home / "log" / "paired.jsonl", "w") as f:
        f.write(json.dumps(rec) + "\n")
    (home / "state.json").write_text(json.dumps({"session_date": TODAY,
                                                 "accounts": {"A": {"equity": 100000.0, "realized": 0.0,
                                                                    "closed": []}}}))
    summary = report.write(str(home))
    assert summary["paired"]["unpriced"] == {"pairs": 0, "exits": 0,
                                             "note": summary["paired"]["unpriced"]["note"]}
    text = open(os.path.join(str(home), "reports", "report.md")).read()
    assert "never priced from a quote: 0 pairs, 0 exits" in text
