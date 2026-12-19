"""FC-1, FC-2 and HALT-1 (SPEC v17 §7.16-§7.17): the flatten and the backstop end flat, and entries
can be halted without freezing the engine.

The defect, account B, 17 Dec 2026: at 15:50:58 ET the flatten cancelled CMI's OCO; one leg (the
stop) came back unconfirmed, the broker held all 23 shares for it, `qty_available` read 0, and the
flatten logged `exit_blocked_by_live_legs` and sent no sell. 15:56 the backstop wrote
`flat_incomplete` and did nothing else. 23 CMI were held overnight. On 18 Dec the same kind of OCO
refused a DELETE of its stop leg with 422, because an OCO is cancelled as one group, through its
parent.

The broker here behaves that way: a DELETE of an OCO leg is refused with 422, a DELETE of the OCO's
parent cancels the group, and `qty_available` is the position less what live sell orders hold.
"""
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402
from monday import backstop, engine as engine_mod, marketdata    # noqa: E402

EST = fakes.EST
CFG = {"start_capital": 100000.0, "daily_stop_pct": 2.0, "position_pct": 20.0,
       "max_positions": 2, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "entry_limit_floor_cents": 1,
       "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3,
       "time_in_force": "day", "commission_per_share": 0.005, "slippage_pct": 0.02,
       "cooldown_minutes": 30}


def at(hhmm, day="2026-12-17"):
    return datetime.fromisoformat("%sT%s:00" % (day, hhmm)).replace(tzinfo=EST)


class OcoBroker(fakes.FakeAccountClient):
    """An OCO that cancels only as a group, and a group cancel the broker may take time to apply.

    release_after   list reads of /v2/orders before a cancelled group is retired (0: at once)
    fill_leg_on     after this many list reads the stop leg fills instead (None: never)
    """

    def __init__(self, *a, release_after=0, fill_leg_on=None, **kw):
        super().__init__(*a, **kw)
        self.release_after = release_after
        self.fill_leg_on = fill_leg_on
        self.list_reads = 0
        self.group_cancel = {}            # parent id -> list reads seen since its DELETE

    def get(self, path, params=None, data=False):
        if not data and path == "/v2/positions":
            code, rows = super().get(path, params, data)
            for p in rows:
                p["qty_available"] = str(self.available(p["symbol"]))
            return code, rows
        if not data and path == "/v2/orders":
            self.list_reads += 1
            for gid in list(self.group_cancel):
                self.group_cancel[gid] += 1
                if self.group_cancel[gid] > self.release_after:
                    self._retire(gid)
                    self.group_cancel.pop(gid)
            if self.fill_leg_on is not None and self.list_reads >= self.fill_leg_on:
                for o in list(self.orders.values()):
                    if o.get("parent_id") and o.get("type") == "stop" and o.get("status") == "accepted":
                        self._fill_sell(o, 99.0, float(o["qty"]))
                self.fill_leg_on = None
        return super().get(path, params, data)

    def _retire(self, gid):
        for o in self.orders.values():
            if (o["id"] == gid or o.get("parent_id") == gid) and o.get("status") == "accepted":
                o["status"] = "canceled"
        self.holds.pop(gid, None)

    def delete(self, path):
        order_id = path.rsplit("/", 1)[-1]
        o = self.orders.get(order_id)
        if o and o.get("parent_id") and (self.orders.get(o["parent_id"]) or {}).get("order_class") == "oco":
            self.cancelled.append(order_id)
            return 422, {"error": "an OCO leg cannot be cancelled alone; cancel the order group"}
        if o and o.get("order_class") == "oco" and o.get("status") == "accepted":
            self.cancelled.append(order_id)
            self.group_cancel.setdefault(order_id, 0)
            if self.release_after == 0:
                self._retire(order_id)
                self.group_cancel.pop(order_id, None)
            return 204, {}
        return super().delete(path)


class Log:
    def __init__(self):
        self.rows = []

    def __call__(self, name, rec):
        self.rows.append((name, rec))
        return rec

    def of(self, kind):
        return [r for _, r in self.rows if (r.get("kind") or r.get("event")) == kind]


def held_under_oco(client, sym="CMI", qty=23, px=435.82):
    """A long position whose only protection is an OCO that holds every share, as on 17 Dec."""
    client.positions.append({"symbol": sym, "qty": str(qty), "avg_entry_price": str(px),
                             "current_price": str(px), "market_value": str(qty * px),
                             "unrealized_pl": "0", "unrealized_plpc": "0"})
    code, oco = client.post("/v2/orders", {"symbol": sym, "qty": str(qty), "side": "sell",
                                           "type": "limit", "limit_price": "441.48",
                                           "order_class": "oco", "time_in_force": "day",
                                           "stop_loss": {"stop_price": "432.99"}})
    assert code == 200
    client.holds[oco["id"]] = {"symbol": sym, "qty": float(qty)}
    assert client.available(sym) == 0.0
    return oco


def account(client, sym="CMI"):
    log = Log()
    sleeps = []
    acc = Account("B", client, dict(CFG), None, log, clock=lambda: at("15:50"), sleep=sleeps.append)
    client.set_prices({sym: (434.30, 434.35)})
    oco = held_under_oco(client, sym)
    for leg in oco["legs"]:
        acc.exit_legs.append({"symbol": sym, "leg_id": leg["id"], "kind": leg["type"] == "stop" and "stop"
                              or "target", "qty": 23.0, "half": None, "entry": 435.82})
    acc.refresh()
    return acc, log, sleeps


def market_sells(client):
    return [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]


# ---------------------------------------------------------------- FC-1: the flatten

def test_the_flatten_cancels_the_oco_by_its_group_and_sells_every_share():
    """The 17 Dec case: a leg that refuses a DELETE alone no longer leaves the position held."""
    client = OcoBroker("B")
    acc, log, _ = account(client)
    acc.flatten_all("flat_by_1550")
    assert [int(b["qty"]) for b in market_sells(client)] == [23]
    assert not client.positions, "the account is flat"
    assert log.of("flatten_settled") and not log.of("exit_blocked_by_live_legs")


def test_a_group_cancel_that_lands_late_is_waited_for_inside_the_budget():
    client = OcoBroker("B", release_after=4)
    acc, log, sleeps = account(client)
    acc.flatten_all("flat_by_1550")
    assert [int(b["qty"]) for b in market_sells(client)] == [23]
    assert not client.positions
    assert 0 < sum(sleeps) <= 15.5


def test_a_group_that_never_releases_is_a_loud_failure_with_a_bounded_wait():
    client = OcoBroker("B", release_after=10 ** 6)
    acc, log, sleeps = account(client)
    acc.flatten_all("flat_by_1550")
    assert not market_sells(client), "no sell of shares a live order still holds"
    row = log.of("exit_blocked_by_live_legs")
    assert row and row[-1]["alert"] is True
    assert "CMI" in acc.flatten_blocked
    assert sum(sleeps) <= 15.0 + 0.5 + 5, "the wait is capped"


def test_a_leg_that_fills_while_the_group_is_cancelled_leaves_nothing_to_sell():
    client = OcoBroker("B", release_after=10 ** 6, fill_leg_on=2)
    acc, log, _ = account(client)
    acc.flatten_all("flat_by_1550")
    assert not market_sells(client), "the leg sold the shares; a second sell would go short"
    assert not client.positions


# ---------------------------------------------------------------- FC-2: the backstop

def _backstop_home(tmp_path, day="2026-12-17", flat_left=1):
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": day, "preopen_done": True}, f)
    with open(os.path.join(home, "log", "decisions.jsonl"), "w") as f:
        f.write(json.dumps({"kind": "close_1550", "ts_et": day + "T15:50:58",
                            "accounts": {"B": {"positions_left": flat_left, "pending_left": 0,
                                               "positions_ok": True}}}) + "\n")
    return home


class Lock:
    def __init__(self, free=True):
        self.free = free
        self.taken = 0

    def __call__(self, home):
        if not self.free:
            return None
        self.taken += 1
        return self

    def close(self):
        pass


LIMITS = {"flat_at": "15:51", "confirm_at": "15:53", "stop_after": "15:56", "open": "09:30"}


def test_the_backstop_sells_what_the_flatten_left_under_the_engines_lock(tmp_path):
    home = _backstop_home(tmp_path)
    client = OcoBroker("B", release_after=2)
    client.set_prices({"CMI": (434.30, 434.35)})
    held_under_oco(client)
    lock = Lock(free=True)
    backstop.run(home, now=at("15:51"), acquire=lock, sleep=lambda s: None, limits=LIMITS,
                 clients={"B": client})
    assert [int(b["qty"]) for b in market_sells(client)] == [23]
    assert not client.positions
    doc = json.load(open(os.path.join(home, backstop.ALERT_FILE)))
    assert doc["close_out"]["done"] is True
    assert [a["kind"] for a in doc["close_out"]["actions"]] == ["backstop_sold"]
    rows = [json.loads(x) for x in open(os.path.join(home, "log", backstop.ACTIONS_FILE))]
    assert rows[-1]["kind"] == "backstop_sold" and rows[-1]["qty"] == 23


def test_the_backstop_does_not_sell_beside_an_engine_that_holds_the_lock(tmp_path):
    home = _backstop_home(tmp_path)
    client = OcoBroker("B")
    held_under_oco(client)
    backstop.run(home, now=at("15:51"), acquire=Lock(free=False), sleep=lambda s: None,
                 limits=LIMITS, clients={"B": client})
    assert not market_sells(client)
    doc = json.load(open(os.path.join(home, backstop.ALERT_FILE)))
    assert doc["close_out"]["done"] is False


def test_the_backstop_does_nothing_when_the_flatten_was_clean(tmp_path):
    home = _backstop_home(tmp_path, flat_left=0)
    with open(os.path.join(home, "log", "decisions.jsonl"), "a") as f:
        f.write(json.dumps({"kind": "close_confirmed", "ts_et": "2026-12-17T15:52:10"}) + "\n")
    client = OcoBroker("B")
    held_under_oco(client)
    backstop.run(home, now=at("15:51"), acquire=Lock(free=True), sleep=lambda s: None,
                 limits=LIMITS, clients={"B": client})
    assert not market_sells(client), "no alert, no close-out"


def test_the_backstop_never_buys_back_a_short(tmp_path):
    home = _backstop_home(tmp_path)
    client = OcoBroker("B")
    client.positions.append({"symbol": "CMI", "qty": "-5", "avg_entry_price": "435",
                             "current_price": "435", "market_value": "0", "unrealized_pl": "0",
                             "unrealized_plpc": "0"})
    out = backstop.close_out(home, at("15:56"), clients={"B": client}, sleep=lambda s: None)
    assert not client.posted
    assert [r["kind"] for r in out] == ["backstop_short_left"]


# ---------------------------------------------------------------- HALT-1: the entry switch

DAY = "2026-12-14"
ECFG = {
    "accounts": {"A": {"creds": "creds_a.json"}},
    "log_files": ["system.jsonl", "decisions.jsonl", "rejections.jsonl", "fills.jsonl"],
    "rules": {"stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
              "max_quote_age_sec": 60, "no_reentry_after_stop": True, "cooldown_minutes": 30,
              "max_positions": 2, "position_pct": 10.0, "max_invested_pct": 40.0,
              "cash_guard_pct": 98.0},
    "execution": {"entry_order_type": "limit", "entry_limit_offset_cents": 1,
                  "entry_window_sec": 10, "entry_post_window_sec": 60, "entry_sample_sec": 0.5},
    "session": {"start_capital": 100000.0, "entry_window_start": "09:39",
                "entry_window_end": "15:30", "flat_by": "15:50", "confirm_by": "15:52"},
    "books": {}, "inplay": {},
}


def _engine(tmp_path):
    home = str(tmp_path)
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    m = marketdata.ReplayMarket(["AAA"])
    m.load({}, {"AAA": (100.00, 100.02, at("09:40", DAY))})
    eng = engine_mod.MondayEngine(home, cfg=json.loads(json.dumps(ECFG)), clients={"A": client},
                                  market=m, clock=lambda: at("09:41", DAY), sleep=lambda s: None)
    eng.attach_accounts()
    eng.state["session_date"] = DAY
    eng.state["preopen_done"] = True
    eng.ranks = {"AAA": 1}
    eng.assets = {"AAA": {"symbol": "AAA", "tradable": True, "status": "active"}}
    with open(os.path.join(home, "paper_check_%s.json" % DAY), "w") as f:
        json.dump({"date": DAY, "pass": True, "tree_hash": "x", "account_id": "x",
                   "checked_at": DAY + "T09:30:41-05:00"}, f)
    return eng, client, home


def _sig():
    return {"symbol": "AAA", "ready": True, "rank": 1, "rel_strength": 2.0, "score": 7,
            "cond": {}, "ask": 100.02, "bid": 100.00, "spread_pct": 0.02,
            "bar_ts": at("09:39", DAY).isoformat()}


def _halts(eng):
    path = os.path.join(eng.log_dir, "decisions.jsonl")
    return [json.loads(x) for x in open(path) if x.strip()
            and json.loads(x).get("kind") == "entries_halted"] if os.path.exists(path) else []


def test_the_halt_file_stops_every_entry_and_is_recorded_once(tmp_path):
    eng, client, home = _engine(tmp_path)
    with open(os.path.join(home, engine_mod.HALT_FILE), "w") as f:
        f.write("owner: report first, no live today\n")
    for _ in range(3):
        assert eng._entries(at("09:41", DAY), {"AAA": _sig()}) == {}
    assert not [o for o in client.orders.values() if o.get("side") == "buy"]
    rows = _halts(eng)
    assert len(rows) == 1 and rows[0]["reason"].startswith("owner: report first")


def test_removing_the_halt_file_lets_entries_through_without_a_restart(tmp_path):
    eng, client, home = _engine(tmp_path)
    path = os.path.join(home, engine_mod.HALT_FILE)
    open(path, "w").close()
    assert eng._entries(at("09:41", DAY), {"AAA": _sig()}) == {}
    os.remove(path)
    eng._entries(at("09:41", DAY), {"AAA": _sig()})
    assert [o for o in client.orders.values() if o.get("side") == "buy"], "the control: entries resume"


def test_an_empty_halt_file_still_halts(tmp_path):
    assert engine_mod.halt_reason(str(tmp_path)) is None
    open(os.path.join(str(tmp_path), engine_mod.HALT_FILE), "w").close()
    assert engine_mod.halt_reason(str(tmp_path)) == "no reason given"
