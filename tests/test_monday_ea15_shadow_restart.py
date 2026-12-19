"""EA-15: a mid-session restart rebuilds the shadow book instead of running the day without one.

The book was created inside the pre-open, and `preopen` returns early once `preopen_done`. After a
restart `self.shadow` stayed None, `_shadow_cycle` returned [] on every minute, and open shadow trades
were never marked or closed - a book that goes quiet and says nothing.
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
from monday.shadow import is_shadow       # noqa: E402
import monday_fakes as fakes              # noqa: E402


def _shadow_sig(sym):
    """The signal shape the shadow book reads: ready, all seven, and the two gains it ranks on."""
    return {"symbol": sym, "ready": True, "rank": 150,
            "cond": {"c%d" % i: True for i in range(1, 8)},
            "stock_gain": 1.0, "qqq_gain": 0.0, "bar_c": 100.0, "bar_age_sec": 1.0,
            "vwap": 100.0, "ema9": 100.0}


def _quote(bid, at):
    """ReplayMarket.load takes (bid, ask, ts): the last trade follows the bid in replay data."""
    return (bid, round(bid + 0.02, 2), at)


def test_a_restart_that_skips_the_pre_open_still_runs_the_shadow_book(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    assert eng.shadow is not None, "the fixture must start with a book, or this proves nothing"
    # what a restart looks like: a fresh engine on the same home, state loaded, pre-open skipped
    from monday.engine import MondayEngine
    restarted = MondayEngine(eng.home, cfg=cfg, market=eng.market, clients=eng.clients,
                             clock=lambda: base.at("11:00"))
    restarted.attach_accounts()
    assert restarted.load_state(base.DAY), "the state did not load, so this is not a restart"
    assert restarted.shadow is None, "a restart is supposed to start without the book"
    assert restarted.ranks and restarted.shadow_names, "the loaded state must carry the ranks"

    out = restarted._shadow_cycle(base.at("11:00"), {}, force_flat=False)
    assert restarted.shadow is not None, "the book was not rebuilt: the day runs without one"
    assert isinstance(out, list), out
    rows = [json.loads(x) for x in open(os.path.join(restarted.log_dir, "system.jsonl"))]
    assert any(r.get("event") == "shadow_book_restored" for r in rows), \
        [r.get("event") for r in rows][-6:]


def test_an_open_shadow_trade_from_before_the_restart_is_marked_and_closed_by_the_rebuilt_book(tmp_path):
    """The harm EA-15 names: after a restart, open shadow trades were never marked or closed.

    The trade is made by the book's own cycle before the restart, not manufactured, so the record is
    the shape production writes.
    """
    eng, cfg, symbols = base.build(tmp_path)
    sym = [s for s in eng.shadow_names if is_shadow(eng.ranks, s)][0]
    now = base.at("10:00")
    eng.market.load({sym: [fakes.minute_bar(base.DAY, "10:00", 100.0, 100.2, 99.9, 100.0, 1000)]},
                    {sym: _quote(100.0, now)}, minute=now)
    eng._shadow_cycle(now, {sym: _shadow_sig(sym)}, force_flat=False)
    # SH3: the entry is a resting limit; the next cycle reads its window and books the fill
    eng._shadow_cycle(base.at("10:01"), {}, force_flat=False)
    trades = eng.state.get("shadow_book") or []
    assert trades and trades[0]["symbol"] == sym, "the book did not open a shadow trade, so this proves nothing"
    stop = trades[0]["leg_a"]["stop"]
    eng.save_state(eng.clock())

    from monday.engine import MondayEngine
    restarted = MondayEngine(eng.home, cfg=cfg, market=eng.market, clients=eng.clients,
                             clock=lambda: base.at("11:00"))
    restarted.attach_accounts()
    assert restarted.load_state(base.DAY)
    assert restarted.shadow is None and (restarted.state.get("shadow_book") or []), \
        "the restart must carry the open trade and no book"

    later = base.at("11:00")
    restarted.market.load({sym: [fakes.minute_bar(base.DAY, "11:00", 90.0, 90.2, 89.9, 90.0, 1000)]},
                          {sym: _quote(90.0, later)}, minute=later)
    restarted._shadow_cycle(later, {sym: _shadow_sig(sym)}, force_flat=False)

    assert restarted.shadow is not None, "the book was not rebuilt"
    # THE assertion the finding is about: the trade that existed BEFORE the restart is marked and its
    # stop is taken by the rebuilt book. A book that started empty would leave it untouched, which is
    # the version of this fix that looks like a fix.
    # a trade whose legs have all closed leaves the open list for the closed one, so it is read there
    assert not [t for t in (restarted.state.get("shadow_book") or []) if t["symbol"] == sym], \
        "the closed trade stayed in the open list"
    trade = [t for t in (restarted.state.get("shadow_book_closed") or []) if t["symbol"] == sym][0]
    assert trade["leg_a"]["open"] is False, "the pre-restart trade was never marked or closed"
    exits = trade["leg_a"]["exits"]
    assert exits and exits[0]["rule"] == "stop", exits
    # the gap price, not the level: a stop fills at the bar's open when the bar gapped through it, so
    # `<=` would pass on 99.37 as well and could not tell the right number from the wrong one
    assert exits[0]["px"] == 90.0, exits
    assert exits[0]["t"].endswith("11:00:00 ET") or "11:00" in str(exits[0]["t"]), exits
