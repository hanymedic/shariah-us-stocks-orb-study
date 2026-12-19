"""GR-10 and GR-11: what a mid-session restart used to lose.

GR-10. `save_state` kept the entry, the pending orders and the cooldown map, but not the legs that
protect a filled position, nor the record of which orders and legs had already been read. After a
restart (`Restart=always`) a stop or target that filled at the broker was never recorded: no trade
row, no cooldown, no stop ban, so the name could be bought again straight after its stop. B's halves
are keyed by the integers 1 and 2, which JSON writes back as strings, so its runner logic found no
halves and never ran.

GR-11. The opening equity and the stop level were not saved either. On restart `preopen` returns
early and `stop_level()` fixes 2% below the equity at that moment: an account down 1.5% that restarts
stops at about 3.5% below the open. For the virtual books, `halted_for_day` was not saved, so a book
that had hit its own stop traded again.
"""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.engine import MondayEngine                           # noqa: E402
from test_monday_engine import build, at, DAY                    # noqa: E402


def rebuild(tmp_path, eng, cfg, clock="10:30"):
    """The process systemd starts after the old one exits: same home, same state.json."""
    eng2 = MondayEngine(str(tmp_path), cfg=cfg, market=eng.market, clients=eng.clients,
                        clock=lambda: at(clock))
    eng2.attach_accounts()
    assert eng2.load_state(DAY), "the restart did not read the day's state"
    return eng2


def test_a_restart_keeps_the_broker_legs_so_a_stop_that_fills_is_recorded(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    a = eng.accounts["A"]
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    assert a.exit_legs, "the entry's bracket legs were not watched before the restart"
    eng.save_state()

    eng2 = rebuild(tmp_path, eng, cfg)
    a2 = eng2.accounts["A"]
    assert a2.exit_legs, "the legs of the filled position did not survive the restart"

    stop = [r for r in a2.exit_legs if r["kind"] == "stop"][0]
    eng2.clients["A"].fill_leg(stop["order_id"], "stop", 99.35)
    a2.reconcile()

    assert a2.closed and a2.closed[-1]["rule"] == "stop", "the stop that filled was not recorded"
    assert a2.closed[-1]["qty"] == 10
    assert "AAA" in a2.stopped, "no stop ban: the name could be bought again straight after its stop"
    assert a2.blocked.get("AAA"), "no cooldown started"
    assert not a2.held()


def test_b_halves_survive_a_restart_as_integers(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    b = eng.accounts["B"]
    b.enter("AAA", 100.0, {}, qty=10)
    b.refresh()
    assert b.entries["AAA"]["halves"], "both halves must be open for this test to mean anything"
    eng.save_state()

    eng2 = rebuild(tmp_path, eng, cfg)
    halves = eng2.accounts["B"].entries["AAA"]["halves"]
    assert 2 in halves, "B's runner found no second half after the restart: %r" % (list(halves),)
    assert "2" not in halves, "the halves came back keyed by strings"


def test_a_restart_does_not_move_the_daily_stop(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    a = eng.accounts["A"]
    a.refresh()
    a.set_opening_equity(a.equity)                   # the open: 100,000, so the floor is 98,000
    assert a.stop_level() == pytest.approx(98000.0)
    eng.clients["A"].account["equity"] = "98500"     # down 1.5% when the process dies
    eng.save_state()

    eng2 = rebuild(tmp_path, eng, cfg)
    a2 = eng2.accounts["A"]
    a2.refresh()
    assert a2.equity == pytest.approx(98500.0)
    assert a2.stop_level() == pytest.approx(98000.0), \
        "the floor was re-fixed from the equity at the restart, not the open"
    assert a2.daily_stop_hit() is False


def test_a_book_that_hit_its_stop_stays_halted_across_a_restart(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    book = eng.books.books["V0"]
    book.start_session(at="09:30")
    book.equity = 90000.0
    book.halted_for_day = True
    level = book.day_stop_level
    eng.save_state()

    eng2 = rebuild(tmp_path, eng, cfg)
    b2 = eng2.books.books["V0"]
    assert b2.halted_for_day is True, "a book that had hit its stop traded again after the restart"
    assert b2.day_stop_level == pytest.approx(level)
    assert b2.open_equity == pytest.approx(book.open_equity)
