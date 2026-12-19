#!/usr/bin/env python3
"""Read the broker's resting orders and write the stop and target for each position.

Why this exists: the engine's payload carries positions without their bracket levels, so the page
had nothing to draw while four OCO pairs were resting at the broker. This reads those legs and
writes one small file the portal reads. The portal itself keeps no credential and makes no network
call; it reads the file, or says the file is not there.

    python3 broker_orders.py --accounts /etc/paper-trading/accounts.json \
        --out /var/lib/paperdesk/portal_series/broker_orders.json

The accounts file is a JSON object of account name -> credentials:

    {"A": {"key_id": "...", "secret": "...", "base": "https://paper-api.alpaca.markets"},
     "B": {"key_id": "...", "secret": "...", "base": "https://paper-api.alpaca.markets"}}

Credentials are read from that file and never written to the output, printed, or logged. The output
carries symbols, prices and counts only.

Run it from a timer during the session; it is idempotent and writes atomically, so a reader never
sees half a file. A failed account is recorded with its error and the others still write.
"""
import argparse
import json
import os
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

ET = timezone(timedelta(hours=-5))          # the session clock; EST in December
OPEN_STATES = {"new", "accepted", "pending_new", "partially_filled", "held",
               "pending_replace", "accepted_for_bidding", "calculated"}


def _num(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _get(url, key, secret, timeout):
    req = urllib.request.Request(url, headers={
        "APCA-API-KEY-ID": key,
        "APCA-API-SECRET-KEY": secret,
        "accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_orders(base, key, secret, timeout=10):
    """Open orders with their legs rolled up. `nested=true` is what puts the OCO legs in `legs`."""
    base = str(base).rstrip("/")
    url = base + "/v2/orders?" + urllib.parse.urlencode(
        {"status": "open", "nested": "true", "limit": 500, "direction": "desc"})
    return _get(url, key, secret, timeout)


def held_legs(base, key, secret, symbol, timeout=10):
    """A leg that is `held` is not `open`, so a stop can be missing from the first read. Ask again
    for that symbol across every status and keep the live ones."""
    base = str(base).rstrip("/")
    url = base + "/v2/orders?" + urllib.parse.urlencode(
        {"status": "all", "nested": "true", "symbols": symbol, "limit": 50, "direction": "desc"})
    return [o for o in (_get(url, key, secret, timeout) or [])
            if str(o.get("status") or "").lower() in OPEN_STATES]


def levels_from_orders(orders):
    """symbol -> the exit levels resting at the broker.

    An exit is a stop leg and a limit leg. A bracket or OCO parent carries both under `legs`; a
    plain sell stop or sell limit carries its own price. Each level keeps the side it was sent on,
    so the portal can ignore a leg that would close a position of the other side.
    """
    out = {}
    for order in orders or []:
        if not isinstance(order, dict):
            continue
        if str(order.get("status") or "").lower() not in OPEN_STATES:
            continue
        legs = [l for l in (order.get("legs") or []) if isinstance(l, dict)]
        # An OCO parent carries the limit in its own limit_price and the stop in a child leg, so the
        # parent is read beside its legs, not instead of them. A buy is an entry, never an exit level.
        for leg in ([order] + legs):
            symbol = leg.get("symbol") or order.get("symbol")
            if not symbol:
                continue
            if str(leg.get("side") or "").lower() == "buy":
                continue
            kind = str(leg.get("type") or "").lower()
            if kind in ("stop", "stop_limit"):
                slot, price = "stop", _num(leg.get("stop_price"))
            elif kind == "limit":
                slot, price = "target", _num(leg.get("limit_price"))
            else:
                continue                      # a market order rests for no price: nothing to draw
            if price is None:
                continue
            row = out.setdefault(symbol, {"stop": None, "target": None, "legs": 0,
                                          "stop_side": None, "target_side": None,
                                          "stop_qty": None, "target_qty": None,
                                          "runner": False, "runner_qty": None,
                                          "order_class": order.get("order_class")})
            row[slot] = price
            _q = _num(leg.get("qty"))
            if _q is not None:
                row[slot + "_qty"] = (row.get(slot + "_qty") or 0) + _q
            row[slot + "_side"] = str(leg.get("side") or order.get("side") or "").lower() or None
            if not (leg is order and legs):
                # the parent is read beside its legs, not counted as one: an OCO pair is two legs
                row["legs"] = int(row["legs"]) + 1
    for row in out.values():
        # a stop with no limit beside it is a runner: no target by design, not a missing one. A stop
        # that covers more shares than the limit does leaves the rest running the same way.
        stop_qty = row.get("stop_qty")
        target_qty = row.get("target_qty")
        row["runner"] = bool(row.get("stop") is not None and row.get("target") is None)
        if (row.get("stop") is not None and row.get("target") is not None
                and stop_qty is not None and target_qty is not None and stop_qty > target_qty):
            row["runner_qty"] = stop_qty - target_qty
    return out


def snapshot(accounts, timeout=10, fetch=None):
    """Build the document the portal reads. One account failing does not stop the others."""
    fetch = fetch or fetch_orders
    doc = {"asof": datetime.now(timezone.utc).astimezone(ET).strftime("%Y-%m-%d %H:%M:%S ET"),
           "source": "broker", "accounts": {}}
    for name in sorted(accounts):
        cfg = accounts.get(name) or {}
        try:
            orders = fetch(cfg.get("base"), cfg.get("key_id"), cfg.get("secret"), timeout)
            levels = levels_from_orders(orders)
            # a held leg is not `open`; look again for any symbol whose stop or target is missing
            for symbol in [s for s, row in levels.items() if row["stop"] is None or row["target"] is None]:
                try:
                    more = held_legs(cfg.get("base"), cfg.get("key_id"), cfg.get("secret"), symbol, timeout)
                except Exception:
                    continue
                for sym, row in levels_from_orders(more).items():
                    if sym != symbol:
                        continue
                    for slot in ("stop", "target"):
                        if row[slot] is not None:
                            levels[symbol][slot] = row[slot]
                            levels[symbol][slot + "_side"] = row[slot + "_side"]
                            levels[symbol]["legs"] = max(int(levels[symbol]["legs"]), int(row["legs"]))
            doc["accounts"][name] = {"levels": levels, "open_orders": len(orders or []), "error": None}
        except Exception as exc:
            doc["accounts"][name] = {"levels": {}, "open_orders": None,
                                     "error": "%s: %s" % (type(exc).__name__, exc)}
    return doc


def write(path, doc):
    folder = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".broker_orders.", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(description="write the broker's resting stop and target per symbol")
    ap.add_argument("--accounts", required=True, help="JSON file of account name -> credentials")
    ap.add_argument("--out", required=True, help="where the portal reads the snapshot")
    ap.add_argument("--timeout", type=int, default=10)
    args = ap.parse_args(argv)
    with open(args.accounts) as f:
        accounts = json.load(f)
    doc = snapshot(accounts, args.timeout)
    write(args.out, doc)
    for name, row in sorted(doc["accounts"].items()):
        if row["error"]:
            print("%s: FAILED %s" % (name, row["error"]), file=sys.stderr)
        else:
            print("%s: %d open orders, levels for %s"
                  % (name, row["open_orders"], ", ".join(sorted(row["levels"])) or "no symbol"))
    print("wrote %s at %s" % (args.out, doc["asof"]))
    return 0 if any(not r["error"] for r in doc["accounts"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
