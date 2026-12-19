#!/usr/bin/env python3
"""Replay harness: run the real engine, end to end, against a recorded broker session.

Why this exists
---------------
The 15:50 flatten defect (11 Dec 2026) appeared the first time that path actually ran. It had
never run before, so nothing had ever tested it, and the first test was the live session. The fix
is not another careful read of the code: it is a harness that runs the full engine against a
recorded session, so a path can be exercised before the market exercises it.

What it does
------------
For one scenario it builds a throwaway session directory (config, state, log, vol baseline),
replaces the engine's HTTP layer with a scripted broker, patches the clock to the scenario's
minute, and calls engine.main() -- the real cycle, unmodified. It then reads back the log files the
engine wrote and checks them against the scenario's expectations. Every run also verifies the hash
chain of the logs it just produced.

What it is not
--------------
It is a broker-response replay, not a market-data replay: the Alpaca responses (order statuses,
fills, cancels, snapshots, bars) are scripted from what the broker actually returned on the day, but
the engine's market data is not recorded tick by tick, so this does not re-derive the day's
decisions. Recording every snapshot and bar response per cycle is a Monday build item; until then
this harness pins behaviour on the execution paths, which is where the losses were.

Run one:  python3 harness/replay.py flatten_1550
Run all:  python3 harness/run_all.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import types
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def load_engine():
    spec = importlib.util.spec_from_file_location("engine", os.path.join(SRC, "engine.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ET = timezone(timedelta(hours=-5))     # EST, the session's own offset


class FakeBroker:
    """The Alpaca endpoints the engine calls, driven by a script.

    Order script entries:
      id, symbol, side, qty          identity as the broker would report it
      status                          starting status ("accepted", "partially_filled", ...)
      filled_qty, filled_avg_price    what has filled so far
      poll                            statuses returned by successive GETs (last one repeats)
      cancel_plan                     one entry per DELETE: "canceled", "filled", "unconfirmed"
    """

    def __init__(self, scen):
        self.scen = scen
        self.calls = []
        self.orders = {}
        for o in scen.get("orders") or []:
            self.orders[o["id"]] = {
                "id": o["id"], "symbol": o.get("symbol"), "side": o.get("side"),
                "qty": str(o.get("qty") or 0),
                "status": o.get("status") or "accepted",
                "filled_qty": str(o.get("filled_qty") or 0),
                "filled_avg_price": o.get("filled_avg_price"),
                "client_order_id": o.get("client_order_id") or ("sched-" + o["id"]),
                "_poll": list(o.get("poll") or []),
                "_cancel_plan": list(o.get("cancel_plan") or []),
            }
        self.post_script = list(scen.get("post_script") or [])
        self.positions = [dict(p) for p in (scen.get("positions") or [])]
        self.account = dict(scen.get("account") or {})
        self._posted = 0

    # -- helpers
    def _next_poll(self, o):
        if o["_poll"]:
            st = o["_poll"].pop(0) if len(o["_poll"]) > 1 else o["_poll"][0]
            o["status"] = st
        return dict(o)

    def _apply_fill(self, o):
        """A fill changes the account and the position list the way the broker would."""
        qty = float(o.get("filled_qty") or 0)
        px = float(o.get("filled_avg_price") or 0)
        if qty <= 0 or px <= 0:
            return
        side = (o.get("side") or "").lower()
        sym = o.get("symbol")
        self.account["cash"] = float(self.account.get("cash") or 0) + (-qty * px if side == "buy" else qty * px)
        found = None
        for p in self.positions:
            if p["symbol"] == sym:
                found = p
        if side == "buy":
            if found:
                tot = float(found["qty"]) + qty
                found["avg_entry_price"] = str((float(found["avg_entry_price"]) * float(found["qty"]) + qty * px) / tot)
                found["qty"] = str(tot)
            else:
                self.positions.append({"symbol": sym, "qty": str(qty), "avg_entry_price": str(px),
                                       "current_price": str(px), "market_value": str(qty * px),
                                       "unrealized_pl": "0", "unrealized_plpc": "0"})
        else:
            if found:
                left = float(found["qty"]) - qty
                if left <= 0:
                    self.positions.remove(found)
                else:
                    found["qty"] = str(left)
        if self.scen.get("account_after_fill"):
            self.account.update(self.scen["account_after_fill"])

    # -- Api surface
    def get(self, path, params=None, data=False):
        self.calls.append(("GET", path, dict(params or {})))
        scen = self.scen
        if path == "/v2/clock":
            return 200, dict(scen.get("clock") or {})
        if path == "/v2/account":
            return 200, {k: str(v) for k, v in self.account.items()}
        if path == "/v2/positions":
            return 200, [dict(p) for p in self.positions]
        if path == "/v2/stocks/snapshots":
            want = [s for s in (params or {}).get("symbols", "").split(",") if s]
            snaps = scen.get("snapshots") or {}
            return 200, {s: snaps[s] for s in want if s in snaps}
        if path == "/v2/stocks/bars":
            want = [s for s in (params or {}).get("symbols", "").split(",") if s]
            bars = scen.get("bars") or {}
            page_limit = scen.get("bars_page_limit")
            if not page_limit:
                return 200, {"bars": {s: bars.get(s, []) for s in want}}
            # Alpaca's multi-symbol endpoint: one limit across all symbols, sorted by symbol, and a
            # next_page_token for the rest (added by the 12 Dec 2026 audit; the old fake returned
            # everything at once, which is why the harness never saw the truncation)
            flat = [(s, b) for s in sorted(want) for b in bars.get(s, [])]
            start = int((params or {}).get("page_token") or 0)
            limit = min(int((params or {}).get("limit") or 1000), int(page_limit))
            out = {}
            for s, b in flat[start:start + limit]:
                out.setdefault(s, []).append(b)
            nxt = start + limit
            return 200, {"bars": out, "next_page_token": str(nxt) if nxt < len(flat) else None}
        if path.startswith("/v2/stocks/") and path.endswith("/bars"):
            return 200, {"bars": []}
        if path.startswith("/v2/orders/"):
            oid = path.rsplit("/", 1)[-1]
            if oid in (scen.get("get_errors") or []):
                return 500, {"message": "internal error (scripted)"}
            if oid not in self.orders:
                return 404, {"message": "order not found"}
            o = self.orders[oid]
            if o["status"] in ("filled", "canceled", "rejected", "expired"):
                return 200, dict(o)          # terminal: stays put
            return 200, self._next_poll(o)
        return 404, {"message": "no route %s" % path}

    def post(self, path, body):
        self.calls.append(("POST", path, dict(body or {})))
        if path != "/v2/orders":
            return 404, {"message": "no route"}
        self._posted += 1
        spec = self.post_script.pop(0) if self.post_script else {
            "id": "auto-%d" % self._posted, "status": "filled",
            "filled_qty": body.get("qty"), "filled_avg_price": "100.00"}
        o = {
            "id": spec.get("id") or "auto-%d" % self._posted,
            "symbol": body.get("symbol"), "side": body.get("side"), "qty": body.get("qty"),
            "status": spec.get("status") or "accepted",
            "filled_qty": str(spec.get("filled_qty") or 0),
            "filled_avg_price": spec.get("filled_avg_price"),
            "client_order_id": body.get("client_order_id"),
            "_poll": list(spec.get("poll") or []),
            "_cancel_plan": list(spec.get("cancel_plan") or []),
        }
        if not o["_poll"]:
            o["_poll"] = [o["status"]]
        self.orders[o["id"]] = o
        if o["status"] == "filled":
            self._apply_fill(o)
        return 200, dict(o)

    def delete(self, path):
        self.calls.append(("DELETE", path, {}))
        oid = path.rsplit("/", 1)[-1]
        o = self.orders.get(oid)
        if not o:
            return 404, {"message": "order not found"}
        action = o["_cancel_plan"].pop(0) if o["_cancel_plan"] else "canceled"
        if action == "unconfirmed":
            return 200, {}                      # the cancel is accepted but never settles
        if action == "filled":
            o["status"] = "filled"
            self._apply_fill(o)
            return 200, {"id": oid, "status": "filled", "filled_qty": o["filled_qty"],
                         "filled_avg_price": o["filled_avg_price"]}
        o["status"] = "canceled"
        return 200, {"id": oid, "status": "canceled"}


class Artifacts:
    """What one replayed cycle left behind."""

    def __init__(self, root, engine, broker, stdout):
        self.root = root
        self.calls = broker.calls
        self.stdout = stdout
        log = os.path.join(root, "log")

        def rows(name):
            p = os.path.join(log, name)
            if not os.path.exists(p):
                return []
            return [json.loads(x) for x in open(p) if x.strip()]

        self.decisions = rows("decisions.jsonl")
        self.rejections = rows("rejections.jsonl")
        self.fills = rows("fills.jsonl")
        self.quotes = rows("quotes.jsonl")
        self.system = rows("system.jsonl")
        self.equity = rows("equity.jsonl")
        sp = os.path.join(root, "state.json")
        self.state = json.load(open(sp)) if os.path.exists(sp) else {}
        self.blotter = self.state.get("blotter") or []
        self.closed = self.state.get("closed") or []
        self.chain = engine.verify_report(log)

    def posts(self, symbol=None):
        return [c for c in self.calls if c[0] == "POST" and (symbol is None or c[2].get("symbol") == symbol)]

    def deletes(self, order_id=None):
        return [c for c in self.calls if c[0] == "DELETE" and (order_id is None or c[1].endswith(order_id))]

    def call_index(self, method, pred):
        for i, c in enumerate(self.calls):
            if c[0] == method and pred(c):
                return i
        return -1


def run_case(name, scen, engine=None):
    """Run one scenario through engine.main() and return its Artifacts."""
    engine = engine or load_engine()
    root = tempfile.mkdtemp(prefix="replay-%s-" % name)
    os.makedirs(os.path.join(root, "log"), exist_ok=True)
    at = datetime.fromisoformat(scen["at"]).replace(tzinfo=ET)
    today = at.strftime("%Y-%m-%d")

    json.dump(scen["config"], open(os.path.join(root, "config.json"), "w"))
    json.dump(scen.get("state") or {}, open(os.path.join(root, "state.json"), "w"))
    json.dump({"date": today, "base": scen.get("vol_base") or {}},
              open(os.path.join(root, "vol_base.json"), "w"))
    if scen.get("state", {}).get("session_date") is None and scen.get("state"):
        st = json.load(open(os.path.join(root, "state.json")))
        st["session_date"] = today
        json.dump(st, open(os.path.join(root, "state.json"), "w"))

    broker = FakeBroker(scen)
    saved = {}
    patch = {
        "BASE": root,
        "LOG": os.path.join(root, "log"),
        "STATE_PATH": os.path.join(root, "state.json"),
        "CONFIG_PATH": os.path.join(root, "config.json"),
        "LOCK_PATH": os.path.join(root, "engine.lock"),
        "HEAD_PATH": os.path.join(root, "log", "head.json"),
        "Api": lambda: broker,
        "now_et": lambda: at,
        "time": types.SimpleNamespace(sleep=lambda s: None, time=lambda: 1765400000.0),
    }
    for k, v in patch.items():
        saved[k] = getattr(engine, k)
        setattr(engine, k, v)
    out = io.StringIO()
    err = None
    try:
        with contextlib.redirect_stdout(out):
            engine.main()
    except Exception as e:
        import traceback
        err = "%s: %s\n%s" % (type(e).__name__, e, traceback.format_exc()[-1200:])
    finally:
        for k, v in saved.items():
            setattr(engine, k, v)
    art = Artifacts(root, engine, broker, out.getvalue())
    art.error = err
    art.scenario = scen
    return art


def run_checks(art, checks):
    results = []
    for desc, fn in checks:
        try:
            ok, detail = fn(art)
        except Exception as e:
            ok, detail = False, "check raised %s: %s" % (type(e).__name__, e)
        results.append({"check": desc, "ok": bool(ok), "detail": detail})
    return results


def main(argv):
    import scenarios
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        print("scenarios: " + ", ".join(sorted(scenarios.SCENARIOS)))
        return 0
    name = argv[0]
    if name not in scenarios.SCENARIOS:
        print("unknown scenario %r; known: %s" % (name, ", ".join(sorted(scenarios.SCENARIOS))))
        return 2
    scen, checks = scenarios.SCENARIOS[name]
    art = run_case(name, scen)
    if art.error:
        print("ENGINE ERROR: %s" % art.error)
    res = run_checks(art, checks)
    for r in res:
        print("%s  %s" % ("PASS" if r["ok"] else "FAIL", r["check"]))
        if r["detail"]:
            print("      %s" % r["detail"])
    print("chain: %s  head %s  records %d/%d"
          % ("verified" if art.chain["ok"] else "BROKEN", art.chain["head"],
             art.chain["records_in_head_chain"], art.chain["total_records"]))
    bad = [r for r in res if not r["ok"]]
    shutil.rmtree(art.root, ignore_errors=True)
    return 0 if (not bad and not art.error and art.chain["ok"]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
