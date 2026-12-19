"""EA-16: the 09:30:30 readiness check's trade is tagged and kept out of A's numbers.

The check buys and sells one share of AAPL in account A every weekday. That trade is the write-path
proof, not a trade the strategy made: A's equity, P&L, costs and trade count must not carry it, and the
exclusion has to be a property a test asserts - a tag nothing filters is worse than no tag.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import monday_fakes as fakes                 # noqa: E402
from monday.accounts import Account, READINESS_TAG   # noqa: E402
from monday import report                    # noqa: E402

CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}


def _account(rows):
    client = fakes.FakeAccountClient("A", prices={"AAPL": (100.0, 100.02)}, fill_mode="immediate")
    return Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r))), client


def test_the_checks_trade_is_tagged_and_a_strategy_trade_is_not():
    rows = []
    a, client = _account(rows)
    assert a.enter("AAPL", 100.02, {"rank": 1, "cond": {}}, qty=1, tag=READINESS_TAG)["ok"] is not False
    posted = [p for p in client.posted if p.get("symbol") == "AAPL"]
    assert posted and posted[0]["client_order_id"].startswith(READINESS_TAG), posted[0].get("client_order_id")
    # the position is held, then sold: the closed record carries the flag
    a.client.positions = [{"symbol": "AAPL", "qty": "1", "avg_entry_price": "100.0",
                           "market_value": "100.0"}]
    a.refresh()
    a.exit_position("AAPL", "flat", "time", qty=1)
    closed = [c for c in a.closed if c.get("symbol") == "AAPL"]
    assert closed and closed[0].get("readiness_check") is True, closed
    # the account's own realized figure excludes it, and the excluded part is reported separately. The
    # check's own P&L must be non-zero here or this assertion would hold for a figure that never moved.
    pnl = float(closed[0]["pnl"])
    assert pnl != 0.0, closed[0]
    st = a.state()
    assert st["realized"] == round(a.realized - pnl, 2) != round(a.realized, 2), st
    assert st["realized_readiness_check"] == round(pnl, 2), st


def test_the_report_drops_the_checks_trade_from_the_trade_count(tmp_path):
    home = tmp_path
    (home / "log").mkdir()
    (home / "state.json").write_text(json.dumps({"accounts": {"A": {
        "equity": 100000.0, "realized": 12.0, "closed": [
            {"symbol": "AAPL", "qty": 1, "entry": 100.0, "exit": 101.0, "pnl": 1.0, "rule": "time",
             "readiness_check": True},
            {"symbol": "MSFT", "qty": 10, "entry": 100.0, "exit": 102.0, "pnl": 20.0,
             "rule": "target"}]}}}))
    tagged = report.build(str(home))["accounts"]["A"]
    assert tagged["trades"] == 1, tagged["trades"]
    assert [e["symbol"] for e in tagged["exits"]] == ["MSFT"], tagged["exits"]
    assert tagged["avg_win"] == 20.0 and tagged["avg_loss"] is None, tagged

    # the same state with the flag off: the check's trade comes back into every one of those figures, so
    # the numbers above are the filter's doing and not the fixture's shape
    st = json.loads((home / "state.json").read_text())
    for c in st["accounts"]["A"]["closed"]:
        c.pop("readiness_check", None)
    (home / "state.json").write_text(json.dumps(st))
    untagged = report.build(str(home))["accounts"]["A"]
    assert untagged["trades"] == 2, untagged["trades"]
    assert [e["symbol"] for e in untagged["exits"]] == ["AAPL", "MSFT"], untagged["exits"]
    assert untagged["avg_win"] == 10.5, untagged


# ---------------------------------------------------------------- the third close path
def _settled_oco(a, client, sym, qty):
    """Enter, let the parent fill in part, and settle the OCO the engine posts for the fill.

    This is the same shape tests/test_monday_gr9_oco_exit.py uses: the entry's stop and target are
    live orders at the broker, and the engine watches them as `exit_legs`. Returns the OCO order id.
    """
    order = a.pending[0]["order_id"]
    client.fill_partial(order, qty, 100.01, kill_legs=True)
    client.orders[order]["status"] = "canceled"
    a.reconcile()
    return a.pending[-1]["order_id"]


def test_a_readiness_position_closed_by_a_broker_leg_moves_nothing(tmp_path):
    """EA-16, the path the first commit missed: `_leg_filled`.

    A stop or target that fills at the broker closes the position through `_leg_filled`, which wrote
    no `readiness_check` key at all - so a readiness-check position that exited there counted in A's
    realized and stayed in the report's closed list, because `not c.get("readiness_check")` is True
    for a record that never had the key. The test drives the real path (`reconcile` ->
    `_check_exit_legs` -> `_leg_filled`), not `_leg_filled` directly, and reads the row the code wrote.
    """
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAPL": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)))
    assert a.enter("AAPL", 100.02, {"rank": 1, "cond": {}}, qty=1, tag=READINESS_TAG)["ok"] is not False
    oco = _settled_oco(a, client, "AAPL", 1)
    assert a.closed == [], "the entry settled as a close, so nothing here is testing an exit"

    client.fill_leg(oco, "limit", 101.3)          # the OCO's take-profit leg
    a.reconcile()

    leg_rows = [r for n, r in rows if r.get("kind") == "exit_leg_filled"]
    assert leg_rows, "the broker leg fill did not go through _leg_filled: %r" % (rows,)
    closed = [c for c in a.closed if c.get("symbol") == "AAPL"]
    assert closed and closed[-1].get("readiness_check") is True, closed
    pnl = float(closed[-1]["pnl"])
    assert pnl != 0.0, closed[-1]
    st = a.state()
    assert st["realized"] == round(a.realized - pnl, 2) != round(a.realized, 2), st
    assert st["realized_readiness_check"] == round(pnl, 2), st

    # and the report, fed the state the account actually holds, does not carry the trade
    home = tmp_path
    (home / "log").mkdir()
    (home / "state.json").write_text(json.dumps({"accounts": {"A": st}}))
    a_row = report.build(str(home))["accounts"]["A"]
    assert a_row["trades"] == 0, a_row["trades"]
    assert a_row["exits"] == [], a_row["exits"]
    assert a_row["realized"] == 0.0, a_row["realized"]
