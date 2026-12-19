"""RW (SPEC v11 §0.F, §7.14): a half whose leg was re-protected keeps its entry price, so its exit
is booked at its real P&L.

Live, 15 December 2026, account B: WM's second half (42 shares, bought at about 240.72) closed at
239.15 on a stop, and its closed row carried entry 0.0 and pnl 0.00. B's realised P&L was 66.13
above the broker's equity change, and the day counted a losing trade as flat.

The defect: `_reprotect` writes the legs it posts with `"entry": None`, and `_leg_filled` books
`(fill - entry) * qty` only when the entry is non-zero, so any exit through a re-protected leg was
booked at zero. A's legs come from the entry fill and were not affected.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402
import test_monday_adopt_legs as t                               # noqa: E402


def _runner_lost_its_stop():
    b, cb, log = t.account("B", client=fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.enter("AAA", 100.0, {}, qty=100)
    b.refresh()
    b.reconcile()
    runner = next(r["leg_id"] for r in b.exit_legs if r["half"] == 2)
    entry2 = float(b.entries["AAA"]["halves"][2]["entry"])
    cb.orders[runner]["status"] = "canceled"          # taken by something other than the engine
    cb._release_group(cb.orders[runner])
    b.refresh()
    b.reconcile()                                      # the guard re-protects the runner alone
    new = next(r for r in b.exit_legs if r["half"] == 2)
    assert new["leg_id"] != runner
    return b, cb, log, new, entry2


def test_the_re_protected_leg_carries_the_halfs_entry():
    b, cb, log, new, entry2 = _runner_lost_its_stop()
    assert new.get("entry") and abs(float(new["entry"]) - entry2) < 1e-9, new


def test_a_stop_through_a_re_protected_leg_books_its_loss():
    b, cb, log, new, entry2 = _runner_lost_its_stop()
    order = cb.orders[new["leg_id"]]
    qty = float(order["qty"])
    cb._fill_sell(order, 99.0, qty)
    b.refresh()
    b.reconcile()
    row = next(c for c in b.closed if c.get("half") == 2)
    assert float(row["entry"]) == entry2, row
    assert row["pnl"] == round((99.0 - entry2) * qty, 2) and row["pnl"] < 0, row


def test_a_leg_record_with_no_entry_still_books_from_the_half():
    """The fallback for any other path that writes a leg without its entry: the half knows it."""
    b, cb, log, new, entry2 = _runner_lost_its_stop()
    new["entry"] = None                                # the shape every re-protected leg had before
    order = cb.orders[new["leg_id"]]
    qty = float(order["qty"])
    cb._fill_sell(order, 99.0, qty)
    b.refresh()
    b.reconcile()
    row = next(c for c in b.closed if c.get("half") == 2)
    assert float(row["entry"]) == entry2 and row["pnl"] == round((99.0 - entry2) * qty, 2), row


def test_a_leg_with_no_entry_anywhere_is_flagged_not_booked_as_flat():
    b, cb, log = t.account("B", client=fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    rec = {"symbol": "AAA", "leg_id": "L1", "kind": "stop", "qty": 42, "half": 2, "entry": None}
    b._leg_filled(rec, {"id": "L1", "status": "filled", "filled_avg_price": "99.0", "filled_qty": "42"})
    row = b.closed[-1]
    assert row.get("entry_unknown") is True and row["pnl"] == 0.0, row
    assert "exit_entry_unknown" in log.kinds()
