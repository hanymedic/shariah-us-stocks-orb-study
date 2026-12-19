"""Wait for the session's own deadline, then run the safety net the timer unit asked for.

GR-3: systemd timers fire at a fixed clock time, and the fixed times were 15:50, 15:51 and 15:52 - three
hours after the close on a 13:00 session, where a sell does not execute until the next session and the
position is held overnight. That is the one outcome these units exist to prevent.

So each unit now starts early (12:40 America/New_York, before any session that could close early enough to
matter) and waits here for the day's own instant, read from the state the pre-open wrote and otherwise from
the exchange calendar:

    close      the day's flat_by     12:50 on a 13:00 session, 15:50 on a normal one
    backstop   flat_by + 1 minute    12:51
    confirm    the day's confirm_by  12:52

A day with no session (a holiday) does NOT exit early, and this docstring used to say it did. What
happens is: the calendar read raises on a day the exchange is closed, `backstop.deadlines()` catches
that and falls back to 15:50/15:52, and the unit waits until then and runs its check. Nothing is owed
on a holiday and the check finds nothing to alert on, but the unit sits there until 15:51 rather than
returning at 12:40. The fallback is the documented behaviour for an unreadable calendar (§7: a missed
session is recoverable, a position held overnight is not), and a holiday is one case of it.
"""
import argparse
import os
import subprocess
import sys
import time
from datetime import datetime

from . import backstop


def target_instant(kind, limits):
    """The wall-clock minute this unit acts at, for this session."""
    return {"close": limits["flat_by"],
            "backstop": limits["flat_at"],
            "confirm": limits["confirm_by"]}[kind]


def seconds_until(hhmm, now):
    """Seconds from `now` to that minute today; zero when it has already passed."""
    hh, mm = [int(x) for x in str(hhmm).split(":")[:2]]
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return max(0.0, (target - now).total_seconds())


def run(home, kind, now=None, sleep=time.sleep, limits=None, run_command=None):
    """Wait, then do it. Returns the seconds waited and what ran."""
    now = now or datetime.now(backstop.ET)
    limits = limits or backstop.deadlines(home, day=now.strftime("%Y-%m-%d"), now=now)
    wait = seconds_until(target_instant(kind, limits), now)
    if wait > 0:
        sleep(wait)
    if run_command is not None:
        return wait, run_command(kind)
    if kind == "backstop":
        return wait, backstop.run(home)
    cmd = [sys.executable, "-m", "monday.engine", kind, "--home", home]
    return wait, subprocess.run(cmd, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Wait for the session's own deadline, then run the unit.")
    ap.add_argument("--home", required=True)
    ap.add_argument("--kind", choices=["close", "backstop", "confirm"], required=True)
    a = ap.parse_args(argv if argv is not None else sys.argv[1:])
    now = datetime.now(backstop.ET)
    limits = backstop.deadlines(a.home, day=now.strftime("%Y-%m-%d"), now=now)
    print("deadline: %s at %s (%s)" % (a.kind, target_instant(a.kind, limits), limits["source"]))
    wait, out = run(a.home, a.kind, now=now, limits=limits)
    print("waited %.0fs" % wait)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
