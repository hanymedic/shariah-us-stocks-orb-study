"""GR-1: on a 13:00 session the live engine enters to 12:30 and flattens at 12:50, not 15:50.

The register said every consumer takes its entry deadline from `entry_last_i`. That was true in the
replay only. Live, `_entries` closed the window at a fixed `"15:30"`, so on a 13:00 session entries ran to
12:49; `force_flat` and B's quote-defect bound read `cfg.session.flat_by` (`"15:50"`) instead of the
calendar's, so neither knew the session ended at 12:50; and the latency report's window was fixed too.
The rule is one: the entry end is twenty minutes before the sale, and the sale is the day's own flat time.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402
from monday import signals as live         # noqa: E402


HOURS = {"day": base.DAY, "open": "09:30", "close": "13:00", "flat_by": "12:50",
         "confirm_by": "12:52", "source": "provided"}


def _short_engine(tmp_path):
    """The engine fixture, re-opened on a day the calendar closes at 13:00."""
    eng, cfg, symbols = base.build(tmp_path)
    # preopen reloads state from disk, so the flag has to be written there too
    eng.state["preopen_done"] = False
    from monday.engine import save_json
    save_json(os.path.join(eng.home, "state.json"), eng.state)   # load_state reads from home
    eng.preopen(base.at("09:25"), provided={"session_hours": HOURS})
    return eng, cfg, symbols


def test_the_entry_end_is_twenty_minutes_before_this_session_sale():
    assert live.entry_end_hhmm("15:50") == "15:30"
    assert live.entry_end_hhmm("12:50") == "12:30"
    # and a close nobody has listed is still twenty minutes ahead of its own sale
    assert live.entry_end_hhmm("11:20") == "11:00"


def test_a_short_session_enters_to_1230_and_flattens_at_1250(tmp_path):
    eng, cfg, symbols = _short_engine(tmp_path)
    assert eng.state["flat_by"] == "12:50"

    # nothing enters after 12:30: a ready signal at 12:35 is outside the window. The decision quote is
    # stubbed, because without one _entries returns empty for every minute and the window never shows.
    sig = {"symbol": "S001", "ready": True, "rank": 1, "rel_strength": 1.0, "cond": {"c1": True}}
    eng.ranks = {"S001": 1}
    asked = []

    def fake_quote(sym, s, now):
        asked.append(now.strftime("%H:%M"))
        return {"ask": 100.0, "quote_ts": now.isoformat(), "age_sec": 0.0, "latency_sec": 0.0,
                "latency_source": "test"}

    eng._decision_quote = fake_quote
    out = eng._entries(base.at("12:35"), {"S001": dict(sig)})
    assert out == {}, "an entry was taken after the short session's deadline: %r" % (out,)
    assert asked == [], "the engine asked for a decision quote after the deadline: %r" % (asked,)

    # and 12:25 is inside it: the gate is reached, which is what makes the 12:35 result mean something
    eng._entries(base.at("12:25"), {"S001": dict(sig)})
    assert asked and set(asked) == {"12:25"}, asked      # one per account: both reach the gate

    # force_flat fires at 12:50 on this session, not at 15:50
    eng.on_minute(base.at("12:50"))
    hb = json.load(open(os.path.join(eng.home, "heartbeat.json")))
    assert hb["market"] == "CLOSING", hb.get("market")
    assert hb["flat_by"] == "12:50", hb.get("flat_by")


def test_b_quote_defect_wait_ends_at_the_sessions_flat_time(tmp_path):
    """At or after the day's flat time the exit stops waiting for a usable quote and takes the bid.

    The bound read `cfg.session.flat_by` (15:50) instead of the calendar's, so on a 13:00 session B kept
    waiting for a quote through a close that had already happened.
    """
    import test_monday_conditions as cond
    eng, b = cond._runner(tmp_path)
    eng.state["flat_by"] = "12:50"
    eng.cfg.setdefault("session", {})["flat_by"] = "15:50"      # the wrong answer, if anything reads it
    now = cond._set_quote(eng, 98.90, 98.94, 100.50, minute="12:49:03")
    assert not eng._b_runner_exits(now, cond._sigs()), "before the flatten the wait continues"
    now = cond._set_quote(eng, 98.90, 98.94, 100.50, minute="12:50:03")
    out = eng._b_runner_exits(now, cond._sigs())
    assert out, "at the session's own flatten the wait must end and the exit must fire"


def test_the_session_fields_survive_the_shard_round_trip(tmp_path):
    """The report is built from MERGED shards, so a field `_dump` drops is one the run never sees.

    GR-1's missed-book half is inert in the merged report unless `flat_i` survives: `_load` rebuilds a
    DayResult, and without it `missed.aggregate` gets None and prices missed exits at the normal-session
    index instead of the session's own flatten.
    """
    import json
    from monday.replay import cli as C
    from monday.replay import engine as E

    r = E.DayResult("2025-11-28")
    r.flat_i = 199
    r.flat_at = "12:50"
    r.tradable_count = 100
    r.vwap_source = "vw"
    doc = C._dump([r], [])
    path = os.path.join(str(tmp_path), "shard.json")
    with open(path, "w") as f:
        json.dump(doc, f)
    results, _bound = C._load(path)
    back = results[0]
    assert (back.flat_i, back.flat_at, back.tradable_count, back.vwap_source) == (199, "12:50", 100, "vw")
