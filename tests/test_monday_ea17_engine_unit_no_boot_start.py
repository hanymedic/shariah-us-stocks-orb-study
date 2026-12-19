"""EA-17: the engine service in the tree must not re-arm boot start.

The unit is started by its timer at 07:00 ET. A unit that is also `WantedBy=multi-user.target` is started
at boot as well, so a reboot runs the session at the wrong time instead of at its scheduled instant -
which is what happened on the box, and why its installed [Install] block is disabled. A deploy that
reinstalls from the tree would put the boot start back.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT = os.path.join(ROOT, "monday", "deploy", "paper-trading-engine.service")


def test_the_engine_unit_does_not_enable_itself_at_boot():
    lines = [ln.strip() for ln in open(UNIT).read().splitlines()]
    live = [ln for ln in lines if ln.startswith("WantedBy=")]
    assert live == [], "the engine service re-arms boot start: %r" % (live,)
    # and the reason is in the file, so the next person does not put it back to be tidy
    text = "\n".join(lines)
    assert "started by its timer" in text and "boot" in text, text[-400:]
    # the timer is what an operator enables, and it is the file that must say so
    timer = open(os.path.join(ROOT, "monday", "deploy", "paper-trading-engine.timer")).read()
    assert "WantedBy=timers.target" in timer
