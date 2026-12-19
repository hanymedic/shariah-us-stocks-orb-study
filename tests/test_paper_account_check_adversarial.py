"""What tools/paper_account_check.py must not do: pass without having proved anything.

Each test drives the check's own functions against a fake paper account whose book is known, so the
script's report can be compared with what the broker actually holds. The fake mirrors the behaviour
that was observed against paper-api on 2026-12-13, including the one that matters most:

    GET /v2/orders?status=open does not return orders in `held`, and a bracket's legs rest in
    `held`. A bracket parent with a held take-profit and a held stop came back as the parent alone.

The failures these tests cover were all real: a 500 on /v2/positions read as "no positions", a
flatten that posted nothing reported as a pass, an unreadable leg reported as "no legs live", and a
partial-cancel run that left a second parent working at the broker.
"""
import json
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "tools"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import paper_account_check as P                                    # noqa: E402

TERMINAL = ("filled", "canceled", "expired", "replaced", "done_for_day", "rejected", "stopped")
# a pass writes a marker, so every run needs a home; tests that care pass their own
SCRATCH = tempfile.mkdtemp(prefix="paper-check-tests-")


class FakeBroker:
    """A paper account with a known book, and switchable ways of failing."""

    def __init__(self, fail_positions=False, wrong_shape=False, fail_open_orders=False,
                 fail_leg_reads=False, partial=False, refuse_sell=False, legs_rest_held=True,
                 refuse_status_open=False, legs_survive_partial_cancel=True,
                 legs_uncancellable=False, refuse_sell_while_legs_live=False,
                 pre_positions=None, inject_other_after_entry=False, inject_at_positions_read=None,
                 foreign_order=None,
                 fail_positions_after_entry=False, wrong_shape_after_entry=False):
        self.fail_positions = fail_positions
        self.wrong_shape = wrong_shape
        self.fail_open_orders = fail_open_orders
        self.fail_leg_reads = fail_leg_reads
        self.partial = partial
        self.refuse_sell = refuse_sell
        self.legs_rest_held = legs_rest_held
        self.refuse_status_open = refuse_status_open
        self.legs_survive_partial_cancel = legs_survive_partial_cancel
        self.legs_uncancellable = legs_uncancellable
        self.refuse_sell_while_legs_live = refuse_sell_while_legs_live
        self.parent_cancelled = False
        self.orders = {}
        self.positions = dict(pre_positions or {})
        self.inject_other = inject_other_after_entry
        self.inject_at = inject_at_positions_read
        self.pos_reads = 0
        if foreign_order:
            self._mk(id=foreign_order, symbol="MSFT", side="buy", type="limit", qty="7",
                     status="accepted", order_class="bracket")
        self.fail_positions_after_entry = fail_positions_after_entry
        self.wrong_shape_after_entry = wrong_shape_after_entry
        self.entered = False
        self.n = 0
        self.calls = []

    # ---------------------------------------------------------------- helpers
    def _id(self, tag):
        self.n += 1
        return "%s-%02d" % (tag, self.n)

    def _mk(self, **kw):
        o = {"id": kw.pop("id"), "status": "new", "filled_qty": "0", "filled_avg_price": None,
             "legs": [], "client_order_id": "c", "side": "buy", "type": "limit", "qty": "0",
             "symbol": "AAPL", "order_class": ""}
        o.update(kw)
        self.orders[o["id"]] = o
        return o

    def _leg(self, parent, side, type_, status):
        leg = self._mk(id=self._id("leg"), side=side, type=type_, status=status,
                       qty=parent["qty"], symbol=parent["symbol"],
                       order_class=parent["order_class"])
        parent["legs"].append(leg["id"])
        return leg

    def _hold(self, sym, qty):
        self.positions[sym] = self.positions.get(sym, 0) + int(qty)
        if not self.positions[sym]:
            self.positions.pop(sym)

    # ---------------------------------------------------------------- the engine's four verbs
    def get(self, path, params=None, data=False):
        self.calls.append(("GET", path, params))
        if data:
            return 200, {"latestQuote": {"bp": 100.00, "ap": 100.02, "bs": 500, "as": 40},
                         "latestTrade": {"p": 100.01}}
        if path == "/v2/account":
            return 200, {"equity": "100000", "cash": "100000", "account_number": "PA35T23XZ"}
        if path == "/v2/positions":
            if self.entered:
                self.pos_reads += 1
                if self.inject_other:
                    self.positions["TSLA"] = 5   # appears before the flatten's own look
                    self.inject_other = False
                elif self.inject_at and self.pos_reads == self.inject_at:
                    self.positions["TSLA"] = 5   # appears inside the flatten, after the last guard
                    self.inject_at = None
            if self.fail_positions or (self.fail_positions_after_entry and self.entered):
                return 500, {"message": "internal server error"}
            if self.wrong_shape or (self.wrong_shape_after_entry and self.entered):
                return 200, {"positions": "see /v2/positions"}
            return 200, [{"symbol": s, "qty": str(q), "market_value": str(q * 100)}
                         for s, q in self.positions.items()]
        if path == "/v2/orders":
            status = (params or {}).get("status")
            if status == "open" and self.refuse_status_open:
                raise AssertionError("the check asked for status=open, which cannot see a held leg")
            if self.fail_open_orders:
                return 500, {"message": "internal server error"}
            if status == "open":                       # what the real broker does: no `held`
                return 200, [o for o in self.orders.values()
                             if o["status"] in ("new", "accepted", "pending_new", "partially_filled")]
            return 200, list(self.orders.values())
        if path.startswith("/v2/orders/"):
            oid = path.rsplit("/", 1)[-1]
            o = self.orders.get(oid)
            if o is None:
                return 404, {"message": "order not found"}
            # leg reads fail at the moment the check asks about them after the cancel, which is
            # when an unread leg would be mistaken for a dead one
            if self.fail_leg_reads and oid.startswith("leg") and self.parent_cancelled:
                return 500, {"message": "internal server error"}
            return 200, dict(o, legs=[self.orders[i] for i in o["legs"]])
        return 404, {"message": "no route " + path}

    def post(self, path, body):
        self.calls.append(("POST", path, body))
        if path != "/v2/orders":
            return 404, {"message": "no route"}
        side, qty, sym = body.get("side"), int(body.get("qty") or 0), body["symbol"]
        if side == "buy":
            self.entered = True
            cls = body.get("order_class") or ""
            if self.partial:
                o = self._mk(id=self._id("ord"), status="partially_filled", qty=str(qty),
                             filled_qty="1", filled_avg_price="100.01", side="buy", symbol=sym,
                             order_class=cls)
                self._hold(sym, 1)
                leg_state = "held"
            else:
                o = self._mk(id=self._id("ord"), status="filled", qty=str(qty), filled_qty=str(qty),
                             filled_avg_price="100.01", side="buy", symbol=sym, order_class=cls)
                self._hold(sym, qty)
                leg_state = "held" if self.legs_rest_held else "new"
            if "take_profit" in body:
                self._leg(o, "sell", "limit", "new" if not self.legs_rest_held else "held")
            if "stop_loss" in body:
                self._leg(o, "sell", "stop", leg_state)
            return 200, dict(o, legs=[{"id": i, "side": self.orders[i]["side"],
                                       "type": self.orders[i]["type"]} for i in o["legs"]])
        if side == "sell" and body.get("type") == "market":
            holding = [o for o in self.orders.values()
                       if o["symbol"] == sym and o["side"] == "sell" and o["status"] not in TERMINAL]
            if self.refuse_sell_while_legs_live and holding:
                return 403, {"message": "insufficient qty available for order "
                                        "(required: %d, available: 0)" % qty}
        if side == "sell":
            if self.refuse_sell:
                return 403, {"message": "insufficient qty available for order "
                                        "(required: %d, available: 0)" % qty}
            o = self._mk(id=self._id("ord"), status="filled", qty=str(qty), filled_qty=str(qty),
                         filled_avg_price="100.00", side="sell", symbol=sym)
            self._hold(sym, -qty)
            return 200, o
        return 422, {"message": "bad body"}

    def delete(self, path):
        self.calls.append(("DELETE", path, None))
        oid = path.rsplit("/", 1)[-1]
        o = self.orders.get(oid)
        if o is None:
            return 404, {"message": "order not found"}
        if self.legs_uncancellable and oid.startswith("leg"):
            return 422, {"message": "order is not cancelable"}
        if o["status"] in ("filled", "canceled", "rejected", "expired"):
            return 422, {"message": "order is not cancelable"}
        o["status"] = "canceled"
        if o["side"] == "buy":
            self.parent_cancelled = True
        for leg in o["legs"]:
            l = self.orders[leg]
            if l["status"] in ("filled", "canceled"):
                continue
            if self.legs_survive_partial_cancel and float(o.get("filled_qty") or 0) > 0:
                continue                      # a partly filled parent's legs stay live
            l["status"] = "canceled"
        return 204, {}

    def patch(self, path, body):
        self.calls.append(("PATCH", path, body))
        oid = path.rsplit("/", 1)[-1]
        if oid in self.orders:
            return 200, self.orders[oid]
        return 404, {"message": "order not found"}

    # ---------------------------------------------------------------- truth
    def live_orders(self):
        return [o for o in self.orders.values() if o["status"] not in TERMINAL]

    def held(self):
        return {s: q for s, q in self.positions.items() if q}


def drive(monkeypatch, broker, check, **kw):
    monkeypatch.setenv("ALPACA_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    monkeypatch.setattr(P, "AlpacaClient", lambda *a, **k: broker)
    import argparse
    args = argparse.Namespace(check=check, symbol="AAPL", qty=kw.get("qty", 1),
                              wait=kw.get("wait", 0.2), base=P.PAPER, creds=None,
                              home=kw.get("home", SCRATCH))
    return P.run(args)


# --------------------------------------------------------------------------- 1. an unreadable account
def test_a_failed_position_read_is_not_a_flat_account(monkeypatch):
    broker = FakeBroker(fail_positions_after_entry=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    assert broker.held(), "the fake broker really is holding shares"
    assert out["pass"] is False
    assert out["ok"] is False
    assert "positions" in out["error"]


def test_a_wrong_shape_positions_answer_is_not_a_flat_account(monkeypatch):
    broker = FakeBroker(wrong_shape_after_entry=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    assert broker.held()
    assert out["pass"] is False and out["ok"] is False
    assert "not a list" in out["error"]


def test_a_failed_open_order_read_is_not_an_empty_one(monkeypatch):
    broker = FakeBroker(fail_open_orders=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    assert out["pass"] is False and out["ok"] is False


# --------------------------------------------------------------------------- 2. a flatten that did nothing
def test_a_flatten_that_posts_nothing_fails(monkeypatch):
    broker = FakeBroker(refuse_sell=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    assert out["filled"] is True
    assert out["position_before_flatten"], "the entry did fill, so a position was there"
    assert out["flatten_posted"] == []
    assert out["pass"] is False
    assert any("posted nothing" in r for r in out["reasons"])


def test_an_entry_that_never_filled_fails(monkeypatch):
    broker = FakeBroker()
    broker.partial = True          # the parent only partly fills, so entry-flatten has nothing to prove
    out = drive(monkeypatch, broker, "entry-flatten", qty=3)
    assert out["filled"] is False
    assert out["pass"] is False
    assert any("did not fill" in r for r in out["reasons"])


# --------------------------------------------------------------------------- 3. an unreadable leg
def test_an_unreadable_leg_is_unknown_not_empty(monkeypatch):
    broker = FakeBroker(partial=True, fail_leg_reads=True)
    out = drive(monkeypatch, broker, "partial-cancel", qty=3)
    assert out["legs_still_live"] is None, "an unread leg must not be reported as not live"
    assert out["legs_unread"]
    assert out["pass"] is False


def test_a_live_leg_is_named(monkeypatch):
    broker = FakeBroker(partial=True, legs_rest_held=True)
    out = drive(monkeypatch, broker, "partial-cancel", qty=3)
    assert out["legs_still_live"], "the fake keeps the legs live after the cancel"
    assert {l["id"] for l in out["legs_still_live"]} == set(out["leg_ids"])


# --------------------------------------------------------------------------- 4. nothing left working
def test_partial_cancel_leaves_nothing_working(monkeypatch):
    broker = FakeBroker(partial=True, legs_rest_held=True)
    out = drive(monkeypatch, broker, "partial-cancel", qty=3)
    assert out["clean"] is True
    assert broker.live_orders() == [], "a run must not leave an order working at the broker"
    assert broker.held() == {}
    assert out["pass"] is True


def test_partial_cancel_posts_one_parent(monkeypatch):
    broker = FakeBroker(partial=True)
    out = drive(monkeypatch, broker, "partial-cancel", qty=3)
    parents = [o for o in broker.orders.values() if o["side"] == "buy"]
    assert len(parents) == 1, "the account-B split path must not run: it posts a second parent"
    assert out["order_ids"].count(parents[0]["id"]) == 1


# --------------------------------------------------------------------------- 5. ok means pass
def test_ok_is_false_on_every_failing_run(monkeypatch):
    for broker, check, qty in ((FakeBroker(fail_positions=True), "entry-flatten", 1),
                               (FakeBroker(refuse_sell=True), "entry-flatten", 1),
                               (FakeBroker(partial=True, fail_leg_reads=True), "partial-cancel", 3)):
        out = drive(monkeypatch, broker, check, qty=qty)
        assert out["pass"] is False and out["ok"] is False


def test_the_exit_code_follows_the_pass(monkeypatch, capsys):
    monkeypatch.setenv("ALPACA_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    monkeypatch.setattr(P, "AlpacaClient", lambda *a, **k: FakeBroker(fail_positions=True))
    code = P.main(["entry-flatten", "--symbol", "AAPL", "--qty", "1", "--wait", "0.2"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["pass"] is False and out["ok"] is False


# --------------------------------------------------------------------------- 6. status=all, not status=open
def test_open_orders_counts_a_held_leg(monkeypatch):
    broker = FakeBroker(refuse_status_open=True)
    client = broker
    broker.post("/v2/orders", {"symbol": "AAPL", "qty": "1", "side": "buy", "type": "limit",
                               "order_class": "bracket", "take_profit": {"limit_price": "102"},
                               "stop_loss": {"stop_price": "99"}})
    rows = P.open_orders(client)
    assert {r["status"] for r in rows} == {"held"}, "both resting legs are open orders"
    assert len(rows) == 2


def test_entry_flatten_passes_when_the_broker_is_honest(monkeypatch):
    broker = FakeBroker()
    out = drive(monkeypatch, broker, "entry-flatten")
    assert out["pass"] is True and out["ok"] is True
    assert broker.held() == {} and broker.live_orders() == []
    assert out["order_ids"], "every order the run touched is recorded"
    assert out["leg_ids"], "the bracket's leg ids are recorded"


# --------------------------------------------------------------------------- 7. the case the check exists for
def test_a_sell_into_live_legs_is_never_attempted(monkeypatch):
    """The broker refuses a market sell while its own sell legs are working, and will not cancel them.

    This is the failure GR-6 is about: the shares are held for the legs, so the sell is refused and
    the position is carried. The check must not report a pass, and the engine must not send the sell
    that would be refused.
    """
    broker = FakeBroker(legs_uncancellable=True, refuse_sell_while_legs_live=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    sells = [o for o in broker.orders.values()
             if o["side"] == "sell" and o["type"] == "market"]
    assert sells == [], "no market sell may be posted while the legs still hold the shares"
    assert broker.held(), "the position really is still there"
    assert out["pass"] is False and out["ok"] is False
    assert out["positions_after"], "the check must see the position it could not flatten"
    assert any("still holds" in r for r in out["reasons"])


def test_the_flatten_works_when_the_broker_lets_the_legs_go(monkeypatch):
    """Same broker, but the legs can be cancelled: the sell goes out and the account ends flat."""
    broker = FakeBroker(refuse_sell_while_legs_live=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    assert out["pass"] is True
    assert broker.held() == {} and broker.live_orders() == []


# --------------------------------------------------------------------------- 8. never beside a session
def test_it_refuses_when_the_account_is_not_flat(monkeypatch):
    """At 09:30:30 the account must be flat. If the engine has already opened something, the check
    refuses instead of waiting, and it posts no order."""
    broker = FakeBroker(pre_positions={"AAPL": 10})
    out = drive(monkeypatch, broker, "entry-flatten")
    assert out["pass"] is False and out["ok"] is False
    assert out["refused_because_not_flat"] == [("AAPL", "10")]
    assert broker.orders == {}, "no order may be posted on an account that is not flat"
    assert broker.held() == {"AAPL": 10}
    assert any("not flat" in r for r in out["reasons"])


def test_partial_cancel_also_refuses_a_busy_account(monkeypatch):
    broker = FakeBroker(pre_positions={"AAPL": 10})
    out = drive(monkeypatch, broker, "partial-cancel", qty=3)
    assert out["pass"] is False
    assert broker.orders == {}


def test_it_does_not_flatten_a_position_that_is_not_its_own(monkeypatch):
    """A position appearing between the entry and the flatten must not be liquidated."""
    broker = FakeBroker(inject_other_after_entry=True)
    out = drive(monkeypatch, broker, "entry-flatten")
    assert out["pass"] is False
    assert broker.held() == {"TSLA": 5}, "the position that was not ours is untouched"
    assert out["flatten_scope"] == "AAPL"


def test_a_position_that_appears_inside_the_flatten_is_not_sold(monkeypatch):
    """The race the third check found: a position appears after the last guard, inside the flatten.

    flatten_all() re-reads the account and sells everything it finds, so it sold this one and the run
    still reported pass true. The flatten is now scoped to the symbol the check entered, so there is
    nothing for the race to sell and the leftover position fails the check instead.
    """
    broker = FakeBroker(inject_at_positions_read=3)
    out = drive(monkeypatch, broker, "entry-flatten")
    tsla_sells = [o for o in broker.orders.values()
                  if o["symbol"] == "TSLA" and o["side"] == "sell"]
    assert tsla_sells == [], "no sell may be posted for a position the check did not buy"
    assert broker.held() == {"TSLA": 5}
    assert out["pass"] is False
    assert out["positions_after"] == [("TSLA", "5")]
    assert any("did not leave open" in r for r in out["reasons"])


# --------------------------------------------------------------------------- 9. the next status Alpaca adds
def test_every_status_the_broker_documents_lands_on_the_right_side(monkeypatch):
    """A whitelist of live states missed `calculated`; the terminal blacklist cannot miss the next
    one Alpaca adds, and every status in the broker's own list is checked here."""
    broker = FakeBroker()
    o = broker._mk(id="ord-90", symbol="AAPL", side="buy", type="limit", qty="1", status="new")
    live = ("new", "partially_filled", "pending_cancel", "pending_replace", "accepted",
            "pending_new", "accepted_for_bidding", "suspended", "held", "queued", "")
    terminal = ("filled", "canceled", "expired", "replaced", "done_for_day", "rejected",
                "stopped", "calculated")
    for status in live:
        o["status"] = status
        assert [r["id"] for r in P.open_orders(broker)] == ["ord-90"], status
    for status in terminal:
        o["status"] = status
        assert P.open_orders(broker) == [], status


# --------------------------------------------------------------------------- 10. only its own orders
def test_an_order_the_check_does_not_know_survives_the_run(monkeypatch):
    """cancel_all() walks the Account's own pending list. Passing the ids the check posted makes that
    true by construction: an order somebody else left working is not cancelled by this check."""
    broker = FakeBroker(foreign_order="engine-01")
    out = drive(monkeypatch, broker, "entry-flatten")
    assert broker.orders["engine-01"]["status"] == "accepted", "the foreign order is untouched"
    assert not any(c[0] == "DELETE" and c[1].endswith("engine-01") for c in broker.calls)
    # the verdict is account-wide, so a foreign working order fails the check rather than being sold
    assert out["pass"] is False
    assert [o["id"] for o in out["open_orders_after"]] == ["engine-01"]


# --------------------------------------------------------------------------- 11. the marker the gate reads
def test_a_passing_check_writes_the_marker_for_the_session_date(monkeypatch, tmp_path):
    """The entry gate reads this file. A pass that is not written down has gated nothing."""
    broker = FakeBroker()
    out = drive(monkeypatch, broker, "entry-flatten", home=str(tmp_path))
    assert out["pass"] is True
    day = P.today_et()
    path = tmp_path / ("paper_check_%s.json" % day)
    assert path.exists(), "a pass must leave the marker"
    doc = json.loads(path.read_text())
    assert set(doc) == {"date", "pass", "tree_hash", "account_id", "checked_at"}
    assert doc["date"] == day and doc["pass"] is True
    assert doc["account_id"] == "PA35T23XZ"
    assert doc["tree_hash"] and len(doc["tree_hash"]) == 64
    assert doc["checked_at"].endswith("+00:00")
    assert out["marker"]["path"] == str(path)


def test_a_failing_check_leaves_no_marker(monkeypatch, tmp_path):
    """A fail must not leave a marker, and must not leave an earlier run's pass behind either."""
    day = P.today_et()
    stale = tmp_path / ("paper_check_%s.json" % day)
    stale.write_text(json.dumps({"date": day, "pass": True, "tree_hash": None,
                                 "account_id": "PA35T23XZ", "checked_at": "earlier"}))
    broker = FakeBroker(fail_positions_after_entry=True)
    out = drive(monkeypatch, broker, "entry-flatten", home=str(tmp_path))
    assert out["pass"] is False
    assert not stale.exists(), "the stale pass from an earlier run is gone"


def test_a_refused_check_leaves_no_marker(monkeypatch, tmp_path):
    day = P.today_et()
    stale = tmp_path / ("paper_check_%s.json" % day)
    stale.write_text(json.dumps({"date": day, "pass": True}))
    broker = FakeBroker(pre_positions={"AAPL": 10})
    out = drive(monkeypatch, broker, "entry-flatten", home=str(tmp_path))
    assert out["pass"] is False
    assert not stale.exists()


def test_a_pass_that_cannot_be_written_is_not_a_pass(monkeypatch, tmp_path):
    """The shape of every defect found tonight: a guard satisfied by its own failure."""
    def broken(home, day, acct):
        raise OSError("disk is read-only")
    monkeypatch.setattr(P, "write_marker", broken)
    out = drive(monkeypatch, FakeBroker(), "entry-flatten", home=str(tmp_path))
    assert out["pass"] is False and out["ok"] is False
    assert any("could not be recorded" in r for r in out["reasons"])
    assert not (tmp_path / ("paper_check_%s.json" % P.today_et())).exists()


def test_no_home_is_not_a_pass(monkeypatch):
    monkeypatch.delenv("PT_HOME", raising=False)
    out = drive(monkeypatch, FakeBroker(), "entry-flatten", home=None)
    assert out["pass"] is False
    assert any("no PT_HOME" in r for r in out["reasons"])


def test_the_marker_names_the_date_in_new_york(monkeypatch, tmp_path):
    """The session runs in New York; a marker dated by a calendar east of New York could be a day out."""
    out = drive(monkeypatch, FakeBroker(), "entry-flatten", home=str(tmp_path))
    assert out["session_date"] == P.today_et()
    assert (tmp_path / ("paper_check_%s.json" % out["session_date"])).exists()


def test_a_missing_key_is_a_refusal_and_leaves_no_pass(monkeypatch, tmp_path):
    """A2B-14: the refusal is not a verdict about the account, and it still leaves no pass.

    This test used to assert the opposite - that a rerun without keys kept the day's marker, on the
    reasoning that a missing key is not a verdict about the account. That reasoning is right and its
    consequence was wrong: `remove_marker` ran AFTER `keys()`, so a rerun without keys exited before
    the invalidation and left the earlier pass where the entry gate reads it, and the session could
    open on a check that did not run. Both halves are asserted here now: the run refuses by name
    (NoKeys - not a failed check), and the pass it did not earn is gone.
    """
    import argparse
    day = P.today_et()
    marker = tmp_path / ("paper_check_%s.json" % day)
    marker.write_text(json.dumps({"date": day, "pass": True}))
    for var in ("ALPACA_KEY_ID", "ALPACA_SECRET_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    args = argparse.Namespace(check="entry-flatten", symbol="AAPL", qty=1, wait=0.2,
                              base=P.PAPER, creds=None, home=str(tmp_path))
    with pytest.raises(P.NoKeys):
        P.run(args)
    assert not marker.exists(), (
        "a rerun without keys left the day's pass in place: the gate reads that file")
