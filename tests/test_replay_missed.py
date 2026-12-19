"""The missed book and its decision rule (§9, item 22)."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import missed as M   # noqa: E402


def _entry(first_ask=101.0, ret=None, filled=False):
    return {"book": "V0", "symbol": "AAA", "i": 10, "limit": 100.02, "filled": filled,
            "first_ask_after_cancel": first_ask, "returned_within_60s": ret}


def _bars(path):
    """A day of flat bars, then the given closes from minute 11."""
    out = [{"i": i, "o": 100.0, "h": 100.2, "l": 99.8, "c": 100.0, "v": 1000} for i in range(390)]
    for i, c in enumerate(path, start=11):
        out[i] = {"i": i, "o": c, "h": c, "l": c, "c": c, "v": 1000}
    return out


def test_a_cancelled_entry_opens_at_the_first_ask_after_the_cancel():
    rows = M.build([_entry(first_ask=101.25, ret=False)], {"AAA": _bars([101.0])}, day="D")
    assert len(rows) == 1 and rows[0]["entry"] == 101.25
    assert rows[0]["group"] == "ran"


def test_a_filled_entry_is_not_a_missed_position():
    assert M.build([_entry(filled=True)], {"AAA": _bars([101.0])}) == []


def test_the_split_is_the_60_second_rule():
    rows = M.build([_entry(ret=True), _entry(ret=False)], {"AAA": _bars([101.0])})
    assert sorted(r["group"] for r in rows) == ["ran", "returned"]
    assert M.build([_entry(ret=None)], {"AAA": _bars([101.0])}) == []


def test_the_missed_position_is_measured_in_percent_of_notional():
    rows = M.build([_entry(first_ask=100.0, ret=False)], {"AAA": _bars([100.0] * 379)})
    assert rows[0]["return_pct_before_costs"] == pytest.approx(0.0) and rows[0]["exit"] == "time"
    hit = M.build([_entry(first_ask=100.0, ret=False)], {"AAA": _bars([101.4] * 379)})
    assert hit[0]["exit"] == "target" and hit[0]["return_pct_before_costs"] == pytest.approx(1.30)


def _rows(group, n, ret_pct, spread=0.0):
    return [{"group": group, "return_pct": ret_pct + (spread if k % 2 else -spread)}
            for k in range(n)]


FILLED = [0.2, -0.4, 0.1, 0.3, -0.2, 0.0, 0.25, -0.15, 0.05, 0.1] * 3


def test_the_ran_group_moves_the_offset_only_after_20_trades_and_one_standard_error():
    few = M.decide(_rows("ran", 19, 2.0), FILLED, sessions_seen=12, basis="gross")
    assert few["moves"] == [] and few["groups"]["ran"]["fires"] is False
    thin = M.decide(_rows("ran", 25, 0.05), FILLED, sessions_seen=12, basis="gross")
    assert thin["moves"] == []                        # under one standard error
    clear = M.decide(_rows("ran", 25, 2.0), FILLED, sessions_seen=12, basis="gross")
    assert [m["lever"] for m in clear["moves"]] == ["offset"]
    assert clear["offset_bps"] == 5.0 and clear["cap_bps"] == 6.0
    assert clear["groups"]["ran"]["at_final_step"] is True


def test_the_returned_group_moves_the_window_to_20_s_and_stops_there():
    out = M.decide(_rows("returned", 25, 2.0), FILLED, window_s=10.0, sessions_seen=12, basis="gross")
    assert [m["lever"] for m in out["moves"]] == ["window"] and out["window_s"] == 20.0
    again = M.decide(_rows("returned", 25, 2.0), FILLED, window_s=20.0, sessions_seen=12, basis="gross")
    assert again["moves"] == []                       # 20 s is the last step
    assert again["groups"]["returned"]["at_final_step"] is True


def test_a_group_at_its_final_step_does_not_move_while_the_other_still_can():
    out = M.decide(_rows("ran", 25, 2.0) + _rows("returned", 25, 2.0), FILLED, offset_bps=5.0,
                   cap_bps=6.0, window_s=10.0, sessions_seen=12, basis="gross")
    assert [m["lever"] for m in out["moves"]] == ["window"]   # only the window group moves
    assert out["groups"]["ran"]["at_final_step"] is True


def test_each_group_moves_only_its_own_lever():
    out = M.decide(_rows("ran", 25, 2.0) + _rows("returned", 25, 2.0), FILLED,
                   sessions_seen=12, basis="gross")
    levers = sorted(m["lever"] for m in out["moves"])
    assert levers == ["offset", "window"]
    assert out["window_s"] == 20.0
    assert out["groups"]["returned"]["at_final_step"] is True
    assert out["groups"]["ran"]["at_final_step"] is True      # it moved too, each on its own lever


# --------------------------------------------------- item 4: the flat is the 15:50 bar, index 379
def test_the_time_exit_is_the_bar_whose_close_is_1550_not_the_next_one():
    """FLAT_I was 380, one minute past the flatten. A bar at 15:51 must not decide the exit."""
    from monday.replay import signals as sig
    assert M.FLAT_I == sig.FLAT_I == 379
    bars = _bars([100.0] * 379)
    bars[379] = {"i": 379, "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "v": 1000}   # 15:50
    bars[380] = {"i": 380, "o": 100.0, "h": 100.0, "l": 100.0, "c": 50.0, "v": 1000}    # 15:51
    rows = M.build([_entry(first_ask=100.0, ret=False)], {"AAA": bars})
    assert rows[0]["exit"] == "time"
    assert rows[0]["return_pct_before_costs"] == pytest.approx(0.0), "the 15:51 bar leaked into the exit"


def test_a_stop_or_target_on_the_1551_bar_cannot_fire():
    bars = _bars([100.0] * 379)
    bars[379] = {"i": 379, "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "v": 1000}
    bars[380] = {"i": 380, "o": 100.0, "h": 120.0, "l": 80.0, "c": 100.0, "v": 1000}
    rows = M.build([_entry(first_ask=100.0, ret=False)], {"AAA": bars})
    assert rows[0]["exit"] == "time"


# --------------------------------------------------- item 2(c): the 10-session gate
def test_no_lever_moves_before_the_tenth_session():
    """§9: the rule is read after 10 sessions. A clear gap on session 9 is not a verdict."""
    rows = _rows("ran", 25, 2.0) + _rows("returned", 25, 2.0)
    nine = M.decide(rows, FILLED, sessions_seen=9, basis="gross")
    assert nine["moves"] == [] and nine["gate"].startswith("closed")
    assert nine["groups"]["ran"]["fires"] is False
    assert nine["offset_bps"] == 2.0 and nine["window_s"] == 10.0     # the levers did not move
    ten = M.decide(rows, FILLED, sessions_seen=10, basis="gross")
    assert sorted(m["lever"] for m in ten["moves"]) == ["offset", "window"]
    assert ten["gate"] == "open"


def test_a_missing_session_count_is_unknown_not_zero_and_not_ten():
    """A gate with no evidence cannot be read as passed: it does not move a lever, and it says why."""
    out = M.decide(_rows("ran", 25, 2.0), FILLED)
    assert out["moves"] == [] and out["sessions_seen"] is None
    assert out["gate"].startswith("unknown")
    assert out["groups"]["ran"]["fires"] is False


# --------------------------------------------------- item 2(a): B's exits beside A's
def _path(closes, highs=None, lows=None):
    out = []
    for i, c in enumerate(closes):
        out.append({"i": i, "o": c, "h": (highs[i] if highs else c), "l": (lows[i] if lows else c),
                    "c": c, "v": 1000})
    return out


def test_b_is_two_halves_and_the_second_half_runs_after_the_first_half_hits_target():
    """Half 1 takes the target at +1.30%; half 2's stop moves to the entry and it holds to 15:50."""
    n = 60
    bars = _path([100.0] * n)
    bars[10] = {"i": 10, "o": 100.0, "h": 101.5, "l": 100.0, "c": 101.4, "v": 1000}   # target prints
    bars[40] = {"i": 40, "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "v": 1000}   # back to entry
    for i in range(11, 40):
        bars[i] = {"i": i, "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "v": 1000}
    bars[59] = {"i": 59, "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "v": 1000}
    ret, kind, amb = M.track_b(100.0, bars, 0)
    assert kind == "target/breakeven runner", kind
    assert ret == pytest.approx(0.65, abs=1e-9)      # half 1 at +1.30%, half 2 at 0.00%
    # the same bar printed the target and the entry, so the runner's exit in that bar is ambiguous
    # by construction: the conservative reading takes the stop, which is the entry, and it is flagged
    assert amb is True


def test_b_before_the_first_half_reaches_target_both_halves_carry_the_same_stop():
    bars = _path([100.0] * 30)
    bars[5] = {"i": 5, "o": 100.0, "h": 100.0, "l": 99.0, "c": 99.0, "v": 1000}
    ret, kind, _ = M.track_b(100.0, bars, 0)
    assert kind == "stop/stop"
    assert ret == pytest.approx(-0.65, abs=1e-9)


def test_b_half_two_stops_at_the_entry_after_the_target_not_below_it():
    """After half 1's target, a pullback to the entry stops half 2 at breakeven, not at the old stop."""
    bars = _path([100.0] * 40)
    bars[3] = {"i": 3, "o": 100.0, "h": 101.4, "l": 100.0, "c": 101.4, "v": 1000}
    bars[8] = {"i": 8, "o": 100.0, "h": 100.0, "l": 99.99, "c": 99.99, "v": 1000}
    ret, kind, _ = M.track_b(100.0, bars, 0)
    assert kind == "target/breakeven runner"
    assert ret == pytest.approx(0.65, abs=1e-9)


def test_b_holds_to_the_flat_when_half_one_never_hits_target_or_stop():
    """Neither half is resolved by a level: both exit at the 15:50 close, at +0.50%."""
    bars = _path([100.0] * 379 + [100.5])
    bars[379] = {"i": 379, "o": 100.0, "h": 100.5, "l": 100.0, "c": 100.5, "v": 1000}
    ret, kind, _ = M.track_b(100.0, bars, 0)
    assert kind == "time/time"
    assert ret == pytest.approx(0.5, abs=1e-9)


def test_a_missed_row_carries_beside_its_a_result_a_b_result():
    rows = M.build([_entry(first_ask=100.0, ret=False)], {"AAA": _bars([101.4] * 379)})
    assert rows[0]["exit"] == "target" and rows[0]["return_pct_before_costs"] == pytest.approx(1.30)
    # the first half takes the target; the runner leaves on §7's candle rule, and with no recorded
    # quote path that exit is the missing-quote case, so the label names the class it left in
    assert rows[0]["b_exit"].startswith("target/"), rows[0]["b_exit"]
    assert rows[0]["b_pct"] is not None and rows[0]["b_pct"] != rows[0]["return_pct"]


def test_the_two_exit_rules_are_decided_side_by_side_and_never_pooled():
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 0.1} for _ in range(25)]
    out = M.decide_both(rows, FILLED, FILLED, sessions_seen=12, basis="gross")
    assert set(out) >= {"a", "b", "moves_source"}
    assert [m["lever"] for m in out["a"]["moves"]] == ["offset"]
    assert out["b"]["moves"] == [] or out["b"]["exit_rule"] == "b_pct"
    assert out["b"]["exit_rule"] == "b_pct" and out["a"]["exit_rule"] == "return_pct"


# --------------------------------------------------- item 2(c) in the report: the count is visible
def test_the_report_prints_the_sessions_the_replay_ran_and_the_gate_it_opens():
    from monday.replay import report as RPT
    md = RPT.render(RPT.build([], [], meta={"sessions_run": 12}))
    assert "The replay ran 12 session(s)" in md and "gate is open" in md
    assert "can only suppress a move and never create one" in md
    md2 = RPT.render(RPT.build([], [], meta={"sessions_run": 4}))
    assert "gate is closed: 4 of 10" in md2


# --------------------------------------------------- item 2(b): the netting, portfolio against portfolio
def _trade(book, sym, entry_minute, entry, shares, pnl):
    return {"book": book, "symbol": sym, "entry_minute": entry_minute, "exit_minute": entry_minute + 5,
            "entry": entry, "shares": shares, "pnl": pnl}


def test_the_displaced_trade_is_the_books_next_filled_trade_after_the_cancel():
    rows = [{"book": "V0", "symbol": "AAA", "i": 10, "minute": 11, "group": "ran",
             "return_pct": 2.0, "b_pct": 1.0, "slot_trade_pct": None}]
    trades = [_trade("V0", "ZZZ", 5, 50.0, 100, 500.0),          # before the cancel: not the slot
              _trade("V0", "BBB", 20, 100.0, 50, -250.0),        # the slot: -5% of notional
              _trade("V0", "CCC", 30, 10.0, 10, 1.0)]
    M.attach_slot_trades(rows, trades)
    assert rows[0]["slot_symbol"] == "BBB"
    assert rows[0]["slot_trade_pct"] == pytest.approx(-5.0)
    assert rows[0]["net_pct"] == pytest.approx(7.0)              # 2.0 - (-5.0)
    assert rows[0]["b_net_pct"] == pytest.approx(6.0)


def test_another_books_trade_is_not_the_slot_trade():
    rows = [{"book": "V0", "symbol": "AAA", "i": 10, "minute": 11, "group": "ran",
             "return_pct": 2.0, "b_pct": 1.0, "slot_trade_pct": None}]
    M.attach_slot_trades(rows, [_trade("V2", "BBB", 20, 100.0, 50, -250.0)])
    assert rows[0]["slot_trade_pct"] is None and rows[0]["net_pct"] is None


def test_a_displaced_winner_can_turn_the_missed_set_negative():
    """The whole point of §9: skipping a trade costs us the slot trade's return, not zero."""
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 2.0, "net_pct": -1.0, "b_net_pct": -1.0}
            for _ in range(25)]
    out = M.decide(rows, FILLED, sessions_seen=12)
    g = out["groups"]["ran"]
    assert g["gross"]["mean_pct"] == pytest.approx(2.0)
    assert g["mean_pct"] == pytest.approx(-1.0)          # the netted mean is what decides
    assert g["fires"] is False and g["moves" if False else "basis"] == "net"
    assert out["moves"] == []
    assert g["why_not"] == "the gap does not clear one standard error"


def test_an_unmatched_row_is_counted_not_netted_against_zero():
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 2.0, "net_pct": 2.0, "b_net_pct": 2.0}
            for _ in range(22)]
    rows += [{"group": "ran", "return_pct": 2.0, "b_pct": 2.0, "net_pct": None, "b_net_pct": None}
             for _ in range(8)]
    g = M.decide(rows, FILLED, sessions_seen=12)["groups"]["ran"]
    assert g["unmatched"] == 8 and g["n"] == 22
    assert g["gross"]["n"] == 30


def test_with_no_displaced_trade_matched_the_rule_does_not_fire_and_says_why():
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 2.0, "net_pct": None, "b_net_pct": None}
            for _ in range(30)]
    out = M.decide(rows, FILLED, sessions_seen=12)
    assert out["moves"] == [] and out["groups"]["ran"]["fires"] is False
    assert "no displaced trade matched" in out["groups"]["ran"]["why_not"]


def test_the_b_comparison_nets_on_the_b_exit():
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 0.65, "net_pct": 1.0, "b_net_pct": -0.35}
            for _ in range(25)]
    out = M.decide_both(rows, FILLED, FILLED, sessions_seen=12)
    assert out["a"]["groups"]["ran"]["mean_pct"] == pytest.approx(1.0)
    assert out["b"]["groups"]["ran"]["mean_pct"] == pytest.approx(-0.35)
    assert out["b"]["groups"]["ran"]["gross"]["mean_pct"] == pytest.approx(0.65)


# --------------------------------------------------- the section the run publishes
def test_the_report_publishes_the_missed_book_for_a_and_for_b_with_the_counts():
    from monday.replay import report as RPT
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 1.0, "net_pct": -1.0, "b_net_pct": -2.0,
             "slot_trade_pct": 3.0} for _ in range(22)]
    block = M.report_block(rows, FILLED, sessions_seen=12, ambiguous=3)
    assert block["rows"] == 22 and block["ambiguous_rows"] == 3 and block["slot_matched"] == 22
    assert block["slot_mean_pct"] == pytest.approx(3.0)
    md = RPT.render(RPT.build([], [], meta={"sessions_run": 12, "missed": block}))
    assert "The missed book (§9), netted" in md
    assert "Missed book, A exits" in md and "Missed book, B exits" in md
    assert "22 missed row(s) over 12 session(s)" in md and "3 row(s) ambiguous" in md
    assert "displaced trade subtracted" in md
    # EA-21: without the run's trades the block can only pool the books, and says so
    assert "pooled over every book" in md


def test_a_missed_book_that_fails_to_compute_is_published_as_a_failure_not_a_zero():
    from monday.replay import report as RPT
    md = RPT.render(RPT.build([], [], meta={"sessions_run": 12,
                                            "missed": {"error": "KeyError: bars"}}))
    assert "did not compute in this run" in md and "KeyError: bars" in md
    assert "Missed book, A exits" not in md


# --------------------------------------------------- item 3: the data-gap log
def test_every_name_day_that_could_not_be_evaluated_is_written_with_its_reason():
    from monday.replay import data_gap as GAP
    full = [{"i": i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 1000} for i in range(5)]
    day_bars = {"AAA": full, "BBB": full, "CCC": full, "DDD": full}
    rank = {"values": {"AAA": 1.0, "BBB": 1.0, "CCC": 1.0},          # DDD: no history at all
            "tradable": {"AAA", "BBB"},                              # CCC: ranked but outside 100
            "sessions_seen": {"AAA": 25, "BBB": 25, "CCC": 25}, "lookback": 20}
    atr = {"AAA": 0.5}                                               # BBB: no ATR
    rows = GAP.rows_for_day("2025-02-03", dict(day_bars, EEE=list(full)), rank, atr, lookback=20)
    got = {r["symbol"]: r["reason"] for r in rows}
    assert got == {"BBB": "no_atr", "CCC": "outside_the_tradable_100",
                   "DDD": "insufficient_history", "EEE": "insufficient_history"}
    c = GAP.counts(rows)
    assert c["rows"] == 4 and c["missing_data"] == 2 and c["rule_excluded"] == 2


def test_a_name_with_no_opening_range_bars_is_a_data_gap_at_the_0934_minute():
    """§13.5: a name with no 09:30-09:34 bar gets no trade and a data_gap record."""
    from monday.replay import data_gap as GAP
    bars = [None] * 5 + [{"i": i, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for i in range(5, 20)]
    rows = GAP.rows_for_day("D", {"AAA": bars}, {"values": {"AAA": 1.0}, "tradable": {"AAA"},
                                                "sessions_seen": {"AAA": 25}, "lookback": 20},
                            {"AAA": 1.0})
    assert rows == [{"day": "D", "symbol": "AAA", "reason": "no_opening_range", "minute": 4}]
    assert GAP.counts(rows)["missing_data"] == 1


def test_a_name_with_no_bars_at_all_is_missing_data_not_a_rule_exclusion():
    from monday.replay import data_gap as GAP
    full = [{"i": i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 1000} for i in range(5)]
    rows = GAP.rows_for_day("D", {"AAA": full}, {"values": {"AAA": 1.0}, "tradable": {"AAA"}},
                            {"AAA": 1.0})
    rows += GAP.rows_for_day("D", {}, {"values": {"ZZZ": 1.0}, "tradable": {"ZZZ"}}, {"ZZZ": 1.0})
    got = {r["symbol"]: r["reason"] for r in rows}
    assert got == {"ZZZ": "no_bars"}
    assert GAP.counts(rows)["missing_data"] == 1


def test_the_report_counts_the_gaps_and_separates_data_from_rule():
    from monday.replay import report as RPT
    md = RPT.render(RPT.build([], [], meta={"sessions_run": 3, "data_gap": {
        "rows": 7, "by_reason": {"no_bars": 4, "outside_the_tradable_100": 3},
        "missing_data": 4, "rule_excluded": 3, "file": "data_gap.jsonl"}}))
    assert "Name-days that could not be evaluated: 7" in md
    assert "4 of them are missing data" in md and "3 are the rule" in md
    assert "data_gap.jsonl" in md


def test_b_is_named_a_sensitivity_on_the_exit_rule_in_the_section_itself():
    from monday.replay import report as RPT
    rows = [{"group": "ran", "return_pct": 2.0, "b_pct": 1.0, "net_pct": 1.0, "b_net_pct": 0.0,
             "slot_trade_pct": 1.0} for _ in range(22)]
    block = M.report_block(rows, FILLED, sessions_seen=12)
    md = RPT.render(RPT.build([], [], meta={"sessions_run": 12, "missed": block}))
    head = md.split("The missed book (§9), netted")[1].split("**Missed book, A exits")[0]
    assert "sensitivity on the exit rule, not a second strategy" in head
    assert "shares A's filled baseline" in head


def test_a_name_with_no_bars_at_all_is_a_day_level_data_gap_with_a_null_minute():
    """§2/§11.3: the row carries the name, the minute and the reason; a name that could not be
    evaluated at all has no minute in which it could have been judged, so the minute is null rather
    than invented."""
    from monday.replay import data_gap as GAP
    rows = GAP.rows_for_day("2025-03-03", {"AAA": [{"i": 0, "o": 1, "h": 1, "l": 1, "c": 1, "v": 9}]},
                            rank={"values": {"AAA": 1.0, "BBB": 2.0}, "tradable": {"AAA"},
                                  "sessions_seen": {"AAA": 25, "BBB": 25}},
                            atr={"AAA": 0.1}, lookback=20)
    bbb = [r for r in rows if r["symbol"] == "BBB"]
    assert len(bbb) == 1
    assert bbb[0]["reason"] == "no_bars" and bbb[0]["minute"] is None
    assert bbb[0]["day"] == "2025-03-03"


def _day(closes, holes=()):
    """A minute-indexed day of `closes` with the given minutes absent (no trade, no bar)."""
    bars = [{"i": i, "o": c, "h": c, "l": c, "c": c, "v": 100} for i, c in enumerate(closes)]
    for h in holes:
        bars[h] = None
    return bars


def test_a_missed_a_position_with_no_bar_at_the_flatten_exits_at_the_last_minute_that_traded():
    """bars[FLAT_I] can be None: the position must not close at its entry price (a 0.00% result)."""
    closes = [10.0] * (M.FLAT_I + 5)
    closes[M.FLAT_I - 1] = 10.05           # +0.5%: past neither the stop nor the target
    bars = _day(closes, holes=(M.FLAT_I,))
    assert bars[M.FLAT_I] is None
    pct, kind = M.track_a(10.0, bars, start_i=10)
    assert kind == "time"
    assert pct == pytest.approx(0.5), "the exit is the last traded minute's close, not the entry"


def test_a_missed_a_position_whose_day_never_trades_after_entry_is_still_a_zero_and_says_so():
    bars = _day([10.0] * (M.FLAT_I + 1), holes=tuple(range(10, M.FLAT_I + 1)))
    pct, kind = M.track_a(10.0, bars, start_i=10)
    assert kind == "time"
    assert pct == pytest.approx(0.0)
