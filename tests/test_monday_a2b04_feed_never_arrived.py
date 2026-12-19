"""A2B-04: a stream that never delivers a first message is a failure, not a null to skip.

`_mark_and_publish` left `feed_age_sec` null whenever `market.last_message_at` was unset, and
`watchdog.check` only alerts when `feed_age_sec is not None`. A stream that connected and never
delivered a single trade or quote therefore reported `feed_age_sec: null` forever with fresh
heartbeats, and neither the inner check nor the outer script said anything: the null IS the failure and
the null is exactly what the guard treated as nothing to check.
"""
import json
import os
import sys
from datetime import timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402
import test_monday_scripted_day as sd                            # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (    # noqa: E402
    NAMES, _engine_ready_to_trade)

from monday import watchdog                                      # noqa: E402


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def test_a_feed_that_never_delivered_raises_an_alert(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    # the stream is up and has delivered nothing: last_message_at is None, which is the live failure
    engine.market.last_message_at = None
    hb = engine.write_heartbeat(now[0])
    assert hb.get("feed_age_sec") is None, hb.get("feed_age_sec")
    kinds = [a["kind"] for a in watchdog.check(home, now=now[0].astimezone(timezone.utc),
                                               pid_alive=lambda pid: True)]
    assert "feed_silent" in kinds, (
        "a heartbeat with no first message and a null feed age produced no alert: %r" % (kinds,))


def test_a_feed_that_has_delivered_is_not_alerted(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    engine.market.last_message_at = now[0]
    hb = engine.write_heartbeat(now[0])
    assert hb.get("feed_age_sec") == 0.0, hb.get("feed_age_sec")
    kinds = [a["kind"] for a in watchdog.check(home, now=now[0].astimezone(timezone.utc),
                                               pid_alive=lambda pid: True)]
    assert "feed_silent" not in kinds and "feed_drop" not in kinds, kinds


def test_the_closed_session_is_not_alerted_for_a_silent_feed(tmp_path):
    """A quiet feed after the close is correct: the half-day rule."""
    engine, now, home = _engine_ready_to_trade(tmp_path)
    engine.market.last_message_at = None
    engine.write_heartbeat(now[0], force_flat=True)
    kinds = [a["kind"] for a in watchdog.check(home, now=now[0].astimezone(timezone.utc),
                                               pid_alive=lambda pid: True)]
    assert "feed_silent" not in kinds, kinds
