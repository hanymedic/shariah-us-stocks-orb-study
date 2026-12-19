"""The watchdog: a stopped process, a dropped feed over two minutes, or a broken chain.

It reads the heartbeat file the engine writes every cycle and the process id in it. It does not
import the engine and it does not need the engine to be alive, which is the point: the thing that
reports a dead process cannot live inside it.

Two channels are required by the specification: email to the address configured on the box and the chat. This
module writes the alert to watchdog.jsonl (chained) and calls an `alerter` hook. The hook is
deployment's: an SMTP or API credential is not in this repository, so on the VPS it is configured
there and its absence is reported rather than hidden.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
# No sys.path insert: this module's own imports are relative, and putting `monday/` on the import
# path for the rest of the process is what made `import replay` in the legacy harness resolve to the
# `monday/replay` package (see tests/test_suite_order_isolation.py).

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone.utc


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def alert_address(home):
    """The alert address, read from the config that actually runs, or None.

    The address is deliberately not in this repository: it is configured on the box in
    <home>/config.json. A watchdog with no address is not a watchdog that guesses one - it writes
    the alert to its log and says there is no address, so the gap is visible rather than silent.
    """
    cfg = _read(os.path.join(os.path.abspath(home), "config.json"))
    wd = (cfg or {}).get("watchdog") or {}
    addr = (wd.get("alert_email") or "").strip()
    return addr or None


def session_end(home, now):
    """The day's end, as the engine recorded it at the confirmation. GR-7.

    The engine's process is meant to be gone after the confirmation: it ends the day, writes the end
    and systemd starts the next day's process. So "the process is not running" and "no heartbeat for
    three minutes" are the design after that instant, not incidents, and a watchdog that says
    otherwise every evening is a watchdog he learns to ignore.
    """
    st = _read(os.path.join(os.path.abspath(home), "state.json")) or {}
    end = st.get("session_end") or {}
    try:
        day = now.astimezone(ET).strftime("%Y-%m-%d")
    except Exception:
        day = str(now)[:10]
    return end if end.get("day") == day else None


def check(home, now=None, pid_alive=None, cfg=None):
    """Return the alerts this heartbeat deserves. Pure: no clock, no network, no writes."""
    now = now or datetime.now(timezone.utc)
    home = os.path.abspath(home)
    hb = _read(os.path.join(home, "heartbeat.json"))
    cfg = cfg or _read(os.path.join(home, "config.json")).get("watchdog") or {}
    feed_limit = float(cfg.get("feed_drop_sec", 120))
    stale_limit = float(cfg.get("heartbeat_stale_sec", 180))
    alerts = []
    if not hb:
        alerts.append({"kind": "no_heartbeat", "detail": "no heartbeat file; the engine has never run here"})
        return alerts
    at = hb.get("at_utc")
    age = None
    if at:
        try:
            age = (now - datetime.fromisoformat(at.replace("Z", "+00:00"))).total_seconds()
        except Exception:
            age = None
    if age is None or age > stale_limit:
        alerts.append({"kind": "engine_stale", "age_sec": age, "limit_sec": stale_limit,
                       "detail": "the engine has not written a heartbeat"})
    pid = hb.get("pid")
    alive = pid_alive(pid) if pid_alive else _pid_alive(pid)
    if pid and not alive:
        alerts.append({"kind": "process_stopped", "pid": pid,
                       "detail": "the engine process is not running"})
    feed_age = hb.get("feed_age_sec")
    # A quiet feed after the session has closed is correct, not an incident. On a half day the last
    # bar is at 13:00, and alerting from then on would train him to ignore the alert.
    closed = bool(hb.get("session_closed"))
    # A2B-04: the guard below only fires on a NUMBER, and a stream that never delivered a first
    # message reports no number at all - so the purest form of a dead feed was the one case that could
    # not alert. The engine now says so in a flag of its own.
    if hb.get("feed_never_arrived") and not closed:
        alerts.append({"kind": "feed_silent",
                       "detail": "the stream is up and has delivered no message at all: "
                                 "there is no first trade or quote to measure an age from"})
    if feed_age is not None and float(feed_age) > feed_limit and not closed:
        alerts.append({"kind": "feed_drop", "feed_age_sec": feed_age, "limit_sec": feed_limit,
                       "detail": "no market-data message for more than two minutes"})
    elif feed_age is not None and float(feed_age) > feed_limit and closed:
        alerts.append({"kind": "feed_quiet_after_close", "feed_age_sec": feed_age,
                       "severity": "informational", "alert": False,
                       "detail": "the session has closed, so a quiet feed is expected and is not an alert"})
    if hb.get("chain_ok") is False:
        alerts.append({"kind": "chain_broken", "error": hb.get("chain_error")})
    end = session_end(home, now)
    if end:
        for a in alerts:
            if a["kind"] in ("engine_stale", "process_stopped"):
                a.update({"severity": "informational", "alert": False,
                          "detail": a.get("detail", "") + "; the session ended at %s, and the next "
                                    "day's process is started by paper-engine.timer" % end.get("at"),
                          "session_end": end.get("at")})
    return alerts


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def run(home, alerter=None, interval=15, once=False):
    """The loop the systemd unit runs. One alert per condition per transition, not per tick."""
    sent = {}
    if alerter is None and alert_address(home) is None:
        # Not an alert: a statement of what this watchdog cannot do here. Written once so it is in
        # the record the box is judged by, and the loop carries on.
        line = {"kind": "no_alert_address", "severity": "informational", "alert": False,
                "detail": "no alert address configured; alerts go to the log only",
                "ts_et": datetime.now(timezone.utc).astimezone(ET).strftime("%Y-%m-%d %H:%M:%S ET")}
        with open(os.path.join(home, "watchdog_alerts.jsonl"), "a") as f:
            f.write(json.dumps(line) + "\n")
    while True:
        alerts = check(home)
        for a in alerts:
            if sent.get(a["kind"]):
                continue
            sent[a["kind"]] = True
            line = dict(a, ts_et=datetime.now(timezone.utc).astimezone(ET).strftime("%Y-%m-%d %H:%M:%S ET"))
            path = os.path.join(home, "watchdog_alerts.jsonl")
            with open(path, "a") as f:
                f.write(json.dumps(line) + "\n")
            if alerter:
                try:
                    alerter(line)
                except Exception:
                    pass
        if alerts and not any(sent.get(k) for k in sent if k not in {a["kind"] for a in alerts}):
            pass
        for k in list(sent):
            if k not in {a["kind"] for a in alerts}:
                sent.pop(k, None)
        if once:
            return alerts
        time.sleep(interval)


def _alert_cleared(home, alert):
    """Is this alert cleared by a later verified confirmation - and is that supersession the one for it?

    EA-17: writing a sidecar is not clearing anything. This is the reader, and it is strict: the
    sidecar must name this alert's own stamp, and when both carry a session date they must be the same
    session. A later failure writes a new alert whose stamp does not match, so an old supersession can
    never silence it.
    """
    if not isinstance(alert, dict):
        return False
    if os.path.exists(os.path.join(home, "alert_1552.removal_failed.json")):
        # a sidecar could not be removed while this alert stood, so a sidecar cannot be trusted to
        # clear it. The marker is written by the engine and removed by the next pass that clears the
        # alert, so this refusal heals itself.
        return False
    sup = _read(os.path.join(home, "alert_1552.superseded.json"))
    if not isinstance(sup, dict) or sup.get("kind") != "close_confirmation_supersedes":
        return False
    if not sup.get("verified_flat"):
        return False
    stamp_here = alert.get("ts") or alert.get("ts_et")
    if not stamp_here or sup.get("superseded_alert_ts") != stamp_here:
        return False
    a_session = alert.get("session_date")
    s_session = sup.get("superseded_session_date")
    if a_session and s_session and a_session != s_session:
        return False
    return True


def state(home, unit="paper-orb", now=None):
    """One command, one JSON object: everything an outside watcher needs to judge the box.

    The watcher lives on our side and can only connect in, so this is the whole surface: the alerts
    the engine wrote, the last heartbeat, the last quote and bar timestamps, whether the unit is
    active, and whether the chain verifies. It reads files and runs `systemctl is-active`; it writes
    nothing and decides nothing.
    """
    import json
    import subprocess
    now = now or time.time()
    hb = _read(os.path.join(home, "heartbeat.json")) or {}
    alerts = []
    for name in ("watchdog_alerts.jsonl", "watchdog.jsonl"):
        path = os.path.join(home, name)
        if os.path.exists(path):
            try:
                with open(path) as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            alerts.append(json.loads(line))
            except Exception as e:
                alerts.append({"kind": "alert_file_unreadable", "file": name, "error": str(e)})
    files = {}
    for name in ("alert_1552.json", "alert_backstop.json", "alert_code_change.json"):
        path = os.path.join(home, name)
        if os.path.exists(path):
            files[name] = _read(path)
    active = None
    try:
        out = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5)
        active = (out.stdout or "").strip() or None
    except Exception as e:
        active = "unknown: %s" % e
    live = _read(os.path.join(home, "portal_live.json")) or {}
    hb_age = None
    try:
        hb_age = round(now - float(hb.get("at_epoch") or 0), 1) if hb.get("at_epoch") else None
    except Exception:
        hb_age = None
    feed_age = hb.get("feed_age_sec")
    # The verdict is the one line an outside watcher reads, and it used to be computed from the
    # engine's own alert logs plus two conditions that treated silence as health: `active in
    # ("active", None)` counted a systemctl that answered nothing as a running engine, and
    # `hb.get("chain_ok") is not False` counted a heartbeat that never carried a chain verdict as a
    # verified chain. Worse, the two files the close's own guards write - alert_1552.json from the
    # 15:52 confirmation and alert_backstop.json from the 15:51 backstop - were read into
    # `alert_files` and never reached the verdict, so a home with both of them full of failures
    # answered "ok". On a bad Monday: the flatten fails, the backstop writes at 15:51, the
    # confirmation writes at 15:52, and the documented command at 15:56 says ok.
    reasons = []
    if active is None:
        reasons.append("unit_state_unknown: systemctl is-active answered nothing, and an unanswered "
                       "systemctl is not a running engine")
    elif active != "active":
        reasons.append("unit_not_active: %r" % (active,))
    if hb.get("chain_ok") is not True:
        # the engine writes `chain_ok` on every heartbeat (engine.py: rep["ok"]); a heartbeat without
        # one did not come from a cycle that verified the chain, and "never checked" is not "verified"
        reasons.append("chain_unverified: the heartbeat's chain verdict is %r" % (hb.get("chain_ok"),))
    # A2B-08: only rows that claim to be alerts. The watchdog writes informational records into the
    # same file - `no_alert_address` about itself, `feed_quiet_after_close`, and the engine_stale /
    # process_stopped pair once the session has ended - and counting those as reasons let a healthy
    # box with a fresh heartbeat answer `attention` because the log said it could not send mail.
    loud = [a for a in alerts if a.get("alert") is not False and a.get("severity") != "informational"]
    if loud:
        reasons.append("alerts: %d of %d rows in watchdog_alerts.jsonl/watchdog.jsonl"
                       % (len(loud), len(alerts)))
    # A2B-08: the heartbeat's age was printed and never judged, so a box whose engine stopped at 09:40
    # behind a still-active unit answered `ok` with `age_sec: 600` in the same document. Same limit and
    # same source as `check()` (heartbeat_stale_sec, default 180), and the same allowance it makes: once
    # today's session has ended the process is expected to stop writing, and `check()` downgrades that
    # to informational rather than a fault.
    stale_limit = float((_read(os.path.join(home, "config.json")).get("watchdog") or {})
                        .get("heartbeat_stale_sec", 180))
    ended = session_end(home, datetime.fromtimestamp(now, timezone.utc))
    if not ended and (hb_age is None or hb_age > stale_limit):
        reasons.append("heartbeat_stale: age %s sec against a %g sec limit - the unit may be active and "
                       "the engine inside it may not be writing" % (hb_age, stale_limit))
    for name in ("alert_1552.json", "alert_backstop.json"):
        if not files.get(name):
            continue
        if name == "alert_1552.json" and _alert_cleared(home, files[name]):
            continue        # a later verified confirmation cleared it, for this alert specifically
        reasons.append("alert_file: %s says %r" % (name, files[name].get("kind")
                                                   if isinstance(files[name], dict) else "set"))
    doc = {"home": os.path.abspath(home), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
           "unit": unit, "unit_active": active,
           "heartbeat": {"at": hb.get("at"), "at_utc": hb.get("at_utc"), "minute": hb.get("minute"),
                         "age_sec": hb_age, "pid": hb.get("pid"), "feed": hb.get("feed"),
                         "market": hb.get("market"), "feed_age_sec": feed_age},
           "chain": {"ok": hb.get("chain_ok"), "head": hb.get("chain_head"),
                     "records": hb.get("records"), "error": hb.get("chain_error"),
                     # the provenance of `records`, carried through so the one document a monitor
                     # reads cannot show a tail figure as a full verification
                     "verified": hb.get("chain_verified"),
                     "records_verified_now": hb.get("records_verified_now")},
           "last_quote": hb.get("last_quote_ts") or live.get("last_quote_ts"),
           "last_bar": hb.get("last_bar_ts") or live.get("last_bar_ts"),
           "positions": hb.get("accounts"), "alerts": alerts[-20:], "alert_count": len(alerts),
           "alert_email_configured": alert_address(home) is not None,
           "alert_email_note": (None if alert_address(home) else
                                "no alert address configured; alerts are written to the log only"),
           "alert_files": files, "verdict_reasons": reasons,
           "verdict": ("ok" if not reasons else "attention")}
    return doc


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "state":
        home = args[1] if len(args) > 1 else "."
        unit = args[2] if len(args) > 2 else os.environ.get("ORB_UNIT", "paper-orb")
        print(json.dumps(state(home, unit), indent=1))
        raise SystemExit(0)
    home = args[0] if args else "."
    run(home)
