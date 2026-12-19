"""EA-14, the manual path: `monday.engine close` before the day's flat time refuses instead of force-selling.

`force=True` is hardcoded in `flatten_all`, and the automatic callers are gated on the clock: `on_minute`
under `hhmm >= flat_by`, and `close()` reached from run_session's flat or confirm branch. `main(["close"])`
is the timer command and had no time check at all, so run by hand at 10:00 it liquidated around a buy
whose cancel the broker never confirmed.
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
import monday.engine as E                  # noqa: E402


def _engine_with_a_blocked_buy(tmp_path):
    """A held position plus a working buy whose cancel the broker refuses, on a pre-opened home."""
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    assert a.pending, "the fixture has no working buy, so nothing could block"
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    # the cancel is refused, the reads still answer: the case where a buy may still fill
    a.client.delete = lambda path: (500, {"error": "boom"})
    return eng


def _run_main(monkeypatch, eng, hhmm):
    monkeypatch.setattr(E, "now_et", lambda: base.at(hhmm))
    # the engine's own clock is what `main(["close"])` reads, and the fixture's was built at the pre-open
    monkeypatch.setattr(eng, "clock", lambda: base.at(hhmm))
    monkeypatch.setattr(E, "MondayEngine", lambda home, *a, **k: eng)
    return E.main(["close", "--home", eng.home])


def _sells(eng):
    return [o for o in eng.accounts["A"].client.orders.values()
            if o.get("side") == "sell" and o.get("type") == "market"]


def test_close_before_the_flat_time_refuses_and_posts_nothing(tmp_path, monkeypatch, capsys):
    eng = _engine_with_a_blocked_buy(tmp_path)
    rc = _run_main(monkeypatch, eng, "10:00")
    out = capsys.readouterr()
    assert rc == 2, out.out + out.err
    doc = json.loads(out.out)
    assert doc.get("refused") and "10:00" in doc["refused"] and "15:50" in doc["refused"], doc
    assert "REFUSED" in out.err
    assert _sells(eng) == [], "a manual close force-sold before the deadline: %r" % (_sells(eng),)
    # and it did not mark the session refused: the day is still owed its flatten
    assert not eng.state.get("session_refused"), eng.state.get("session_refused")


def test_close_at_the_flat_time_flattens(tmp_path, monkeypatch, capsys):
    eng = _engine_with_a_blocked_buy(tmp_path)
    rc = _run_main(monkeypatch, eng, "15:51")
    out = capsys.readouterr()
    assert rc == 0, out.out + out.err
    # A close is usually a process of its own, and `attach_accounts` starts it with an empty `pending`.
    # Before the fix this close sold around the live buy and recorded nothing, because `unconfirmed`
    # was empty rather than because anything was safe. Adopting the broker's working orders before the
    # cancel is what makes the record mean something.
    assert _sells(eng), "at the deadline the close must flatten: the position would ride into the close"
    recs = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    forced = [r for r in recs if r.get("kind") == "forced_flatten_over_unconfirmed"]
    assert forced, [r.get("kind") for r in recs]
    buy_id = [o["id"] for o in eng.accounts["A"].client.orders.values()
              if o.get("side") == "buy"][0]
    assert buy_id in forced[0]["orders_unconfirmed"], (buy_id, forced[0])
    syslog = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    adopted = [r for r in syslog if r.get("event") == "orders_adopted"]
    assert adopted and buy_id in adopted[0]["orders"], adopted
