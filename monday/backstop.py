"""The flatten backstop: the deadline checked by the thing itself, not by a proxy.

L15 put the same lock in every writing command, so when the engine holds it the 15:50 timer exits
quietly - the engine's own loop performs the close. That removed a double flatten and introduced a
question: what proves the close ran? The engine's own records do (`close_1550` in decisions.jsonl),
but nothing checks them, and the watchdog cannot: its signal is a heartbeat older than 180 s, so its
earliest alert after a missed flatten is about 15:53, a slow engine that is still writing heartbeats
never trips it at all, and a slow engine is exactly the case where the flatten slips past 15:50 with
nothing stuck. The watchdog also cannot tell busy from stuck.

So this module checks the obligation itself, twice:

    15:51  close_1550      the flatten
    15:53  close_confirmed the 15:52 zero check, which sits behind the same lock and exits quietly too

and repeats every 60 s until 15:56, then stops, so a missing obligation alerts once and the file does
not grow. It reads decisions.jsonl and the heartbeat, and writes `alert_backstop.json`.

Three rules it does not break:
  * it never writes the chain - a backstop that writes the chain can fork it, which is the defect L15
    exists to prevent;
  * it never cancels, sells or flattens while the engine may still be closing - a second flatten
    beside a running one is the double sell L15 removed. FC-2 (SPEC v17 §7.16) is the one exception,
    and it is narrow: at its last pass, when the evidence says the account is NOT flat and the backstop
    can take the engine's lock itself (so no engine process is running), it holds the lock, cancels
    every live sell order of each long position by its group, waits for the broker to free the
    shares, and sells them at market. A backstop that only wrote "flat_incomplete" is what left 23
    CMI held overnight on 17 Dec 2026. It never buys and never touches a short;
  * it does not hold the lock while it waits - it takes it, finds it held, releases, sleeps, and then
    reads files. A backstop that sat on the lock would stop a restarted engine from starting. The
    close-out holds it only for its own few seconds.

The alert goes to a file. The delivery channels are the owner's decision 3 and are not built; on the
first session the backstop's value is the monitor reading that file, not a message to him.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

# GR-3: the deadlines follow the session, not the clock. A 13:00 session flattens at 12:50 and confirms
# at 12:52, so its backstop is due at 12:51 and 12:53 - the fixed times below are only the fallback for
# a day whose calendar could not be read, and the run says so when it uses them.
FLAT_AT = "15:51"
CONFIRM_AT = "15:53"
STOP_AFTER = "15:56"


def deadlines(home, cfg=None, day=None, now=None):
    """The backstop's three instants for this session: from state, else the calendar, else the fallback.

    `flat_by` and `confirm_by` are the day's own, computed at the pre-open from the exchange calendar.
    The backstop runs at the flatten plus a minute, the confirmation plus a minute, and stops five
    minutes after the confirmation - all derived, so an early close moves them with it.
    """
    from . import marketdata
    from . import engine as engine_mod
    state = engine_mod.load_json(os.path.join(home, "state.json"), {}) or {}
    day = day or (now or datetime.now(ET)).strftime("%Y-%m-%d")
    source = "state"
    flat_by = state.get("flat_by")
    confirm_by = state.get("confirm_by")
    opens_at = state.get("session_open")
    # the state is today's or it is not used at all. A state file left by a dead engine is exactly the
    # case these nets exist for, and trusting it on the strength of the keys alone reintroduces the
    # defect: a normal 23rd (15:50) followed by a 13:00 session would backstop at 15:51, three hours
    # after the close, and a half day followed by a normal one would flatten three hours early.
    if str(state.get("session_date") or "") != str(day):
        flat_by = confirm_by = opens_at = None
        source = "stale state (%s is not %s)" % (state.get("session_date"), day)
    if not flat_by or not confirm_by:
        source = ("%s -> calendar" % source) if source.startswith("stale") else "calendar"
        try:
            creds = engine_mod.load_json(os.path.join(home, "creds_data.json"), {}) or {}
            client = engine_mod.AlpacaClient(creds.get("key_id") or creds.get("username", ""),
                                             creds.get("secret") or creds.get("password", ""))
            hours = marketdata.session_hours(client, (now or datetime.now(ET)).strftime("%Y-%m-%d"))
            flat_by, confirm_by = hours["flat_by"], hours["confirm_by"]
            opens_at = hours.get("open")
        except Exception:
            source = source + "; calendar unreadable, fallback 15:50/15:52"
            flat_by, confirm_by = "15:50", "15:52"

    def plus(hhmm, minutes):
        hh, mm = [int(x) for x in str(hhmm).split(":")[:2]]
        total = hh * 60 + mm + int(minutes)
        return "%02d:%02d" % (total // 60, total % 60)

    return {"flat_by": flat_by, "confirm_by": confirm_by, "source": source,
            # the session's own open: the earliest moment a backstop has anything to watch. The 09:30
            # fallback is only for a day whose calendar could not be read, and it is the equity open.
            "open": opens_at or "09:30",
            "flat_at": plus(flat_by, 1), "confirm_at": plus(confirm_by, 1),
            "stop_after": plus(confirm_by, 4)}
REPEAT_SEC = 60
ALERT_FILE = "alert_backstop.json"
ACTIONS_FILE = "backstop_actions.jsonl"
# FC-2: the alerts that mean a position may have outlived the flatten
NOT_FLAT = ("flat_missing", "flat_incomplete", "confirm_failed")
SETTLE_SECONDS = 15.0
SETTLE_DELAY = 0.5

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                                   # pragma: no cover
    ET = timezone.utc


def _lines(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        pass
    except Exception:
        pass
    return out


def session_records(home, day):
    """This session's decisions.jsonl records, by the day their ts_et names.

    A record that cannot say when it happened is NOT assumed to have happened today. It used to be:
    `if not ts or ts.startswith(day)`. `close_1550` and `close_confirmed` were written with no
    `ts_et` at all, so every one ever written counted as today's - the backstop found a record and
    said nothing, from the second day onward, and the guard was satisfied by the thing it exists to
    catch. The records carry their stamp now, and an unstamped one is not evidence of anything.
    """
    recs = _lines(os.path.join(home, "log", "decisions.jsonl"))
    out = []
    for r in recs:
        ts = str(r.get("ts_et") or "")
        if ts.startswith(day):
            out.append(r)
    return out


def session_had(home, day):
    """Did this day have a session at all? (had_session, why) - read from the state the pre-open wrote.

    True only when the pre-open ran for this day and did not refuse the session. A holiday and a
    pre-open the calendar refused both leave `session_refused` (or no state for the day at all), and
    nothing is owed on either. A day whose pre-open ran and whose records are then missing is the case
    the backstop exists for.
    """
    from . import engine as engine_mod
    state = engine_mod.load_json(os.path.join(home, "state.json"), {}) or {}
    if state.get("session_date") != day:
        return False, "no pre-open for %s: nothing was owed" % day
    if state.get("session_refused"):
        return False, "the pre-open refused the session: %s" % state.get("session_refused")
    if not state.get("preopen_done"):
        return False, "the pre-open did not finish for %s" % day
    return True, "the session pre-opened"


def check(home, now, engine_holds_lock, day=None, flat_at=None, confirm_at=None):
    """The obligations this moment deserves. Pure: it reads files and decides, it writes nothing.

    The evidence is the record, not the lock. Under GR-7 the engine's process ends at the
    confirmation, so the lock is FREE every evening by design - and a free lock used to mean "the
    close timer took it and did the work, so there is nothing to backstop". After GR-7 a free lock
    means only that no engine process is running: if the engine died at 14:00 the lock is free at
    15:51, the timer may or may not have run, and a backstop that returns early here says nothing at
    the one moment it exists for. So a missing record alerts whether the lock is held or not, and the
    lock's state is reported as context.
    """
    hhmm = now.strftime("%H:%M")
    flat_at = flat_at or FLAT_AT
    confirm_at = confirm_at or CONFIRM_AT
    # FIX 6: `lock_held` was True when the engine really held the lock, and the record wrote
    # "free" for it - the alarm said free exactly when the engine was holding it and gone quiet,
    # which is the stuck case this file exists for, and said held when nothing was running. The
    # parameter is named for what it means now, so the mapping cannot be re-inverted by its name.
    lock_note = "the engine's lock is %s" % ("held" if engine_holds_lock else "free",)
    day = day or now.strftime("%Y-%m-%d")
    had, why = session_had(home, day)
    if not had:
        # a day that never had a session owes nothing: a holiday, or a pre-open the calendar refused.
        # Without this, "no records" is one condition for both, and the backstop would alert every
        # holiday - the same rule the watchdog applies with the same field, not a second rule.
        return []
    recs = session_records(home, day)
    kinds = {r.get("kind") for r in recs}
    alerts = []
    flat_rec = None
    for r in recs:
        if r.get("kind") == "close_1550":
            flat_rec = r                       # the last one is the latest
    if hhmm >= flat_at and flat_rec is None:
        alerts.append({"kind": "flat_missing", "at": now.strftime("%H:%M:%S"),
                       "detail": "there is no close_1550 record for %s, so the flatten has not run "
                                 "(%s)" % (day, lock_note),
                       "lock": "held" if engine_holds_lock else "free",
                       "obligation": "close_1550", "due_at": flat_at})
    elif flat_rec is not None:
        # the record is not the result. `close_1550` carries what each account was left holding and
        # how many orders were still working, and a record whose own payload says a position survived
        # is a failed flatten, not a completed one.
        left = {n: v for n, v in (flat_rec.get("accounts") or {}).items()
                if isinstance(v, dict)
                and (float(v.get("positions_left") or 0) > 0 or float(v.get("pending_left") or 0) > 0
                     # a record whose account could not be read is not a record of a clean flatten:
                     # `positions_left: 0` there is the last successful read, not the broker's answer
                     or v.get("positions_ok") is False)}
        if left:
            alerts.append({"kind": "flat_incomplete", "at": now.strftime("%H:%M:%S"),
                           "detail": "close_1550 for %s records a position or a working order still "
                                     "open, or an account it could not read: %r (%s)"
                                     % (day, left, lock_note),
                           "lock": "held" if engine_holds_lock else "free",
                           "obligation": "close_1550", "accounts": left})
    if hhmm >= confirm_at:
        if "close_confirmation_failed" in kinds:
            failed = [r for r in recs if r.get("kind") == "close_confirmation_failed"][-1]
            alerts.append({"kind": "confirm_failed", "at": now.strftime("%H:%M:%S"),
                           "detail": "the 15:52 confirmation ran and found the account not empty: %r"
                                     % (failed.get("problems"),),
                           "lock": "held" if engine_holds_lock else "free",
                           "obligation": "close_confirmed",
                           "problems": failed.get("problems")})
        elif "close_confirmed" not in kinds:
            alerts.append({"kind": "confirm_missing", "at": now.strftime("%H:%M:%S"),
                           "detail": "there is no close_confirmed record for %s, so the 15:52 zero "
                                     "check has not run (%s)" % (day, lock_note),
                           "lock": "held" if engine_holds_lock else "free",
                           "obligation": "close_confirmed", "due_at": confirm_at})
    return alerts


def _write(home, doc):
    path = os.path.join(home, ALERT_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def probe_lock(home, acquire):
    """Take the lock, answer whether it was free, release it. Never hold it while checking."""
    got = acquire(home)
    if got is None:
        return False
    try:
        return True
    finally:
        try:
            got.close()
        except Exception:
            pass


def refused_reason(limits, now):
    """Why this start is too early to be the backstop, or None when it is inside the session.

    The loop runs from the moment it is started to the session's stop_after, which is right for the
    12:40 timer and wrong for a unit started by a reboot: started at 03:00 it sleeps for twelve hours,
    and a process sitting in a sleep loop looks exactly like a backstop that has run and found nothing
    to do. So a start before the session opens refuses by name instead of sitting.
    """
    opens = str(limits.get("open") or "09:30")
    if now.strftime("%H:%M") < opens:
        return ("started at %s, before the session opens at %s: there is nothing to watch yet, so the "
                "backstop exits instead of sleeping until the flatten" % (now.strftime("%H:%M"), opens))
    return None


def _record(home, rec):
    """Append one record to this session's decisions.jsonl. A refusal must be visible, not silence."""
    path = os.path.join(home, "log", "decisions.jsonl")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    except Exception:
        pass


def _action(home, rec):
    """One close-out record in its own file: the backstop never appends to the engine's chain."""
    path = os.path.join(home, "log", ACTIONS_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    except Exception:
        pass
    return rec


def _clients(home):
    """One broker client per account in the session's config, as the engine builds them."""
    from . import engine as engine_mod
    cfg = engine_mod.load_json(os.path.join(home, "config.json"), {}) or {}
    out = {}
    for name, spec in (cfg.get("accounts") or {}).items():
        creds = engine_mod.load_json(os.path.join(home, (spec or {}).get("creds", "creds_%s.json" % name)), {})
        out[name] = engine_mod.AlpacaClient(creds.get("key_id") or creds.get("username", ""),
                                            creds.get("secret") or creds.get("password", ""))
    return out


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def close_out(home, now, clients=None, sleep=time.sleep, budget=None, delay=None):
    """FC-2: sell every long position the broker still holds, after cancelling what holds its shares.

    The caller holds the engine's lock. For each account and each long position: every live sell
    order of the symbol is cancelled through its group (the parent of an OCO or a bracket, then the
    order itself if the parent refuses), the orders and the position are re-read until nothing live
    holds the shares or the budget runs out, and what the broker then says is free is sold at market.
    A short is never bought back here: it is an oversell, and a human settles it. Returns the records.
    """
    from .accounts import broker_open_orders, flatten_orders, NON_TERMINAL, client_order_id
    budget = SETTLE_SECONDS if budget is None else float(budget)
    delay = SETTLE_DELAY if delay is None else max(0.01, float(delay))
    clients = clients if clients is not None else _clients(home)
    out = []
    stamp_ = now.strftime("%Y-%m-%dT%H:%M:%S")
    for name, client in clients.items():
        code, pos = client.get("/v2/positions")
        if code != 200 or not isinstance(pos, list):
            out.append(_action(home, {"kind": "backstop_close_unreadable", "account": name, "http": code,
                                      "at": stamp_, "alert": True,
                                      "action": "the positions could not be read, so nothing was sold"}))
            continue
        for p in pos:
            sym, qty = p.get("symbol"), _f(p.get("qty"))
            if not sym or qty == 0:
                continue
            if qty < 0:
                out.append(_action(home, {"kind": "backstop_short_left", "account": name, "symbol": sym,
                                          "qty": qty, "at": stamp_, "alert": True,
                                          "action": "a short is an oversell; the backstop does not buy"}))
                continue
            deleted, waited, free, held, live = set(), 0.0, 0.0, qty, []
            while True:
                ok, rows, _e = broker_open_orders(client)
                live = [o for o in flatten_orders(rows)
                        if o.get("symbol") == sym and str(o.get("side") or "").lower() == "sell"
                        and str(o.get("status") or "").lower() in NON_TERMINAL] if ok else []
                for o in live:
                    oid, root = o.get("id"), (o.get("parent_id") or o.get("id"))
                    if root and root not in deleted:
                        deleted.add(root)
                        c, _b = client.delete("/v2/orders/%s" % root)
                        if c not in (200, 204) and oid and oid != root and oid not in deleted:
                            deleted.add(oid)
                            client.delete("/v2/orders/%s" % oid)
                c2, pos2 = client.get("/v2/positions")
                row = next((x for x in (pos2 if isinstance(pos2, list) else []) if x.get("symbol") == sym), None)
                held = _f((row or {}).get("qty")) if c2 == 200 else held
                free = min(held, _f((row or {}).get("qty_available"))) if (c2 == 200 and row) else 0.0
                if c2 == 200 and held <= 0:
                    break
                if ok and c2 == 200 and not live and free >= held:
                    break
                if waited >= budget:
                    break
                sleep(delay)
                waited += delay
            rec = {"account": name, "symbol": sym, "held_before": qty, "held": held, "free": free,
                   "cancelled_groups": sorted(x for x in deleted if x), "waited_s": round(waited, 2),
                   "live_at_last_read": [o.get("id") for o in live], "at": stamp_}
            if held <= 0:
                out.append(_action(home, dict(rec, kind="backstop_closed_by_leg",
                                              action="a leg filled while it was cancelled: nothing to sell")))
                continue
            if free < 1:
                out.append(_action(home, dict(rec, kind="backstop_could_not_sell", alert=True,
                                              action="the broker freed no shares inside the budget: "
                                                     "no sell sent, a human must close it")))
                continue
            body = {"symbol": sym, "qty": str(int(free)), "side": "sell", "type": "market",
                    "time_in_force": "day", "extended_hours": False,
                    "client_order_id": client_order_id("bx-%s" % str(name).lower(), sym)}
            c3, resp = client.post("/v2/orders", body)
            out.append(_action(home, dict(rec, kind="backstop_sold" if c3 in (200, 201) else "backstop_sell_refused",
                                          qty=int(free), http=c3, alert=True,
                                          order_id=(resp or {}).get("id") if isinstance(resp, dict) else None,
                                          action="market sell of the shares the broker freed, after the "
                                                 "flatten left the position open")))
    return out


def run(home, now=None, acquire=None, sleep=time.sleep, write=True, limits=None, clients=None):
    """The loop the timer unit runs: the flatten plus a minute to the confirmation plus four, then stop.

    GR-3: the three instants come from the session's own calendar, so a 13:00 session's backstop runs
    from 12:51 and stops at 12:56, not from 15:51.
    """
    from .engine import acquire_lock
    acquire = acquire or acquire_lock
    now = now or datetime.now(ET)
    day = now.strftime("%Y-%m-%d")
    limits = limits or deadlines(home, day=day, now=now)
    flat_at, confirm_at, stop_after = limits["flat_at"], limits["confirm_at"], limits["stop_after"]
    why = refused_reason(limits, now)
    if why:
        if write:
            _record(home, {"kind": "backstop_refused", "day": day, "at": now.strftime("%H:%M"),
                           "reason": why, "opens": limits.get("open"),
                           "action": "no loop started; nothing is owed before the session opens"})
        return []
    seen = set()
    alerts = []
    while now.strftime("%H:%M") <= stop_after:
        held = not probe_lock(home, acquire)
        for a in check(home, now, engine_holds_lock=held, day=day,
                       flat_at=flat_at, confirm_at=confirm_at):
            if a["kind"] in seen:
                continue
            seen.add(a["kind"])
            alerts.append(a)
        if alerts and write:
            _write(home, {"day": day, "alerts": alerts,
                          "note": "written by the flatten backstop; it never writes the chain, and it "
                                  "sells only at its last pass, under the engine's lock, when the "
                                  "account was not flat (FC-2)"})
        if now.strftime("%H:%M") >= stop_after:
            # FC-2: the last pass. An alert that says the account may not be flat is acted on, but only
            # under the engine's own lock, so no engine process can be closing beside it.
            if write and any(a["kind"] in NOT_FLAT for a in alerts):
                got = acquire(home)
                if got is None:
                    result = {"done": False, "at": now.strftime("%H:%M:%S"),
                              "detail": "the account may not be flat and the engine still holds its "
                                        "lock, so the backstop did not sell beside it"}
                else:
                    try:
                        result = {"done": True, "at": now.strftime("%H:%M:%S"),
                                  "actions": close_out(home, now, clients=clients, sleep=sleep)}
                    finally:
                        try:
                            got.close()
                        except Exception:
                            pass
                _write(home, {"day": day, "alerts": alerts, "close_out": result,
                              "note": "written by the flatten backstop; it never writes the chain, and it "
                                      "sells only at its last pass, under the engine's lock, when the "
                                      "account was not flat (FC-2)"})
            break
        sleep(REPEAT_SEC)
        now = now + timedelta(seconds=REPEAT_SEC)
    return alerts


def main(argv=None):
    """`python -m monday.backstop --home DIR`, the entry point the timer unit runs."""
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="Check the 15:50 flatten and the 15:52 confirmation.")
    ap.add_argument("--home", default=os.environ.get("PT_HOME") or ".", help="the session home")
    # `--now` exists so a test can say when it is. The loop runs from the moment it is started to
    # the session's stop_after, which is right for a timer that starts at 12:40 and wrong for a test
    # run at any hour: started at 00:45 it would sleep until 15:56 and the test would hang.
    ap.add_argument("--now", default=None, help="ISO time to run as; default is the wall clock")
    a = ap.parse_args(argv if argv is not None else sys.argv[1:])
    # F9: without `--now` the run is on the wall clock in New York, the default the help names.
    # `now` used to stay None here and the next line raised on it, so the plain form never ran.
    now = datetime.now(ET)
    if a.now:
        now = datetime.fromisoformat(a.now)
        if now.tzinfo is None:
            now = now.replace(tzinfo=ET)
    limits = deadlines(a.home, day=now.strftime("%Y-%m-%d"), now=now)
    why = refused_reason(limits, now)
    alerts = run(a.home, now=now, limits=limits)
    doc = {"home": os.path.abspath(a.home), "alerts": alerts}
    if why:
        # exit 0, not 2: the unit carries Restart=on-failure, and a start that is too early is not a
        # failure. Exit 2 would make systemd restart it into the same refusal, in a loop.
        doc["refused"] = why
    print(json.dumps(doc, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
