"""W2: the shadow's exit-mark gate reads the configured quote age (data.max_quote_age_sec), not 60 s.

SPEC v10 §5 and §7.12: a quote older than 5 s is stale, and a stale quote is a defective one. The engine
hands the shadow book its nested config (`rules`, `data`, `execution`, `session`); `_valid_mark` passed
that config straight to `signals.quote_check`, which reads `max_quote_age_sec` at the top level, found
nothing and fell back to 60 s. A 30 s old quote was then a valid mark and a stop was booked at its bid.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import shadow as shadowbook                            # noqa: E402

EST = fakes.EST
NESTED = {"rules": {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
                    "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "max_spread_pct": 0.30},
          "data": {"max_quote_age_sec": 5},
          "execution": {"entry_window_sec": 10},
          "session": {"start_capital": 100000.0, "flat_by": "15:50"}}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def sig():
    return {"symbol": "BBB", "ready": True, "cond": {"c%d" % i: True for i in range(1, 8)},
            "orh": 99.0, "bar_t": "10:00", "bar_c": 100.0, "vwap": 99.0, "ema9": 99.2,
            "stock_gain": 2.0, "qqq_gain": 0.2, "rel_strength": 2.0}


def test_a_30_second_old_quote_is_not_a_valid_exit_mark():
    rows = []
    quote = {"bid": 100.0, "ask": 100.01, "last": 100.0, "quote_ts": at("10:00").isoformat()}
    b = shadowbook.ShadowBook({"BBB": 120}, NESTED, lambda n, r: rows.append(r),
                              lambda snap: dict(quote), stamp)
    b.equity = 100000.0
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00", 1.0), st, {"BBB": sig()}, {"BBB": {}}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    assert st["shadow_book"], rows
    stop = st["shadow_book"][0]["leg_a"]["stop"]
    # a trade through the stop; the only quote is 30 s old, so there is no valid bid to sell at
    quote.update({"bid": 99.0, "ask": 99.01, "last": round(stop - 0.05, 2),
                  "quote_ts": at("10:05").isoformat()})
    b.track(at("10:05", 30.0), st, {"BBB": {}}, {"BBB": {}}, False)
    exits = [r for r in rows if r.get("kind") == "shadow_leg_exit" and r.get("leg") == "a"]
    assert exits, rows
    assert exits[0]["quote_valid"] is False, "a 30 s old quote passed as valid: the age limit read 60 s"
    assert exits[0]["quote_defect"] is True
    assert exits[0]["exit"] == stop, "with no valid quote a stop fills at its level (§7.12)"
