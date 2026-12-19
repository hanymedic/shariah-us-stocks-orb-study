"""EA-4: a process that reaches the confirmation minute first confirms without flattening.

The loop tested `hhmm >= confirm_by and not confirmed` BEFORE `hhmm >= flat_by and not closed`, and
the confirm branch ends in `break`. A restart at or after 15:52 therefore wrote the confirmation, the
failure and `session_end`, and exited 0 without ever calling `close()` - positions held overnight with
a record saying the day had been checked.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import engine as engine_mod                          # noqa: E402


def _records(home, name, kind=None):
    path = os.path.join(home, "log", name)
    out = []
    if not os.path.exists(path):
        return out
    for line in open(path):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        if kind is None or r.get("kind") == kind:
            out.append(r)
    return out


def test_a_session_started_after_the_confirmation_still_flattens_first(tmp_path):
    """The order is the claim: close_1550 must exist, and before close_confirmed."""
    import test_monday_gr7_session_end as gr7

    home = str(tmp_path)
    cfg = gr7.home_config(tmp_path)
    clients = gr7.brokers()
    fakes.clear_day(home, gr7.DAY1)
    # the process starts at 15:51, so the first cycle it sees is past both deadlines
    res, eng, clock = gr7.session(home, cfg, clients, gr7.DAY1, start="15:51")
    assert res is not None
    kinds = [r.get("kind") for r in _records(home, "decisions.jsonl")]
    assert "close_1550" in kinds, "the confirmation ran without a flatten"
    assert kinds.index("close_1550") < kinds.index("close_confirmed"), kinds
