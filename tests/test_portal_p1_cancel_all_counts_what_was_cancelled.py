"""P1: the portal's change list says how many orders a cancel-all cancelled, not "None".

`change_text` built the cancel_all sentence from the record's `requested`, which `Account.cancel_all`
writes as None whenever it was asked to cancel every working order (no selection) - the daily stop and
the flatten - so the page read "cancelled None working orders". Since A2B-23 the record carries what
the broker confirmed: `canceled` (and `filled`, `pending_before`, `still_pending`). The sentence reads
that, and names the reason the record gives rather than always "the cycle boundary".
"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_spec = importlib.util.spec_from_file_location("p1_portal_model",
                                               os.path.join(ROOT, "portal", "portal_model.py"))
portal_model = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(portal_model)

from monday import accounts   # noqa: E402


class _Acc:
    """Only what `Account.cancel_all` touches, so the record under test is the real one."""

    def __init__(self, pending, answers):
        self.name = "A"
        self.pending = list(pending)
        self.answers = answers
        self.rows = []

    def cancel(self, oid):
        return self.answers.get(oid)

    def log(self, name, rec):
        self.rows.append((name, rec))

    def _settle_partial(self, p, o):
        return None

    def _measure_fill(self, *a, **k):
        pass

    def _record_fill(self, *a, **k):
        pass


def _record(why, only=None):
    pending = [{"order_id": "o1", "symbol": "AAA", "side": "buy"},
               {"order_id": "o2", "symbol": "BBB", "side": "buy"},
               {"order_id": "o3", "symbol": "CCC", "side": "buy"}]
    acc = _Acc(pending, {"o1": {"status": "canceled"}, "o2": {"status": "canceled"},
                         "o3": {"status": "filled"}})
    accounts.Account.cancel_all(acc, why, only=only)
    return [r for n, r in acc.rows if r.get("kind") == "cancel_all"][-1]


def test_a_cancel_of_everything_reports_the_confirmed_count_not_none():
    rec = _record("daily_stop")
    assert rec["requested"] is None and rec["canceled"] == 2, rec    # the record's own shape
    text, detail = portal_model.change_text(rec)
    assert "None" not in text, text
    assert text.startswith("A cancelled 2 working orders"), text
    assert "1 had filled" in text, text
    assert "cycle boundary" not in text, "a daily-stop cancel was described as the cycle boundary: %s" % text
    assert detail == "daily_stop"


def test_the_cycle_boundary_selection_reads_the_same_field():
    rec = _record("cycle_boundary", only=["o1"])
    assert rec["canceled"] == 1 and rec["requested"] == 1, rec
    text, _ = portal_model.change_text(rec)
    assert text.startswith("A cancelled 1 working order at the cycle boundary"), text


def test_a_record_without_the_count_says_unknown_not_none():
    text, _ = portal_model.change_text({"kind": "cancel_all", "account": "B", "why": "flatten"})
    assert "None" not in text and "an unknown number of" in text, text
