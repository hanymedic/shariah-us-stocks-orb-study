"""The 15:52 confirmation: broker flatness, the ledger, and an alert that is superseded, not erased.

Observed on 2026-12-14: the close sold every position at the broker, but the engine's own `pending`
still listed the sells it had sent, so the 15:52 confirmation failed on its own bookkeeping. The
scheduled 15:55 run reconciled the fills and the 15:57 run confirmed zero positions and zero pending -
and `alert_1552.json` from the failed run was still there, because nothing superseded it.

What must NOT happen, and did in the first draft: dropping those pending entries because the broker
looked flat. A pending order the broker no longer lists may have FILLED, and dropping it loses the
trade from the books. The book is reconciled from the broker's answer for each order id, never from a
snapshot of the account.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_monday_engine as base          # noqa: E402


def rows(eng, name="decisions.jsonl"):
    path = os.path.join(eng.log_dir, name)
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except FileNotFoundError:
        return []
    return out


def kinds(eng, name="decisions.jsonl"):
    return [r.get("kind") for r in rows(eng, name)]


def test_a_filled_order_in_the_book_is_booked_not_dropped(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.refresh()
    buy = [p for p in a.pending if p.get("side") == "buy"][0]
    a.client.orders[buy["order_id"]]["status"] = "filled"
    a.client.orders[buy["order_id"]]["filled_qty"] = "10"
    a.client.orders[buy["order_id"]]["filled_avg_price"] = "100.00"
    for o in a.client.orders.values():
        if o.get("parent_id") == buy["order_id"]:
            o["status"] = "canceled"        # the bracket's legs went with it
    a.client.positions = []
    a.refresh()
    assert a.pending, "the fixture has no pending order"

    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmed", rec
    assert rec["broker_flat"]["A"] is True and rec["ledger_clean"]["A"] is True, rec
    assert not a.pending, "the booked order stayed in the book"
    fills = [r for r in rows(eng, "fills.jsonl") if r.get("order_id") == buy["order_id"]]
    assert fills, "the fill was lost: nothing was written to fills.jsonl"
    assert a.entries.get("S001"), "the entry the fill created was not booked"


def test_an_order_the_broker_cannot_answer_for_stays_pending_and_fails(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.pending = [{"order_id": "ghost-1", "symbol": "S001", "side": "sell", "qty": 10}]
    a.positions = []
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    assert rec["broker_flat"]["A"] is True
    assert rec["ledger_clean"]["A"] is False
    assert any(p.get("class") == "unresolved_ledger_orders" for p in rec["problems"]), rec["problems"]
    assert [p.get("order_id") for p in a.pending] == ["ghost-1"], "the unresolved order was dropped"


def test_a_live_broker_order_is_unresolved_and_not_flat(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = []
    a.refresh()
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    assert rec["broker_flat"]["A"] is False
    assert any(p.get("class") == "unresolved_broker_orders" for p in rec["problems"]), rec["problems"]


def test_an_unreadable_account_mutates_nothing_in_the_other(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a, b = eng.accounts["A"], eng.accounts["B"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.refresh()
    buy = [p for p in a.pending if p.get("side") == "buy"][0]
    a.client.orders[buy["order_id"]]["status"] = "filled"
    a.client.orders[buy["order_id"]]["filled_qty"] = "10"
    a.client.orders[buy["order_id"]]["filled_avg_price"] = "100.00"
    for o in a.client.orders.values():
        if o.get("parent_id") == buy["order_id"]:
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    before = [p.get("order_id") for p in a.pending]
    b.client.fail = {"positions"}

    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    assert rec["reads_complete"] is False
    assert [p.get("order_id") for p in a.pending] == before, \
        "A's book was changed on a confirmation that failed for B"
    assert not [r for r in rows(eng, "fills.jsonl") if r.get("order_id") == buy["order_id"]], \
        "A's fill was booked on a confirmation that failed for B"


def test_an_unreadable_account_is_not_flat(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    eng.accounts["A"].client.fail = {"positions"}
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    assert any(p.get("error") == "positions_unreadable" for p in rec["problems"]), rec["problems"]


def test_the_observed_sequence_supersedes_the_alert_and_keeps_it(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()

    rec1 = eng.confirm(base.at("15:52"))
    assert rec1["kind"] == "close_confirmation_failed", rec1
    alert = os.path.join(eng.home, "alert_1552.json")
    assert os.path.exists(alert), "the failed confirmation wrote no alert"
    original = open(alert, "rb").read()
    alert_ts = rec1.get("ts")

    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()

    rec2 = eng.confirm(base.at("15:57"))
    assert rec2["kind"] == "close_confirmed", rec2
    assert rec2["verified_flat"] is True
    sup = [r for r in rows(eng) if r.get("kind") == "close_confirmation_supersedes"]
    assert sup, kinds(eng)
    assert sup[-1]["supersedes"] == "alert_1552.json"
    assert sup[-1]["superseded_alert_ts"] == alert_ts, sup[-1]
    assert sup[-1]["session_date"] == rec2["session_date"], sup[-1]
    assert os.path.exists(os.path.join(eng.home, "alert_1552.superseded.json"))
    assert open(alert, "rb").read() == original, "the audit record of the failure was altered"


def test_a_later_failure_is_not_silenced_by_an_earlier_supersession(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))
    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    eng.confirm(base.at("15:57"))
    a.pending = [{"order_id": "ghost-2", "symbol": "S001", "side": "sell", "qty": 10}]
    rec3 = eng.confirm(base.at("15:58"))
    assert rec3["kind"] == "close_confirmation_failed", rec3
    alert = json.load(open(os.path.join(eng.home, "alert_1552.json")))
    assert alert.get("ts") == rec3.get("ts"), "the alert on disk is not the newest failure"
    # a new failure removes the sidecar, so no stamp arithmetic can silence it
    assert not os.path.exists(os.path.join(eng.home, "alert_1552.superseded.json")), \
        "the old supersession survived a new failure"
    assert _watchdog_reasons(eng.home), "a live failure was silenced by an older pass"


# ------------------------------------------------- the watchdog must read the supersession
def _watchdog_reasons(home):
    from monday import watchdog as wd
    doc = wd.state(home, unit="unit-that-is-not-running", now=None)
    return [r for r in doc.get("verdict_reasons") or [] if r.startswith("alert_file:")]


def test_the_watchdog_stops_reporting_a_superseded_alert(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))
    assert _watchdog_reasons(eng.home), "the failed confirmation is not visible to the watchdog"
    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    eng.confirm(base.at("15:57"))
    assert _watchdog_reasons(eng.home) == [], \
        "the watchdog still reports a cleared alert: %r" % (_watchdog_reasons(eng.home),)


def test_a_cross_session_run_writes_no_sidecar(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.state["session_date"] = "2026-12-14"
    eng.confirm(base.at("15:52"))
    assert os.path.exists(os.path.join(eng.home, "alert_1552.json"))
    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    eng.state["session_date"] = "2026-12-15"
    rec = eng.confirm(base.at("15:57"))
    assert rec["kind"] == "close_confirmed", rec
    assert not os.path.exists(os.path.join(eng.home, "alert_1552.superseded.json")), \
        "a sidecar was written for another session's alert"
    assert "close_confirmation_cross_session" in kinds(eng), kinds(eng)
    assert _watchdog_reasons(eng.home), "the earlier session's alert was silenced from a later session"


def test_a_sidecar_that_names_another_alert_leaves_this_one_in_force(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))
    alert = json.load(open(os.path.join(eng.home, "alert_1552.json")))
    from monday.watchdog import _alert_cleared
    stale = {"kind": "close_confirmation_supersedes", "verified_flat": True,
             "superseded_alert_ts": "2026-12-14 15:20:00 ET",
             "superseded_session_date": alert.get("session_date")}
    assert _alert_cleared(eng.home, alert) is False
    with open(os.path.join(eng.home, "alert_1552.superseded.json"), "w") as f:
        json.dump(stale, f)
    assert _watchdog_reasons(eng.home), "a stale sidecar silenced a newer alert"
    stale["superseded_alert_ts"] = alert.get("ts")
    with open(os.path.join(eng.home, "alert_1552.superseded.json"), "w") as f:
        json.dump(stale, f)
    assert _watchdog_reasons(eng.home) == [], "the matching sidecar did not clear the alert"


def test_a_confirmation_never_posts_a_cover(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    for o in a.client.orders.values():
        if o.get("parent_id"):
            o["status"] = "canceled"
    a.exit_legs = []
    a.refresh()
    before = len(a.client.orders)
    eng.confirm(base.at("15:52"))
    assert len(a.client.orders) == before, "the confirmation posted an order"
    assert "reprotect_suppressed_confirmation" in kinds(eng), kinds(eng)


def test_a_failed_read_by_order_id_fails_the_confirmation(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.pending = [{"order_id": "unreadable-1", "symbol": "S001", "side": "sell", "qty": 10}]
    a.positions = []
    real_get = a.client.get

    def get(path, params=None, data=False):
        if path.startswith("/v2/orders/"):
            return 500, {"error": "boom"}
        return real_get(path, params, data)

    a.client.get = get
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    assert any(p.get("class") == "unresolved_ledger_orders" for p in rec["problems"]), rec["problems"]
    assert [p.get("order_id") for p in a.pending] == ["unreadable-1"]


# ------------------------------------------------- v4: the settle path, the same second, and exposure
def test_a_partial_fill_settle_posts_nothing_during_a_confirmation(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.refresh()
    buy = [p for p in a.pending if p.get("side") == "buy"][0]
    order = a.client.orders[buy["order_id"]]
    order["status"] = "partially_filled"
    order["filled_qty"] = "4"
    order["filled_avg_price"] = "100.00"
    for o in a.client.orders.values():
        if o.get("parent_id") == buy["order_id"]:
            o["status"] = "canceled"
    a.client.positions = [{"symbol": "S001", "qty": "4", "avg_entry_price": "100.0"}]
    a.refresh()
    before = len(a.client.orders)

    rec = eng.confirm(base.at("15:52"))
    assert len(a.client.orders) == before, \
        "the confirmation posted %d orders" % (len(a.client.orders) - before)
    assert "settle_suppressed_confirmation" in kinds(eng), kinds(eng)
    assert rec["kind"] == "close_confirmation_failed", rec
    assert [p.get("order_id") for p in a.pending] == [buy["order_id"]], a.pending


def test_a_same_second_pass_and_fail_cannot_silence_the_new_alert(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    at = base.at("15:52")
    eng.confirm(at)
    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    eng.confirm(at)
    assert os.path.exists(os.path.join(eng.home, "alert_1552.superseded.json"))
    a.pending = [{"order_id": "ghost-3", "symbol": "S001", "side": "sell", "qty": 10}]
    rec3 = eng.confirm(at)
    assert rec3["kind"] == "close_confirmation_failed", rec3
    assert not os.path.exists(os.path.join(eng.home, "alert_1552.superseded.json")), \
        "the sidecar from the pass survived a new failure"
    assert _watchdog_reasons(eng.home), "a live failure was silenced by an older pass"


def test_an_unprotected_position_reaches_the_operator_as_exposure(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    for o in a.client.orders.values():
        if o.get("parent_id"):
            o["status"] = "canceled"
    a.exit_legs = []
    a.refresh()
    before = len(a.client.orders)

    rec = eng.confirm(base.at("15:52"))
    assert len(a.client.orders) == before, "the confirmation posted a cover"
    assert rec["kind"] == "close_confirmation_failed", rec
    assert rec["exposure"].get("A"), "the exposure is not in the record: %r" % (rec.get("exposure"),)
    exp = rec["exposure"]["A"][0]
    assert exp["symbol"] == "S001" and float(exp["qty"]) == 10.0, exp
    assert any(p.get("class") == "position_unprotected_no_order_posted" for p in rec["problems"]), \
        rec["problems"]
    alert = json.load(open(os.path.join(eng.home, "alert_1552.json")))
    assert alert.get("exposure", {}).get("A"), alert
    assert _watchdog_reasons(eng.home), "the exposure is invisible to the watchdog"


def test_a_clean_flat_pass_logs_no_suppression_rows(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmed", rec
    assert rec["exposure"] == {}, rec["exposure"]
    assert "reprotect_suppressed_confirmation" not in kinds(eng), kinds(eng)
    assert "settle_suppressed_confirmation" not in kinds(eng), kinds(eng)


# ------------------------------------------------- v4.1: one exposure per symbol, and an unclearable alert
def test_an_exposure_is_named_once_per_symbol(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.enter("S001", 100.0, {}, qty=10)          # fills, so the bracket's legs exist and are watched
    a.refresh()
    assert a.exit_legs, "the fixture has no watched legs"
    # both legs are gone at the broker while the engine still watches them: the guard is reached once
    # per missing leg and again from its own pass
    for r in list(a.exit_legs):
        a.client.orders.pop(r["leg_id"], None)
    a.refresh()

    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    entries = rec["exposure"].get("A") or []
    assert len(entries) == 1, "the alert names %d exposures for one position: %r" % (len(entries), entries)
    assert entries[0]["symbol"] == "S001"
    problems = [p for p in rec["problems"] if p.get("class") == "position_unprotected_no_order_posted"]
    assert len(problems) == 1, problems
    assert rec["positions"]["A"] == 1, rec["positions"]


def test_an_alert_whose_sidecar_could_not_be_removed_cannot_be_cleared(tmp_path, monkeypatch):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))                     # a failure, and an alert on disk
    alert_ts = json.load(open(os.path.join(eng.home, "alert_1552.json"))).get("ts")
    # a sidecar that WOULD clear it, and a filesystem that will not let it go
    with open(os.path.join(eng.home, "alert_1552.superseded.json"), "w") as f:
        json.dump({"kind": "close_confirmation_supersedes", "verified_flat": True,
                   "superseded_alert_ts": alert_ts}, f)
    import monday.engine as E

    def refuse(path):
        raise OSError("read-only file system")

    monkeypatch.setattr(E.os, "remove", refuse)
    a.pending = [{"order_id": "ghost-4", "symbol": "S001", "side": "sell", "qty": 10}]
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    marker = os.path.join(eng.home, "alert_1552.removal_failed.json")
    assert os.path.exists(marker), "nothing records that the sidecar could not be removed"
    alert = json.load(open(os.path.join(eng.home, "alert_1552.json")))
    assert "superseded_sidecar_present" not in alert, "the audit record was written to again"
    from monday.watchdog import _alert_cleared
    assert _alert_cleared(eng.home, alert) is False, \
        "an alert whose stale sidecar survived was reported as cleared"
    assert _watchdog_reasons(eng.home), "the surviving sidecar silenced the live failure"


@pytest.mark.parametrize("roll", [False, True])
def test_a_failed_removal_heals_on_the_next_confirmed_pass(tmp_path, monkeypatch, roll):
    """The mirror of the refusal: the marker must not become a life sentence for the alert."""
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    if roll:
        # the session date has moved on, and the alert and the pass that clears it are still one session
        eng.state["session_date"] = "2026-12-15"
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))
    alert_ts = json.load(open(os.path.join(eng.home, "alert_1552.json"))).get("ts")
    with open(os.path.join(eng.home, "alert_1552.superseded.json"), "w") as f:
        json.dump({"kind": "close_confirmation_supersedes", "verified_flat": True,
                   "superseded_alert_ts": alert_ts}, f)
    import monday.engine as E

    def refuse(path):
        raise OSError("read-only file system")

    monkeypatch.setattr(E.os, "remove", refuse)
    a.pending = [{"order_id": "ghost-5", "symbol": "S001", "side": "sell", "qty": 10}]
    eng.confirm(base.at("15:52"))
    assert os.path.exists(os.path.join(eng.home, "alert_1552.removal_failed.json"))
    assert _watchdog_reasons(eng.home), "the failure is not reported"

    # the day genuinely closes: the removal works again, and this pass clears the alert
    monkeypatch.undo()
    a.pending = []
    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    rec = eng.confirm(base.at("15:57"))
    assert rec["kind"] == "close_confirmed", rec
    assert not os.path.exists(os.path.join(eng.home, "alert_1552.removal_failed.json")), \
        "the marker survived a pass that cleared the alert"
    assert os.path.exists(os.path.join(eng.home, "alert_1552.superseded.json")), \
        "no sidecar was written by the clearing pass"
    assert _watchdog_reasons(eng.home) == [], \
        "the cleared alert is still reported: %r" % (_watchdog_reasons(eng.home),)
    from monday.watchdog import state as wd_state
    doc = wd_state(eng.home, unit="unit-that-is-not-running")
    assert "alert_1552" not in json.dumps(doc.get("verdict_reasons") or []), doc.get("verdict_reasons")


def test_the_alert_clears_after_a_failed_removal_and_a_confirmed_pass(tmp_path, monkeypatch):
    """The end state only, without depending on how the refusal is recorded: a day that fails with an
    unremovable sidecar and then genuinely closes must end up CLEAR, not reported for ever."""
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))
    alert_ts = json.load(open(os.path.join(eng.home, "alert_1552.json"))).get("ts")
    with open(os.path.join(eng.home, "alert_1552.superseded.json"), "w") as f:
        json.dump({"kind": "close_confirmation_supersedes", "verified_flat": True,
                   "superseded_alert_ts": alert_ts}, f)
    import monday.engine as E

    def refuse(path):
        raise OSError("read-only file system")

    monkeypatch.setattr(E.os, "remove", refuse)
    a.pending = [{"order_id": "ghost-6", "symbol": "S001", "side": "sell", "qty": 10}]
    eng.confirm(base.at("15:52"))
    assert _watchdog_reasons(eng.home), "the failure is not reported"

    monkeypatch.undo()
    a.pending = []
    for o in a.client.orders.values():
        if o.get("status") in ("accepted", "new", "held", "pending_new"):
            o["status"] = "canceled"
    a.client.positions = []
    a.refresh()
    rec = eng.confirm(base.at("15:57"))
    assert rec["kind"] == "close_confirmed", rec
    assert _watchdog_reasons(eng.home) == [], \
        "the day closed cleanly and the alert is still reported: %r" % (_watchdog_reasons(eng.home),)


def test_a_failed_removal_whose_marker_cannot_be_written_still_leaves_the_alert(tmp_path, monkeypatch):
    """The one condition this code exists for: a home that refuses the unlink AND cannot take the marker.
    A read-only, full or permission-broken directory is what makes both writes fail at once, so the
    marker write must never be the write that costs the day's failure its record."""
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    eng.confirm(base.at("15:52"))                     # an alert on disk from an earlier failure
    alert_ts = json.load(open(os.path.join(eng.home, "alert_1552.json"))).get("ts")
    with open(os.path.join(eng.home, "alert_1552.superseded.json"), "w") as f:
        json.dump({"kind": "close_confirmation_supersedes", "verified_flat": True,
                   "superseded_alert_ts": alert_ts}, f)
    import monday.engine as E

    def refuse(path):
        raise OSError("read-only file system")

    real_save = E.save_json

    def full_disk(path, doc):
        if str(path).endswith("alert_1552.removal_failed.json"):
            raise OSError(28, "No space left on device")
        return real_save(path, doc)

    monkeypatch.setattr(E.os, "remove", refuse)        # the sidecar cannot go
    monkeypatch.setattr(E, "save_json", full_disk)     # and neither can the marker
    a.pending = [{"order_id": "ghost-7", "symbol": "S001", "side": "sell", "qty": 10}]
    rec = eng.confirm(base.at("15:53"))                # must report the failure, not raise out
    assert rec["kind"] == "close_confirmation_failed", rec
    assert not os.path.exists(os.path.join(eng.home, "alert_1552.removal_failed.json"))
    alert_path = os.path.join(eng.home, "alert_1552.json")
    assert os.path.exists(alert_path), "a failed marker write cost the alert its record"
    alert = json.load(open(alert_path))
    assert alert.get("ts") == rec.get("ts"), \
        "the alert on disk is not this run's failure: %r vs %r" % (alert.get("ts"), rec.get("ts"))
    assert rec["ts"] in [r.get("ts") for r in rows(eng) if r.get("kind") == "close_confirmation_failed"], \
        "the day's failure never reached the chain"
    written = [r for r in rows(eng, "system.jsonl")
               if r.get("event") == "removal_failed_marker_not_written"]
    assert written and written[0].get("alert") is True, \
        "nothing says the marker could not be written: %r" % (written,)
    assert _watchdog_reasons(eng.home), "the failure is not reported"
