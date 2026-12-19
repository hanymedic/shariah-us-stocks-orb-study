"""Exit classification: one function decides, the CSV and the report read it."""
import json
import os

import pytest

import exits
from conftest import SESSION_FRI
from conftest import needs_friday


def test_real_target():
    cls, why = exits.classify({"sym": "NFLX", "code": "target", "px": 61.04, "level": 60.94,
                               "reason": "take-profit hit (61.02 >= 60.94)"})
    assert cls == "target"


def test_real_stop_with_normal_slippage():
    cls, _ = exits.classify({"sym": "X", "code": "stop", "px": 99.30, "level": 99.35,
                             "reason": "stop-loss hit (99.34 <= 99.35)"})
    assert cls == "stop"


def test_meta_friday_is_invalid_quote():
    cls, why = exits.classify({"sym": "META", "code": "stop", "px": 682.13, "level": 680.44,
                               "reason": "stop-loss hit (680.00 <= 680.44)"})
    assert cls == "invalid-quote" and "680.00" in why


def test_avgo_friday_is_invalid_quote():
    cls, _ = exits.classify({"sym": "AVGO", "code": "stop", "px": 351.80, "level": 348.72,
                             "reason": "stop-loss hit (342.57 <= 348.72)"})
    assert cls == "invalid-quote"


def test_explicit_exit_validity_wins():
    cls, _ = exits.classify({"sym": "X", "code": "stop", "px": 99.0, "level": 99.5,
                             "exit_validity": "invalid_quote", "reason": "stop-loss hit (99.0 <= 99.5)"})
    assert cls == "invalid-quote"


def test_explicit_valid_quote_overrides_the_heuristic():
    """A real stop can fill above its level when the price bounces in the second it takes to fill.
    With the quote's validity recorded at the decision, that is a stop, not a quote artefact."""
    cls, _ = exits.classify({"sym": "X", "code": "stop", "px": 100.20, "level": 100.00,
                             "exit_validity": "valid", "reason": "stop-loss hit (99.99 <= 100.00)"})
    assert cls == "stop"


def test_time_exit():
    cls, _ = exits.classify({"sym": "MSFT", "code": "time", "px": 440.49,
                             "reason": "time stop: flat before the close"})
    assert cls == "time"


def test_time_exit_from_reason_only():
    cls, _ = exits.classify({"sym": "MSFT", "code": "reconciled", "px": 440.49,
                             "reason": "time stop: flat before the close"})
    assert cls == "time"


def test_daily_stop_is_not_a_time_exit():
    """'daily stop hit - flatten' contains the word 'flat'; it used to be filed under the 15:50 rule."""
    cls, _ = exits.classify({"sym": "X", "code": "daily_stop", "px": 50.0,
                             "reason": "daily stop hit - flatten"})
    assert cls == "daily-stop"


def test_trend_exit():
    cls, _ = exits.classify({"sym": "X", "code": "vwap", "px": 10.0, "level": 10.1,
                             "reason": "trend exit: price 10.00 below session VWAP 10.10"})
    assert cls == "trend"


def test_unclassified():
    cls, _ = exits.classify({"sym": "X", "code": "manual", "px": 10.0, "reason": "?"})
    assert cls == "unclassified"


def test_annotate_carries_levels_from_entry():
    blotter = [{"sym": "AVGO", "side": "BUY", "sl": 348.72, "tp": 355.56, "px": 350.62},
               {"sym": "AVGO", "side": "SELL", "sl": None, "tp": None, "px": 351.80, "code": "stop",
                "level": 348.72, "reason": "stop-loss hit (342.57 <= 348.72)"}]
    out = exits.annotate(blotter)
    assert out[1]["sl"] == 348.72 and out[1]["tp"] == 355.56
    assert out[0]["classification"] == "entry" and out[1]["classification"] == "invalid-quote"


def test_tally():
    rows = [{"side": "SELL", "classification": c} for c in ("target", "invalid-quote", "invalid-quote", "time")]
    t = exits.tally(rows)
    assert t["target"] == 1 and t["invalid-quote"] == 2 and t["time"] == 1
    assert t["exits"] == 4 and t["real_level_exits"] == 1


@needs_friday
def test_friday_blotter_classifies_as_reported():
    st = json.load(open(os.path.join(SESSION_FRI, "state.json")))
    t = exits.tally(exits.annotate(st["blotter"]))
    assert (t["target"], t["stop"], t["invalid-quote"], t["time"]) == (1, 0, 2, 1)
