"""EA-64 row 19: the deploy README's enable list names the watchdog its own item 2 says to enable."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

README = os.path.join(ROOT, "monday", "deploy", "README.md")


def test_the_enable_list_names_the_outer_watchdog_timer_and_not_the_old_service():
    text = open(README).read()
    enable_lines = [ln.strip() for ln in text.splitlines() if "systemctl enable --now" in ln]
    assert enable_lines, "the README has no enable list"
    listed = " ".join(enable_lines)
    assert "paper-trading-outer-watchdog.timer" in listed, enable_lines
    assert "enable --now paper-trading-watchdog.service" not in listed, enable_lines
    # and item 2, in the same file, says the same thing - the two must not disagree again
    assert "paper-trading-watchdog.service` is the older in-engine one and is **disabled**" in text
