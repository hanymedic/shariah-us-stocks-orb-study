"""B5: the replay's account B sends its second half as its own order, by the live rule.

Live (monday/accounts.py `enter`): B's first half is a bracket; once the broker accepts it, the second
half is sent as a stop-only order, its quote age tested again at that send against
`second_half_max_quote_age_sec` (6 s). Each half fills on its own and is levelled from its own fill
(§6.4, §6.7); the second half becomes the runner only after the first half's target, and its stop
then moves to ITS OWN entry (L7, §7.2). A second half whose first half never filled is a stop-only
position: no target, no candle exit. The replay sent one order for both halves at one price.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import books as BK                               # noqa: E402
from monday.replay import engine as E                               # noqa: E402
from test_replay_ea24_candle_exit_quote import _day                 # noqa: E402

ENTRY_MINUTE = 166              # the decision is at bar 165's close; the orders rest in minute 166
SEND = ENTRY_MINUTE * 60 + 2.0  # the first send; it arrives 0.5 s later, the second send then


def _run(edit=None):
    day, bars, hist, tape = _day()
    path = tape[("SYM00", day)][ENTRY_MINUTE]
    if edit:
        edit(path.events)
        path.events.sort(key=lambda e: e[0])
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"), books=[BK.B_ACCOUNT])
    return res


def _ask(events, t, ask):
    events.append((t, round(ask - 0.04, 4), ask, ask))


def _raise(events, upto, ask=101.50):
    for n, e in enumerate(events):
        if SEND < e[0] <= upto:
            events[n] = (e[0], round(ask - 0.04, 4), ask, ask)


def test_with_one_price_on_the_path_both_halves_fill_as_before():
    res = _run()
    kinds = [(t["kind"], t["shares"]) for t in res.trades]
    assert kinds == [("target", 98.0), ("b_runner_ema9", 99.0)], kinds


def test_each_half_fills_on_its_own_arrival_and_keeps_its_own_entry():
    # the ask jumps over the limit between the first arrival (+0.5 s) and the second (+1.0 s); the
    # second half waits and fills at the next ask under the limit, which is lower
    res = _run(lambda ev: _ask(ev, SEND + 0.7, 101.50))
    first, runner = res.trades[0], res.trades[-1]
    assert first["kind"] == "target" and first["shares"] == 98.0
    assert runner["shares"] == 99.0
    assert first["entry"] == BK.paid_price(101.3203)
    assert runner["entry"] == BK.paid_price(101.2797), "the runner is priced at its own fill"
    e = [x for x in res.entries if x["book"] == "B"][0]
    assert e["second_half"]["filled"] is True and e["second_half"]["fill_how"] == "waited"


def test_a_second_half_that_never_fills_leaves_the_first_half_alone():
    def edit(ev):
        _ask(ev, SEND + 0.7, 101.50)
        _raise(ev, SEND + 12.0)
    res = _run(edit)
    kinds = [(t["kind"], t["shares"]) for t in res.trades]
    assert kinds == [("target", 98.0)], kinds
    e = [x for x in res.entries if x["book"] == "B"][0]
    assert e["filled"] is True and e["second_half"]["filled"] is False


def test_a_second_half_without_its_first_is_stop_only():
    # the first half meets an ask over its limit on arrival and no ask under it in its window; the
    # second half, resting half a second longer, fills on an ask that comes in after the first's end
    def edit(ev):
        _ask(ev, SEND + 0.2, 101.50)
        _raise(ev, SEND + 12.0)
        _ask(ev, SEND + 10.8, 101.30)
    res = _run(edit)
    e = [x for x in res.entries if x["book"] == "B"][0]
    assert e["filled"] is False and e["second_half"]["filled"] is True
    kinds = [(t["kind"], t["shares"]) for t in res.trades]
    # no target leg and no runner: the first half's target minute and the EMA9 close pass it by
    assert len(kinds) == 1 and kinds[0][1] == 99.0, kinds
    assert kinds[0][0] in ("time", "stop", "quote-defect"), kinds


def test_the_second_halfs_quote_age_is_tested_again_at_its_own_send(monkeypatch):
    # the decision quote printed at SEND - 2 s; at the second send it is 2.5 s old
    monkeypatch.setattr(BK, "SECOND_HALF_MAX_QUOTE_AGE_S", 2.0)
    res = _run()
    kinds = [(t["kind"], t["shares"]) for t in res.trades]
    assert kinds == [("target", 98.0)], kinds
    e = [x for x in res.entries if x["book"] == "B"][0]
    assert e["second_half"]["refused_stale_at_send"] is True
    assert e["second_half"]["age_at_send_s"] == 2.5


def test_the_second_half_age_limit_is_the_live_configs():
    cfg = json.load(open(os.path.join(ROOT, "monday", "config.json")))
    assert BK.SECOND_HALF_MAX_QUOTE_AGE_S == float(cfg["data"]["second_half_max_quote_age_sec"])


# ------------------------------------------------------------------ the book, directly
def _book():
    return BK.BookAccount(BK.B_ACCOUNT)


def test_the_runner_stop_moves_to_its_own_entry():
    acct = _book()
    pos = acct.open("AAA", 100.0, 20, 99.35, 101.30, 10,
                    halves=((10, 100.0, 99.35), (10, 99.80, BK.stop_for(BK.B_ACCOUNT, 99.80))))
    bar = {"i": 20, "o": 101.0, "h": 101.40, "l": 100.90, "c": 101.2}
    outs = BK.b_exits_for_bar(bar, pos, 20, {"bid": 101.2, "policy": "stop_first"})
    assert [o["kind"] for o in outs] == ["target"]
    assert pos["b"]["runner_stop"] == 99.80, "the runner's stop is its own entry, not the blend"


def test_a_second_half_alone_has_no_target_and_no_candle_exit():
    acct = _book()
    pos = acct.open("AAA", 100.0, 10, 99.35, 101.30, 10,
                    halves=((0, None, None), (10, 100.0, 99.35)))
    assert pos["shares"] == 10 and pos["target"] is None
    up = {"i": 20, "o": 101.0, "h": 101.60, "l": 100.90, "c": 100.95}
    assert BK.b_exits_for_bar(up, pos, 20, {"bid": 100.9, "policy": "stop_first",
                                            "ema9": 101.5, "vwap": 101.4}) == []
    down = {"i": 21, "o": 99.6, "h": 99.7, "l": 99.30, "c": 99.4}
    outs = BK.b_exits_for_bar(down, pos, 21, {"bid": 99.3, "policy": "stop_first"})
    assert [(o["kind"], o["shares"]) for o in outs] == [("stop", 10)]
