"""EFM: a partly filled entry writes its `entry_fill_measure` row, once (SPEC v10 §6.8).

§6.8 logs the actual slippage against the NBBO beside the modelled figure on every execution. A full
fill wrote `entry_fill_measure` through `_record_fill`, and an unfilled entry wrote one with
`filled: False`; a partial fill settled by `_settle_partial` wrote none, so the report's slippage
numbers (`report.slippage_record`, read from those rows) left out every partial fill. The settle now
measures the filled quantity at its average price, once per order, whichever path settles it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_monday_p3_partial_entry_fill_reaches_the_fills_log import _entered  # noqa: E402

from monday import report                                         # noqa: E402


def _measures(log, order):
    return [r for n, r in log.rows if n == "decisions.jsonl" and r.get("kind") == "entry_fill_measure"
            and r.get("order_id") == order]


def _assert_one_measure(log, order):
    rows = _measures(log, order)
    assert len(rows) == 1, "entry_fill_measure rows for the partial entry: %r" % rows
    r = rows[0]
    assert r["filled"] is True and float(r["qty"]) == 3.0 and float(r["fill"]) == 100.01, r
    assert r["slippage_actual_bps"] is not None, r
    assert abs(r["slippage_actual_dollars"] - round((100.01 - 100.0) * 3, 4)) < 1e-9, r
    # the report reads it once: one fill in its slippage numbers
    slip = report.slippage_record([x for _, x in log.rows if x.get("kind") == "entry_fill_measure"])
    assert slip["fills"] == 1, slip
    assert slip["actual_mean_bps"] == r["slippage_actual_bps"], slip


def test_a_cancelled_parent_settled_with_an_oco_is_measured_once():
    a, client, log, order = _entered(kill_legs=True)
    client.orders[order]["status"] = "canceled"
    a.reconcile()
    _assert_one_measure(log, order)
    a.reconcile()
    _assert_one_measure(log, order)


def test_a_cancelled_parent_whose_legs_are_live_is_measured():
    a, client, log, order = _entered(kill_legs=False)
    client.orders[order]["status"] = "canceled"
    a.reconcile()
    _assert_one_measure(log, order)


def test_a_working_partial_cancelled_by_reconcile_is_measured():
    a, client, log, order = _entered(kill_legs=True)
    a.reconcile()
    _assert_one_measure(log, order)


def test_a_working_partial_cancelled_at_the_cycle_boundary_is_measured_once():
    a, client, log, order = _entered(kill_legs=True)
    a.cancel_all("cycle_boundary", only=[order])
    _assert_one_measure(log, order)
    a.reconcile()
    _assert_one_measure(log, order)
