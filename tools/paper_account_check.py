#!/usr/bin/env python3
"""The two checks on a real paper account, and nothing else.

Neither can be settled without a broker. The fake holds shares for open sell legs because that is
what Alpaca does, and GR-8's question - what a bracket's legs do when a partly filled parent is
cancelled - is a fact about Alpaca that no fake can answer.

  entry-flatten   an entry that fills, then `flatten_all()`. It must end with zero positions and
                  zero open orders at the broker.
  partial-cancel  a bracket parent filled in part and then cancelled. What happens to its legs is
                  recorded as the broker reports it, not as we hope.

Keys come from the environment or a file, never from an argument, and the script refuses by name when
it has none - a check that silently did nothing is worse than one that did not run.

    export ALPACA_KEY_ID=... ALPACA_SECRET_KEY=...
    python3 tools/paper_account_check.py entry-flatten --symbol AAPL --qty 1
    python3 tools/paper_account_check.py partial-cancel --symbol AAPL --qty 200

    # or the same keys in the file the engine reads for an account:
    python3 tools/paper_account_check.py entry-flatten --creds /opt/pt-sessions/current/creds_a.json

Both print one JSON object with every order id involved, so the register can carry them. Nothing is
written to the repository, and no key is ever printed.

THREE THINGS THIS SCRIPT LEARNED THE HARD WAY, AND WHY THEY ARE ASSERTIONS HERE

  A broker read that fails is not a flat account. `/v2/positions` answering 500, timing out, or
  answering 200 with something that is not a list used to be read as "no positions", which made the
  check pass while the shares were still there. Every read below either returns the broker's list or
  raises `ReadFailed`, and a failed read is a failed check.

  `status=open` does not return orders in `held`, and a bracket's legs sit in `held`. Checked against
  paper-api on 2026-12-13: a bracket parent with a held take-profit and a held stop came back from
  `GET /v2/orders?status=open` as the parent alone; `status=all` returned all three. Anything that
  counts open orders therefore reads `status=all` and filters, or it cannot see a resting leg.

  A run must leave the account as it found it. `partial-cancel` posts one parent (the account is
  named "A" so the split path is not taken), and both checks end by cancelling what is left and
  selling what is held, then reading the account back. An order left working would still be working
  in the next session.

THE MARKER, AND WHY A PASS THAT IS NOT WRITTEN DOWN IS NOT A PASS

  A passing run writes $PT_HOME/paper_check_<YYYY-MM-DD>.json, the date taken in New York because
  that is the session's timezone:

      {"date": "2026-12-14", "pass": true, "tree_hash": "<digest>", "account_id": "PA35T23XZ",
       "checked_at": "2026-12-14T14:30:52+00:00"}

  The engine's entry path reads that file before it will submit anything, so the file is the gate and
  the exit code is only a convenience for whoever ran it. Written on pass only, to a temporary name
  and renamed, so a reader never sees half a file. A failing run writes nothing, and any marker
  already there for the date is deleted before the check starts: an earlier pass must not outlive a
  later failure. If the marker cannot be written or does not read back as a pass for today, the run
  is not a pass. `tree_hash` is a sha256 over monday/*.py and tools/*.py and is informational only -
  the deployed tree is a directory copy, not a git checkout, and nothing refuses on it.

IF THE FIRST TRY FAILS, IT TRIES AGAIN BY ITSELF (SPEC v11 §7.15, 15 December 2026)

  On 15 December the 09:30:30 run's one-share AAPL limit stayed `new` for its whole 90 s at the
  open and was cancelled, so no marker was written and the gate held both accounts out of the market
  until someone started the unit again by hand at 09:40. One unfilled order at the open is a fact
  about the open, not about the account, and it must not cost the day.

  With `--retry-until HH:MM` (New York time) a failed run is tried again, `--retry-every` seconds
  after it ended, until one passes or the deadline comes. The deadline is the earlier of that flag
  and the last entry minute of today's session (`flat_by` minus twenty minutes, read from
  `$PT_HOME/state.json` when it names today), so a half day stops at 12:30. Each try is one complete
  run of the check as described below - the marker removed first, written on pass only - so a retry
  cannot pass on less evidence than the first try. Every try is written as one line to
  `$PT_HOME/paper_check_tries_<YYYY-MM-DD>.jsonl` and printed to the journal. Missing keys stop the
  retries at once: that is a refusal about the box, and a minute later it is still true.

  The gate itself is unchanged: the engine reads the marker every minute, so the first minute after a
  retry passes is the first minute entries may open.

WHEN THIS CAN RUN, AND WHY IT CANNOT RUN BESIDE A SESSION

  On an otherwise flat account, before the session's first entry - at 09:30:30 for a 09:30 open,
  since the entry window does not open until 09:39. Both checks refuse outright if the account holds
  a position, and post nothing.

  The verdict is account-wide even though every action is symbol-scoped: the check fails if the
  account holds any position or any live order afterwards, including ones it did not create. That is
  what makes it a proof - an account that ends empty is an account that ends empty - and it is also
  why it cannot be run in the middle of a session: a legitimate engine position fails it. Run it
  before the first entry, or not at all.
"""
import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.accounts import Account, AlpacaClient, ET, READINESS_TAG  # noqa: E402

PAPER = "https://paper-api.alpaca.markets"
CFG = {"start_capital": 100000.0, "daily_stop_pct": 2.0, "position_pct": 20.0,
       "max_positions": 2, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "entry_limit_floor_cents": 1,
       "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3, "time_in_force": "day",
       "commission_per_share": 0.005, "slippage_pct": 0.02, "cooldown_minutes": 30}

# The statuses that mean the broker will never act on an order again. Everything else is live,
# including `held` (a bracket's legs rest there), `calculated`, `queued`, `accepted_for_bidding`,
# `suspended` and any status Alpaca adds next. A whitelist of live states misses the next one; a
# blacklist of terminal ones fails in the safe direction.
TERMINAL_STATES = ("filled", "canceled", "expired", "replaced", "done_for_day", "rejected",
                   "stopped", "calculated")
# `calculated` is in the list on the broker's own wording: "the order has been completed for the day
# (either filled or done for day), but remaining settlement calculations are still pending", and no
# further updates occur. `suspended` is not terminal - the order is still there and not eligible to
# trade - so it stays live. Source: docs.alpaca.markets/docs/orders-at-alpaca, checked 2026-12-13.


def is_live(status):
    """True unless the broker says the order is finished. An unreadable status counts as live."""
    return str(status or "").strip().lower() not in TERMINAL_STATES


# ---------------------------------------------------------------- the marker the entry gate reads
MARKER_PREFIX = "paper_check_"


def today_et():
    """The session date, in the timezone the session runs in."""
    return datetime.now(ET).strftime("%Y-%m-%d")


def marker_path(home, day):
    return os.path.join(home, "%s%s.json" % (MARKER_PREFIX, day))


def remove_marker(home, day):
    """Absence is the refusal, so a marker from an earlier run must not survive this one starting."""
    try:
        os.unlink(marker_path(home, day))
        return True
    except OSError:
        return False


def tree_hash(root=ROOT):
    """A digest of the code this check ran against, and nothing that anything refuses on.

    sha256 over the name and bytes of every monday/*.py and tools/*.py, in sorted order. It is a
    directory hash, not a git object, because the deployed tree is a plain copy and `git rev-parse`
    answers nothing there. Informational only: the gate refuses on the marker existing, its date
    being today's and its pass being true. None if the files cannot be read - and a None here never
    fails the check.
    """
    h = hashlib.sha256()
    try:
        for sub in ("monday", "tools"):
            d = os.path.join(root, sub)
            for name in sorted(os.listdir(d)):
                if not name.endswith(".py"):
                    continue
                path = os.path.join(d, name)
                if not os.path.isfile(path):
                    continue
                h.update(name.encode())
                with open(path, "rb") as f:
                    h.update(f.read())
        return h.hexdigest()
    except Exception:                                             # noqa: BLE001
        return None


def account_id(client):
    """The broker's own account number, so a marker names the account it is about."""
    code, body = client.get("/v2/account")
    if code == 200 and isinstance(body, dict):
        return body.get("account_number") or body.get("id")
    return None


def write_marker(home, day, acct):
    """Write the pass, atomically, and return what was written.

    The file is the gate: the engine's entry path reads it before it will submit anything, so a
    check that passed and did not write it has gated nothing. Written to a temporary name and
    renamed, so a reader never sees half a file.
    """
    doc = {"date": day, "pass": True, "tree_hash": tree_hash(), "account_id": acct,
           "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path = marker_path(home, day)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return doc, path


class NoKeys(RuntimeError):
    """The check cannot run here, and says so by name rather than passing quietly."""


class ReadFailed(RuntimeError):
    """The broker did not answer, or answered something that is not the shape we asked for."""


def keys(args):
    """(key_id, secret) from the flags, the environment, or a creds file - or NoKeys."""
    if args.creds:
        try:
            with open(args.creds) as f:
                doc = json.load(f)
        except Exception as e:
            raise NoKeys("cannot read --creds %s: %s" % (args.creds, e))
        kid = doc.get("key_id") or doc.get("username")
        sec = doc.get("secret") or doc.get("password")
        if kid and sec:
            return kid, sec
        raise NoKeys("--creds %s carries no key_id and secret" % args.creds)
    kid = os.environ.get("ALPACA_KEY_ID") or os.environ.get("APCA_API_KEY_ID")
    sec = os.environ.get("ALPACA_SECRET_KEY") or os.environ.get("APCA_API_SECRET_KEY")
    if kid and sec:
        return kid, sec
    raise NoKeys("no Alpaca keys: set ALPACA_KEY_ID and ALPACA_SECRET_KEY, "
                 "or pass --creds <creds_a.json>")


def account(args, name="A"):
    """The engine's own Account over a real client. The name is "A" so `enter` posts one bracket.

    It is not cosmetic: `Account.enter` splits into two parents for any name that is not "A", and a
    second parent the check does not know about is an order left working at the broker.
    """
    kid, sec = keys(args)
    client = AlpacaClient(kid, sec, base=args.base)
    log = lambda name, rec: None                                   # noqa: E731  no chain here
    return Account(name, client, dict(CFG), None, log), client


def _list(client, path, params, what):
    """A list from the broker, or ReadFailed. Never an empty list standing in for an error."""
    code, rows = client.get(path, params)
    if code != 200:
        raise ReadFailed("%s: http %s %s" % (what, code, str(rows)[:200]))
    if not isinstance(rows, list):
        raise ReadFailed("%s: http 200 but not a list: %s" % (what, str(rows)[:200]))
    return rows


def positions(client):
    return _list(client, "/v2/positions", None, "positions")


def open_orders(client):
    """Every order the broker can still act on. Read with status=all, because status=open cannot
    see `held` and a bracket's legs rest in `held`."""
    rows = _list(client, "/v2/orders", {"status": "all", "limit": 500}, "open orders")
    return [o for o in rows if is_live(o.get("status"))]


def held(client):
    return [(p.get("symbol"), p.get("qty")) for p in positions(client)]


def order_row(o):
    return {"id": o.get("id"), "symbol": o.get("symbol"), "side": o.get("side"),
            "type": o.get("type"), "qty": o.get("qty"), "status": o.get("status"),
            "order_class": o.get("order_class")}


def quote(client, sym):
    code, body = client.get("/v2/stocks/%s/snapshot" % sym, {"feed": "sip"}, data=True)
    if code != 200 or not isinstance(body, dict):
        raise ReadFailed("no snapshot for %s: http %s %s" % (sym, code, str(body)[:200]))
    lq = body.get("latestQuote") or {}
    return {"bid": float(lq.get("bp") or 0), "ask": float(lq.get("ap") or 0),
            "bid_size": int(lq.get("bs") or 0), "ask_size": int(lq.get("as") or 0)}


def legs_of(client, order_id):
    """The parent's legs as the broker reports them, and the ones it would not report."""
    code, o = client.get("/v2/orders/%s" % order_id)
    if code != 200 or not isinstance(o, dict):
        raise ReadFailed("order %s: http %s %s" % (order_id, code, str(o)[:200]))
    legs, unread = [], []
    for leg in (o.get("legs") or []):
        lid = leg.get("id")
        lcode, lo = client.get("/v2/orders/%s" % lid)
        if lcode != 200 or not isinstance(lo, dict):
            unread.append({"id": lid, "http": lcode})
            continue
        legs.append({"id": lid, "type": lo.get("type"), "side": lo.get("side"),
                     "qty": lo.get("qty"), "status": lo.get("status"),
                     "filled_qty": lo.get("filled_qty")})
    return legs, unread


def flatten_symbol_with_the_engine(acc, client, sym, ids, reason="paper_check"):
    """`Account.flatten_all`, restricted to one symbol: the same two engine calls, in the same order.

    flatten_all() re-reads the account and liquidates everything it finds, so a position that appears
    between a guard and the call is sold - it is not atomic with any check made before it. This runs
    the identical engine path (cancel the working orders, refresh, exit what is held) for the symbol
    the check entered and nothing else, which leaves the race nothing to sell.
    """
    # only the ids this check posted: `cancel_all()` on its own walks acc.pending, which is safe only
    # while nothing else ever puts an order there. Passing the ids makes it true by construction.
    acc.cancel_all(reason, only=ids)
    acc.refresh()
    held_now = acc.held().get(sym)
    out = []
    if held_now:
        out.append(acc.exit_position(sym, "flat before the close", "time", qty=held_now.get("qty")))
    acc.refresh()
    return out


def flatten_symbol(client, sym, tries=12, delay=0.5):
    """Leave nothing working and nothing held for one symbol, and say what was done."""
    done = {"cancelled": [], "unconfirmed": [], "sold": None, "errors": []}
    for o in open_orders(client):
        if o.get("symbol") != sym:
            continue
        code, _body = client.delete("/v2/orders/%s" % o.get("id"))
        if code not in (200, 204):
            done["errors"].append({"id": o.get("id"), "cancel_http": code})
            continue
        done["cancelled"].append(o.get("id"))
    for _ in range(tries):
        still = [o for o in open_orders(client) if o.get("symbol") == sym]
        held_now = [p for p in positions(client) if p.get("symbol") == sym]
        if not still and not held_now:
            break
        if not still and held_now:
            qty = int(float(held_now[0].get("qty") or 0))
            if qty > 0:
                code, resp = client.post("/v2/orders", {
                    "symbol": sym, "qty": str(qty), "side": "sell", "type": "market",
                    "time_in_force": "day", "extended_hours": False,
                    "client_order_id": "pc-%s-%d" % (sym, int(time.time() * 1000))})
                done["sold"] = (resp or {}).get("id") if code in (200, 201) else None
                if code not in (200, 201):
                    done["errors"].append({"sell_http": code, "resp": str(resp)[:200]})
        time.sleep(delay)
    done["still_live"] = [order_row(o) for o in open_orders(client) if o.get("symbol") == sym]
    done["still_held"] = [(p.get("symbol"), p.get("qty")) for p in positions(client)
                          if p.get("symbol") == sym]
    done["clean"] = not done["still_live"] and not done["still_held"]
    return done


def wait_for_status(acc, order_id, want, timeout):
    """Poll the order until it reaches one of `want`, and return the last thing the broker said."""
    deadline = time.time() + timeout
    o, status = None, None
    while time.time() < deadline:
        o, _code = acc.read_order(order_id)
        status = (o or {}).get("status")
        if status in want:
            return o, status
        time.sleep(1)
    return o, status


def check_entry_flatten(args):
    """An entry fills, `flatten_all()` runs, and the broker must hold nothing and owe nothing."""
    acc, client = account(args)
    sym = args.symbol
    out = {"check": "entry-flatten", "symbol": sym, "qty": args.qty,
           "base": args.base, "order_ids": [], "leg_ids": [], "filled": False,
           "flatten_posted": [], "reasons": []}
    busy = held(client)
    if busy:
        # this check enters, flattens the WHOLE account and requires it to end empty. Beside a live
        # session it would flatten positions it did not open, so it refuses instead of running.
        out["refused_because_not_flat"] = busy
        out["refused"] = ("the account is not flat (%s): a flatten here would sell shares this "
                          "check did not buy" % (busy,))
        out["reasons"].append(out["refused"])
        out["ran"] = False
        out["pass"] = False
        return out
    q = quote(client, sym)
    out["quote"] = q
    out["account_id"] = account_id(client)
    res = acc.enter(sym, q["ask"], {"rank": 1, "cond": {}}, qty=args.qty, tag=READINESS_TAG)
    parent = res.get("order_id")
    out["order_ids"].append(parent)
    if not res.get("ok"):
        out["reasons"].append("the entry was not accepted: %s" % (res.get("reason") or res.get("record", {}).get("http")))
        out["pass"] = False
        return out
    o, status = wait_for_status(acc, parent, ("filled", "canceled", "rejected", "expired"), args.wait)
    out["entry_status"] = status
    out["filled"] = status == "filled"
    legs, unread = legs_of(client, parent)
    out["legs_at_entry"] = legs
    out["legs_unread_at_entry"] = unread
    out["leg_ids"] = [l["id"] for l in legs]
    acc.refresh()
    out["pending_order_ids_before_flatten"] = [p.get("order_id") for p in acc.pending]
    out["position_before_flatten"] = held(client)
    if not out["filled"]:
        out["reasons"].append("the entry did not fill inside %ss (status %s), so there is nothing to "
                              "flatten and this check proves nothing" % (args.wait, status))
    if not out["position_before_flatten"]:
        out["reasons"].append("the broker holds no position after the entry: nothing to flatten")
    flat = flatten_symbol_with_the_engine(acc, client, sym, [parent], "paper_check")
    out["flatten_scope"] = sym
    out["flatten"] = flat
    out["flatten_posted"] = [r.get("order_id") for r in flat if r and r.get("order_id")]
    out["order_ids"] += out["flatten_posted"]
    if out["position_before_flatten"] and not out["flatten_posted"]:
        out["reasons"].append("flatten_all() posted nothing: a position was held and no sell went out")
    time.sleep(2)
    out["positions_after"] = held(client)
    out["open_orders_after"] = [order_row(o) for o in open_orders(client)]
    out["order_ids"] += [o["id"] for o in out["open_orders_after"]]
    if out["positions_after"]:
        out["reasons"].append("the account still holds %s, which this check did not leave open"
                              % (out["positions_after"],))
    if out["open_orders_after"]:
        out["reasons"].append("the account still has %d open order(s)" % len(out["open_orders_after"]))
    out["pass"] = bool(out["filled"] and out["position_before_flatten"] and out["flatten_posted"]
                       and not out["positions_after"] and not out["open_orders_after"])
    return out


def check_partial_cancel(args):
    """A bracket parent filled in part, then cancelled: what the broker does with its legs."""
    acc, client = account(args)
    sym = args.symbol
    out = {"check": "partial-cancel", "symbol": sym, "base": args.base, "order_ids": [],
           "leg_ids": [], "partial": False, "reasons": []}
    busy = held(client)
    if busy:
        out["refused_because_not_flat"] = busy
        out["refused"] = "the account is not flat (%s): refusing rather than trading beside a session" % (busy,)
        out["reasons"].append(out["refused"])
        out["ran"] = False
        out["pass"] = False
        return out
    q = quote(client, sym)
    out["account_id"] = account_id(client)
    equity, _cash = acc.refresh()
    # a size larger than what is offered at the ask, so the fill is partial by construction - but not
    # so large that the order is refused for buying power, which would prove nothing
    wanted = args.qty or max(2, (q.get("ask_size") or 0) + 1)
    cap = int((equity * 0.20) // q["ask"]) if q.get("ask") else wanted
    qty = max(2, min(wanted, cap)) if cap >= 2 else wanted
    out.update({"qty": qty, "quote": q, "equity": equity,
                "partial_by_construction": bool(q.get("ask_size") and qty > q["ask_size"])})
    res = acc.enter(sym, q["ask"], {"rank": 1, "cond": {}}, qty=qty, tag=READINESS_TAG)
    parent = res.get("order_id")
    out["order_ids"].append(parent)
    if not res.get("ok"):
        out["reasons"].append("the entry was not accepted: %s" % (res.get("reason") or res.get("record", {}).get("http")))
        out["pass"] = False
        return out
    deadline = time.time() + args.wait
    filled, status = 0.0, None
    while time.time() < deadline:
        o, _code = acc.read_order(parent)
        status = (o or {}).get("status")
        filled = float((o or {}).get("filled_qty") or 0)
        if filled > 0 and status in ("partially_filled", "filled", "canceled"):
            break
        if status in ("canceled", "rejected", "expired"):
            break
        time.sleep(1)
    out["partial"] = 0 < filled < qty
    out["status_before_cancel"] = status
    out["filled_before_cancel"] = filled
    legs, unread = legs_of(client, parent)
    out["legs_before_cancel"] = legs
    out["leg_ids"] = [l["id"] for l in legs]
    code, _body = client.delete("/v2/orders/%s" % parent)
    out["cancel_http"] = code
    time.sleep(2)
    after, _code = acc.read_order(parent)
    out["parent_after_cancel"] = {"status": (after or {}).get("status"),
                                  "filled_qty": (after or {}).get("filled_qty")}
    legs_after, unread_after = [], []
    for leg in legs:
        lcode, lo = client.get("/v2/orders/%s" % leg["id"])
        if lcode != 200 or not isinstance(lo, dict):
            unread_after.append({"id": leg["id"], "http": lcode})
            continue
        legs_after.append({"id": leg["id"], "type": lo.get("type"), "qty": lo.get("qty"),
                           "status": lo.get("status")})
    out["legs_after_cancel"] = legs_after
    out["legs_unread"] = unread_after
    # the fact the engine needs. A leg we could not read is UNKNOWN, never "not live": an empty list
    # here would be read as "the broker released the shares", which is the opposite of evidence.
    out["legs_still_live"] = (None if unread_after else
                              [l for l in legs_after if is_live(l.get("status"))])
    if unread_after:
        out["reasons"].append("could not read %d leg(s) after the cancel: legs_still_live is unknown"
                              % len(unread_after))
    if not out["partial"]:
        out["reasons"].append("no partial fill was observed (filled %s of %s), so the legs were never "
                              "in the state this check is about" % (filled, qty))
    out["positions_after"] = held(client)
    out["open_orders_after"] = [order_row(o) for o in open_orders(client) if o.get("symbol") == sym]
    out["cleanup"] = flatten_symbol(client, sym)
    out["order_ids"] += [x for x in out["cleanup"]["cancelled"]]
    if out["cleanup"].get("sold"):
        out["order_ids"].append(out["cleanup"]["sold"])
    out["clean"] = bool(out["cleanup"].get("clean"))
    if not out["clean"]:
        out["reasons"].append("the account was not left clean: %s" % (out["cleanup"],))
    out["pass"] = bool(out["partial"] and not unread_after and out["clean"])
    out["what_this_records"] = ("whether a partly filled bracket's legs survive the cancel of the "
                                "parent: legs_still_live names them when they do, and is null when a "
                                "leg could not be read")
    return out


def run(args):
    fn = check_entry_flatten if args.check == "entry-flatten" else check_partial_cancel
    day = today_et()
    home = getattr(args, "home", None) or os.environ.get("PT_HOME")
    # A2B-14: the marker for today goes first, before ANYTHING is attempted - including the key
    # read. A missing key is not a verdict about the account, which is why this used to sit after
    # `keys()`; but a run that did not run must not leave an earlier pass where the entry gate reads
    # it, and a rerun without keys is exactly that run. Absence is the refusal.
    if home:
        remove_marker(home, day)
    keys(args)
    try:
        out = fn(args)
    except NoKeys:
        raise
    except ReadFailed as e:
        out = {"check": args.check, "pass": False, "reasons": []}
        out["error"] = str(e)
        out["reasons"].append("the broker did not answer a read this check needs: %s" % e)
    except Exception as e:                                        # noqa: BLE001
        out = {"check": args.check, "pass": False, "reasons": []}
        out["error"] = "%s: %s" % (type(e).__name__, e)
        out["reasons"].append("the check raised before it could finish: %s" % out["error"])
    out.setdefault("reasons", [])
    out["session_date"] = day
    out["marker_path"] = marker_path(home, day) if home else None
    if out.get("pass"):
        # a pass is only a pass once it is written down where the gate can read it
        if not home:
            out["pass"] = False
            out["reasons"].append("no PT_HOME (and no --home): a pass that writes no marker gates "
                                  "nothing, so this is not a pass")
        elif not out.get("account_id"):
            out["pass"] = False
            out["reasons"].append("the broker's account number could not be read: a marker that "
                                  "does not name an account is not evidence")
        else:
            try:
                doc, path = write_marker(home, day, out["account_id"])
                with open(path) as f:
                    back = json.load(f)
                if back.get("pass") is not True or back.get("date") != day:
                    raise RuntimeError("the marker did not read back as a pass for %s" % day)
                out["marker"] = {"path": path, "date": doc["date"], "tree_hash": doc["tree_hash"],
                                 "account_id": doc["account_id"], "checked_at": doc["checked_at"]}
            except Exception as e:                                # noqa: BLE001
                out["pass"] = False
                out["reasons"].append("the pass could not be recorded: %s" % e)
                if home:
                    remove_marker(home, day)
    out.setdefault("ran", True)
    out["ok"] = bool(out.get("pass"))     # ok means the check passed. A run that failed is not ok.
    return out


# ------------------------------------------------------------- SPEC v11 §7.15: try again until it passes
TRIES_PREFIX = "paper_check_tries_"


def now_et():
    """The wall clock in New York. A function, so a test can move it."""
    return datetime.now(ET)


def tries_path(home, day):
    return os.path.join(home, "%s%s.jsonl" % (TRIES_PREFIX, day))


def _hhmm_minutes(hhmm):
    hh, mm = str(hhmm).split(":")[:2]
    return int(hh) * 60 + int(mm)


def session_entry_end(home, day):
    """The last entry minute of today's session from `$PT_HOME/state.json`, or None.

    The engine's pre-open writes `flat_by` from the calendar (15:50 on a full day, 12:40 on a half
    day). A state file for another day, or one that cannot be read, says nothing about today.
    """
    if not home:
        return None
    try:
        with open(os.path.join(home, "state.json")) as f:
            st = json.load(f)
    except Exception:                                             # noqa: BLE001
        return None
    if not isinstance(st, dict) or str(st.get("session_date") or "") != str(day) or not st.get("flat_by"):
        return None
    try:
        from monday.signals import entry_end_hhmm
        return entry_end_hhmm(st["flat_by"])
    except Exception:                                             # noqa: BLE001
        return None


def retry_deadline(args, home, day):
    """The earlier of `--retry-until` and the session's own last entry minute, as HH:MM."""
    cands = [c for c in (getattr(args, "retry_until", None), session_entry_end(home, day)) if c]
    if not cands:
        return None
    m = min(_hhmm_minutes(c) for c in cands)
    return "%02d:%02d" % (m // 60, m % 60)


def record_try(home, day, n, out, at):
    """One line per try, beside the marker. A line that cannot be written does not stop the retries."""
    row = {"try": n, "at": at.isoformat(timespec="seconds"), "pass": bool(out.get("pass")),
           "refused": out.get("refused"), "entry_status": out.get("entry_status"),
           "order_ids": out.get("order_ids"), "reasons": out.get("reasons"),
           "error": out.get("error")}
    print(json.dumps({"paper_check_try": row}, sort_keys=True), file=sys.stderr, flush=True)
    if not home:
        return row
    try:
        with open(tries_path(home, day), "a") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError:
        pass
    return row


def run_until_pass(args, sleep=None):
    """`run(args)` until it passes or the deadline comes; the last run's result, with the tries named.

    Without `--retry-until` this is exactly one `run`. NoKeys is raised on the first try and never
    retried.
    """
    sleep = sleep or time.sleep
    day = today_et()
    home = getattr(args, "home", None) or os.environ.get("PT_HOME")
    deadline = retry_deadline(args, home, day) if getattr(args, "retry_until", None) else None
    every = max(1.0, float(getattr(args, "retry_every", 60) or 60))
    tries = []
    while True:
        out = run(args)
        tries.append(record_try(home, day, len(tries) + 1, out, now_et()))
        if out.get("pass") or not deadline:
            break
        if now_et().strftime("%H:%M") >= deadline or today_et() != day:
            out.setdefault("reasons", []).append(
                "gave up at %s after %d tries: the retries end at %s, the last entry minute of the "
                "session or --retry-until, whichever is earlier" % (now_et().strftime("%H:%M"),
                                                                    len(tries), deadline))
            break
        sleep(every)
        if now_et().strftime("%H:%M") >= deadline or today_et() != day:
            out.setdefault("reasons", []).append(
                "gave up at %s after %d tries: the deadline %s came during the pause"
                % (now_et().strftime("%H:%M"), len(tries), deadline))
            break
    out["tries"] = len(tries)
    out["retry_deadline"] = deadline
    if home:
        out["tries_path"] = tries_path(home, day)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("check", choices=("entry-flatten", "partial-cancel"))
    ap.add_argument("--symbol", default="AAPL")
    ap.add_argument("--qty", type=int, default=0)
    ap.add_argument("--creds", default=None, help="a creds_a.json-shaped file")
    ap.add_argument("--base", default=PAPER)
    ap.add_argument("--wait", type=float, default=30.0)
    ap.add_argument("--home", default=None,
                    help="PT_HOME, where the pass marker is written; defaults to $PT_HOME. "
                         "Without it a pass cannot be recorded, and an unrecorded pass is not a pass")
    ap.add_argument("--retry-until", default=None, metavar="HH:MM",
                    help="New York time. A failed check is tried again until it passes or this "
                         "minute (or the session's last entry minute, if earlier) comes. Without it, "
                         "one try")
    ap.add_argument("--retry-every", type=float, default=60.0,
                    help="seconds between the end of a failed try and the next (default 60)")
    args = ap.parse_args(argv)
    if args.retry_until is not None:
        try:
            _hhmm_minutes(args.retry_until)
        except Exception:                                         # noqa: BLE001
            print(json.dumps({"ok": False, "pass": False, "ran": False,
                              "refused": "--retry-until must be HH:MM, not %r" % args.retry_until},
                             indent=1))
            return 2
    if args.base != PAPER and not os.environ.get("ALPACA_ALLOW_LIVE"):
        print(json.dumps({"ok": False, "pass": False, "ran": False,
                          "refused": "not the paper endpoint: %s" % args.base}, indent=1))
        return 2
    try:
        out = run_until_pass(args)
    except NoKeys as e:
        print(json.dumps({"ok": False, "pass": False, "ran": False, "refused": str(e),
                          "check": args.check}, indent=1))
        return 2
    print(json.dumps(out, indent=1, sort_keys=True))
    if out.get("refused"):
        return 2
    return 0 if out.get("pass") else 1


if __name__ == "__main__":
    sys.exit(main())
