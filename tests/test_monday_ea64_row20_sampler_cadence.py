"""EA-64 row 20: the sampler's cadence matches its own Description and covers the windows it exists for.

The timer was `OnCalendar=Mon..Fri *-*-* 09..16:00` - hourly at the top of the hour - under a
Description that said "every minute during market hours". Hourly misses the opening range and the
flatten, which are the two windows the contention samples are for, and every event between them.

A2B-09: the row-20 fix wrote `09:25..09:40:00` and `15:45..16:05:00`, and systemd rejects a minute
range outright - "Failed to parse calendar specification ...: Invalid argument" - so both windows
never fired while this file passed, because it parsed the calendar with its own regex, which had
branches for exactly those two forms. The oracle is now systemd itself: every line is handed to
`systemd-analyze calendar`, and the minutes are read back from systemd's own answer. A test that
agrees with the file instead of with the machine is how a cadence nobody runs looked covered.
"""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMER = os.path.join(ROOT, "monday", "deploy", "paper-trading-env-sampler.timer")


def _specs():
    """Every OnCalendar spec in the timer file, with the `OnCalendar=` prefix off."""
    out = []
    for line in open(TIMER):
        line = line.strip()
        if line.startswith("OnCalendar="):
            out.append(line.split("=", 1)[1].strip())
    return out


def _spec_without_tz(spec):
    """The same spec with its timezone field dropped, so --base-time can be given in local time."""
    parts = spec.split()
    return " ".join(parts[:-1]) if parts and "/" in parts[-1] else spec


def _systemd(spec, base=None):
    cmd = ["systemd-analyze", "calendar"]
    if base:
        cmd.append("--base-time=%s" % base)
    cmd.append(spec)
    return subprocess.run(cmd, capture_output=True, text=True)


def _next_elapse(spec, base=None):
    """`YYYY-MM-DD HH:MM` of systemd's next elapse for this spec, or None if systemd rejects it."""
    r = _systemd(spec, base)
    for line in (r.stdout + r.stderr).splitlines():
        if line.strip().startswith("Next elapse:"):
            for tok in line.split():
                if len(tok) == 8 and tok.count(":") == 2:
                    date = [t for t in line.split() if len(t) == 10 and t.count("-") == 2]
                    if date:
                        return "%s %s" % (date[0], tok[:5])
    return None


def _fires_at(base):
    """The earliest minute after `base` that any line in the file fires, as systemd computes it."""
    found = []
    for spec in _specs():
        t = _next_elapse(_spec_without_tz(spec), base)
        if t:
            found.append(t)
    return min(found) if found else None


def test_systemd_accepts_every_calendar_line_in_the_timer():
    """The check that would have caught A2B-09: systemd's own parser, on the real file."""
    bad = []
    for spec in _specs():
        r = _systemd(spec)
        if r.returncode != 0 or "Failed to parse" in (r.stdout + r.stderr):
            bad.append((spec, (r.stdout + r.stderr).strip().splitlines()[0] if (r.stdout + r.stderr).strip() else ""))
    assert not bad, "systemd rejects %d OnCalendar line(s): %r" % (len(bad), bad)
    assert _specs(), "no OnCalendar line found in %s" % TIMER


def test_the_opening_range_fires_every_minute():
    """09:25 to 09:40 inclusive, one minute at a time, read back from systemd."""
    for minute in range(25, 40):
        base = "2026-12-14 09:%02d:00" % minute            # a Monday
        want = "2026-12-14 09:%02d" % (minute + 1)
        assert _fires_at(base) == want, "no fire at %s after %s: systemd says %r" % (
            want[-5:], base[-8:], _fires_at(base))


def test_the_flatten_window_fires_every_minute_across_the_hour():
    """15:45 to 16:05 inclusive: 15:59 then 16:00, which is why a single range could not work."""
    for base_minute in list(range(45, 60)) + list(range(0, 5)):
        hour = 15 if base_minute >= 45 else 16
        base = "2026-12-14 %02d:%02d:00" % (hour, base_minute)
        nxt = (hour, base_minute + 1) if base_minute < 59 else (16, 0)
        want = "2026-12-14 %02d:%02d" % nxt
        assert _fires_at(base) == want, "no fire at %s after %s: systemd says %r" % (
            want[-5:], base[-8:], _fires_at(base))


def test_the_background_cadence_is_every_five_minutes_outside_the_windows():
    assert _fires_at("2026-12-14 10:01:00") == "2026-12-14 10:05"
    assert _fires_at("2026-12-14 12:00:00") == "2026-12-14 12:05"
    assert _fires_at("2026-12-14 09:40:00") == "2026-12-14 09:45"


def test_nothing_fires_after_the_flatten_window():
    """`09..16:00/5` fired until 16:55: ten samples an hour after the close, for nothing."""
    assert _fires_at("2026-12-14 16:06:00") == "2026-12-15 09:00", _fires_at("2026-12-14 16:06:00")


def test_the_description_states_the_cadence_the_file_actually_runs():
    text = open(TIMER).read()
    desc = [ln for ln in text.splitlines() if ln.startswith("Description=")][0]
    assert "every minute through the opening range" in desc, desc
    assert "15:45-16:05" in desc, desc
    # the old sentence claimed every minute while the file ran hourly
    assert "every minute during market hours" not in desc, desc
