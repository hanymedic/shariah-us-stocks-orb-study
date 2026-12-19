"""The five virtual books: slots, cash, cooldown, the ATR stop, no target, and the post-hoc filter."""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata                                    # noqa: E402
from monday.books import BookSet, VirtualBook, apply_inplay_filter   # noqa: E402

EST = fakes.EST
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30,
       "books": {"V0": {"stop": "pct", "target": True},
                 "V1": {"stop": "pct", "target": True, "inplay_filter": True, "top_n_relative_volume": 20,
                       "declaration_note": "the published replication of this filter lost money before costs"},
                 "V2": {"stop": "atr", "atr_mult": 1.0, "target": True},
                 "V3": {"stop": "pct", "target": False},
                 "V4": {"stop": "atr", "atr_mult": 1.0, "target": False, "inplay_filter": True},
                 "V5": {"stop": "pct", "target": True, "entry_offset_bps": 5, "entry_offset_cap_bps": 6},
                 "V6a": {"stop": "pct", "target": False, "profit_floor_pct": 1.30, "giveback_pct": 40,
                         "declaration_note": "not free: a gap through the floor fills below it"},
                 "V6b": {"stop": "pct", "target": False, "profit_floor_pct": 0.65, "giveback_pct": 40,
                         "declaration_note": "not free: a gap through the floor fills below it"}},
       "inplay": {"min_gap_pct": 1.0, "min_premarket_volume_ratio": 1.0, "decided": False}}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def market(prices, when="10:00"):
    m = marketdata.ReplayMarket(list(prices))
    m.load({}, {s: (bid, ask, at(when)) for s, (bid, ask) in prices.items()})
    for s, (bid, ask) in prices.items():
        m.last_trade[s] = (bid, at(when))
    return m


def settled(*books, m, when="10:01"):
    """SPEC v09 §8.2: an entry is a limit sent at the cycle and read against the ask path at the next
    one. With the ask unchanged, the order meets it on arrival and fills there."""
    for b in books:
        b.settle(at(when), m)


def sig(sym, rel=1.0, atr=None, rank=1):
    return {"symbol": sym, "ready": True, "rel_strength": rel, "atr14": atr, "rank": rank}


def test_two_slots_and_a_cooldown_per_book():
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    m = market({"AAA": (99.99, 100.0), "BBB": (99.99, 100.0), "CCC": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA", 3), sig("BBB", 2), sig("CCC", 1)], m)
    settled(book, m=m)
    assert set(book.positions) == {"AAA", "BBB"}
    assert book.rejections.get("no_slot") == 1
    # exit AAA at its stop, then it is in cooldown and cannot be re-entered
    m.load({}, {"AAA": (102.0, 102.02, at("10:05"))})
    book.on_minute(at("10:05"), [], m)
    assert "AAA" not in book.positions and book.cooldown.get("AAA") == "10:05"
    assert book.closed[0]["rule"] == "target"
    m.load({}, {"AAA": (99.99, 100.0, at("10:10"))})
    book.on_minute(at("10:10"), [sig("AAA", 5)], m)
    assert "AAA" not in book.positions and book.rejections.get("cooldown") == 1


def test_the_atr_book_widens_the_stop_and_the_plain_book_does_not():
    log = lambda *a: None
    m = market({"AAA": (99.99, 100.0)})
    v0 = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    v2 = VirtualBook("V2", CFG["books"]["V2"], CFG, log)
    v0.on_minute(at("10:00"), [sig("AAA", 1, atr=2.0)], m)
    v2.on_minute(at("10:00"), [sig("AAA", 1, atr=2.0)], m)
    settled(v0, v2, m=m)
    assert v0.positions["AAA"]["stop"] == pytest.approx(99.35)
    assert v2.positions["AAA"]["stop"] == pytest.approx(98.0)


def test_the_no_target_book_holds_through_the_target_until_the_close():
    log = lambda *a: None
    m = market({"AAA": (99.99, 100.0)})
    v0 = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    v3 = VirtualBook("V3", CFG["books"]["V3"], CFG, log)
    v0.on_minute(at("10:00"), [sig("AAA")], m)
    v3.on_minute(at("10:00"), [sig("AAA")], m)
    m.load({}, {"AAA": (102.0, 102.02, at("11:00"))})
    v0.on_minute(at("11:00"), [], m)
    v3.on_minute(at("11:00"), [], m)
    assert "AAA" not in v0.positions and v0.closed[0]["rule"] == "target"
    assert "AAA" in v3.positions and v3.positions["AAA"]["target"] is None
    v3.on_minute(at("15:50"), [], m, force_flat=True)
    assert "AAA" not in v3.positions and v3.closed[0]["rule"] == "time"


def test_v1_is_measured_from_v0s_trades_and_v4_runs_as_a_book():
    log = lambda *a: None
    books = BookSet(CFG, log)
    books.declare(at="2026-12-14 09:20:00 ET")
    assert books.books["V1"].variant.get("top_n_relative_volume") == 20
    m = market({"AAA": (99.99, 100.0), "BBB": (99.99, 100.0)})
    inplay = lambda sym: sym == "AAA"
    books.on_minute(at("10:00"), [sig("AAA", 2), sig("BBB", 1)], m, inplay=inplay)
    settled(*books.books.values(), m=m)
    assert "AAA" in books.books["V0"].positions and "BBB" in books.books["V0"].positions
    assert "BBB" not in books.books["V4"].positions
    assert "BBB" not in books.books["V1"].positions, "V1 trades only names in play"


def test_the_post_hoc_filter_keeps_only_names_that_were_in_play():
    trades = [{"symbol": "AAA", "pnl": 100.0, "rule": "target"},
              {"symbol": "BBB", "pnl": -50.0, "rule": "stop"},
              {"symbol": "CCC", "pnl": 10.0, "rule": "time"}]
    pre = {"AAA": {"gap_pct": 2.5, "premarket_ratio": 1.4},
           "BBB": {"gap_pct": 0.1, "premarket_ratio": 0.2},
           "CCC": {}}
    out = apply_inplay_filter(trades, pre, CFG)
    assert out["kept"] == 1 and out["removed"] == 2
    assert out["pnl_kept"] == 100.0 and out["pnl_removed"] == -40.0
    assert out["thresholds"]["decided"] is False


def test_no_book_can_exit_by_a_rule_it_did_not_declare(tmp_path):
    """The failure that would make every comparison worthless: a book's code drifting from its
    declaration. Each book is driven through a target, then a stop, then the close, and every exit
    it produces must be in the set its variant declares."""
    log = lambda *a: None
    declared = {"pct": {"stop", "target", "time"}, "atr": {"stop", "target", "time"}}
    for name, variant in CFG["books"].items():
        book = VirtualBook(name, variant, CFG, log)
        m = market({"AAA": (99.99, 100.0)})
        book.on_minute(at("10:00"), [sig("AAA", atr=1.0)], m)
        settled(book, m=m)
        assert book.positions, name
        p = book.positions["AAA"]
        if variant.get("stop") == "atr":
            assert p["stop"] == pytest.approx(100.0 - variant["atr_mult"] * 1.0), name
        else:
            assert p["stop"] == pytest.approx(p["entry"] * (1 - CFG["stop_loss_pct"] / 100.0), abs=0.01), name
        assert (p["target"] is None) is (not variant.get("target", True)), name
        m.load({}, {"AAA": (102.0, 102.02, at("10:30"))})
        book.on_minute(at("10:30"), [], m)
        m.load({}, {"AAA": (98.0, 98.02, at("11:00"))})
        book.on_minute(at("11:00"), [], m)
        book.on_minute(at("15:50"), [], m, force_flat=True)
        allowed = declared[variant.get("stop", "pct")]
        if not variant.get("target", True):
            allowed = allowed - {"target"}
        if variant.get("giveback_pct"):
            allowed = allowed | {"profit_floor", "trail_giveback"}
        rules = {c["rule"] for c in book.closed}
        assert rules <= allowed, (name, rules, allowed)
        if variant.get("target", True):
            assert "target" in rules, name
        for c in book.closed:
            if c["rule"] == "stop":
                # the stop fires on a trade, the way the broker's does; the bid is only the sale price
                assert c["trigger_source"] == "last_trade", (name, c)
                assert c["exit_source"] == "bid", (name, c)
                assert c["trigger_price"] == pytest.approx(98.0), (name, c)


@pytest.mark.parametrize("name,floor", [("V6a", 101.3), ("V6b", 100.65)])
def test_v6_holds_to_the_close_when_neither_the_floor_nor_the_trail_is_hit(name, floor):
    """The giveback branch must not swallow the 15:50 exit."""
    book = VirtualBook(name, dict(CFG["books"][name]), CFG, lambda *a: None)
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA")], m)
    settled(book, m=m)
    p = book.positions["AAA"]
    assert p["profit_floor"] == pytest.approx(floor) and p["giveback_pct"] == 40
    # +0.5%: below both floors, so there is no resting floor order, no trail, and only stop and 15:50
    m.load({}, {"AAA": (100.5, 100.52, at("11:00"))})
    book.on_minute(at("11:00"), [], m)
    assert "AAA" in book.positions and book.positions["AAA"].get("trail_level") is None
    assert book.positions["AAA"]["floor_order_price"] is None
    book.on_minute(at("15:50"), [], m, force_flat=True)
    assert [c["rule"] for c in book.closed] == ["time"]


@pytest.mark.parametrize("name,floor", [("V6a", 101.3), ("V6b", 100.65)])
def test_v6_moves_a_resting_floor_order_to_the_broker_and_a_gap_fills_below_it(name, floor):
    """The floor is a resting stop, so it survives the engine and can fill below itself on a gap."""
    rows = []
    book = VirtualBook(name, dict(CFG["books"][name]), CFG, lambda f, r: rows.append(r))
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA")], m)
    m.load({}, {"AAA": (103.0, 103.02, at("11:00"))})
    book.on_minute(at("11:00"), [], m)
    moved = [r for r in rows if r.get("kind") == "book_floor_order_moved"]
    assert moved and moved[0]["to"] == pytest.approx(floor) and moved[0]["from"] is None
    assert "broker" in moved[0]["where"]
    assert book.positions["AAA"]["floor_order_price"] == pytest.approx(floor)
    # a gap straight through the floor: the resting stop fills at the bid, below the floor
    m.load({}, {"AAA": (floor - 0.6, floor - 0.58, at("11:01"))})
    book.on_minute(at("11:01"), [], m)
    c = book.closed[0]
    assert c["rule"] == "profit_floor" and c["exit"] == pytest.approx(floor - 0.6)
    assert c["floor_price"] == pytest.approx(floor) and c["floor_gap_cents"] == pytest.approx(0.6)


@pytest.mark.parametrize("name,floor,trail", [("V6a", 101.3, 101.8), ("V6b", 100.65, 101.8)])
def test_v6_trails_forty_percent_of_the_gain_from_the_high_water_mark(name, floor, trail):
    rows = []
    book = VirtualBook(name, dict(CFG["books"][name]), CFG, lambda f, r: rows.append(r))
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA")], m)
    m.load({}, {"AAA": (103.0, 103.02, at("11:00"))})
    book.on_minute(at("11:00"), [], m)
    assert book.positions["AAA"]["high_water"] == pytest.approx(103.0)
    assert book.positions["AAA"]["trail_level"] == pytest.approx(trail)
    m.load({}, {"AAA": (101.75, 101.77, at("11:30"))})
    book.on_minute(at("11:30"), [], m)
    c = book.closed[0]
    assert c["rule"] == "trail_giveback" and c["exit"] == pytest.approx(101.75)
    assert c["trigger_source"] == "last_trade" and c["exit_source"] == "bid"


def test_an_engine_decided_exit_waits_for_a_live_quote():
    rows = []
    book = VirtualBook("V6a", dict(CFG["books"]["V6a"]), CFG, lambda f, r: rows.append(r))
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA")], m)
    m.load({}, {"AAA": (103.0, 103.02, at("11:00"))})
    book.on_minute(at("11:00"), [], m)
    # the trail is crossed, but the last quote is an hour old: the exit waits for a live one
    m.load({}, {"AAA": (101.75, 101.77, at("11:00"))})
    book.on_minute(at("11:30"), [], m)
    assert "AAA" in book.positions
    assert [r["kind"] for r in rows].count("trail_deferred_stale_quote") == 1
    m.load({}, {"AAA": (101.75, 101.77, at("11:31"))})
    book.on_minute(at("11:31"), [], m)
    assert book.closed and book.closed[0]["rule"] == "trail_giveback"


def test_the_top_twenty_by_relative_volume_is_the_whole_v1_and_v4_universe(tmp_path):
    """Built once, over the whole pool: membership does not depend on which name asks first."""
    from test_monday_engine import build as build_engine
    eng, cfg, symbols = build_engine(tmp_path)
    hist = {}
    bars = {}
    for i, sym in enumerate(["S%03d" % n for n in range(1, 41)]):
        # today's volume is the same for all, so the smallest prior mean (S040) gives the biggest ratio
        hist[sym] = {"mean_open5_volume": 1000.0 * (41 - i), "sessions": 14}
        bars[sym] = [{"t": "%sT09:30:00-05:00" % "2026-12-14", "o": 100, "h": 100, "l": 100, "c": 100, "v": 2000}]
    eng.state["open5_history"] = hist
    eng.market.load(bars, {}, minute=None)
    # L4: the set is declared at 09:35, from the first five minutes; asking before that returns a
    # filter that admits nothing, which is the point of the fix below.
    fn = eng._inplay_fn(at("09:36"))
    inside = [s for s in bars if fn(s)]
    assert len(inside) == 20
    assert "S040" in inside and "S001" not in inside
    # a name with no prior-session mean has no ratio and cannot be in play
    eng.market.load({"QQQ": [{"t": "%sT09:30:00-05:00" % "2026-12-14", "o": 100, "h": 100,
                              "l": 100, "c": 100, "v": 999999}]}, {}, minute=None)
    assert fn("QQQ") is False
    # asking in a different order does not move the boundary
    assert [s for s in reversed(list(bars)) if fn(s)] == list(reversed(inside))
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "preopen.jsonl"))]
    dec = [r for r in rows if r.get("kind") == "inplay_declared"]
    assert len(dec) == 1 and dec[0]["top_n"] == 20 and len(dec[0]["ranked"]) == 20


def test_the_v1_declaration_carries_the_replication_note():
    books = BookSet(CFG, lambda *a: None)
    doc = books.declare(at="2026-12-14 09:20:00 ET")
    assert doc["V1"]["params"]["top_n_relative_volume"] == 20
    assert "lost money before costs" in doc["V1"]["params"]["declaration_note"]
    real = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    assert real["books"]["V2"]["atr_mult_source"].startswith("calibrated on the whole pool")
    assert real["books"]["V2"]["atr_mult"] is None, "k is filled by the pool calibration, never typed in"
    assert doc["V6a"]["params"]["profit_floor_pct"] == 1.3
    assert doc["V6b"]["params"]["profit_floor_pct"] == 0.65
    for name in ("V6a", "V6b"):
        assert doc[name]["params"]["giveback_pct"] == 40
        assert doc[name]["params"]["target"] is False
        note = doc[name]["params"]["declaration_note"].lower()
        assert "gap" in note and "not free" in note, name
    assert set(doc) == {"V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b"}


def test_a_book_declared_before_the_session_is_the_book_that_runs():
    from monday.books import book_hash
    log = lambda *a: None
    books = BookSet(CFG, log)
    doc = books.declare(at="2026-12-14 09:20:00 ET")
    for name, entry in doc.items():
        assert entry["hash"] == book_hash(books.books[name].variant), name


def test_the_missed_comparison_is_in_percent_and_subtracts_the_displaced_trade():
    from monday.books import summarise_missed, MISSED_DECISION_RULE
    rows = [{"symbol": "AAA", "entry": 100.0, "pct": 1.0, "b_pct": 0.5,
             "displaced": "ZZZ", "candidates": {"3": {"filled": True}, "5": {"filled": True}, "10": {"filled": False}}},
            {"symbol": "BBB", "entry": 50.0, "pct": 2.0, "b_pct": 1.0,
             "displaced": None, "candidates": {"3": {"filled": False}, "5": {"filled": True}, "10": {"filled": True}}}]
    out = summarise_missed(rows, filled_pcts=[0.5, -0.25], displaced_pcts={"ZZZ": -0.5})
    assert out["missed"]["mean"] == pytest.approx(1.5)
    assert out["missed_net_of_displacement"]["n"] == 3
    # subtracting a losing displaced trade (-0.5) adds back its loss: (1.0 + 2.0 + 0.5) / 3
    assert out["missed_net_of_displacement"]["mean"] == pytest.approx((1.0 + 2.0 + 0.5) / 3, abs=1e-3)
    assert out["displaced_trades"] == 1
    assert out["candidates"]["5"]["would_have_filled"] == 2
    assert out["evaluable"] is False
    assert out["decision_rule"] == MISSED_DECISION_RULE
    # no single verdict over both groups: the decision is per group, and nothing moves on two trades
    assert "widen_one_step" not in out
    assert out["groups"]["ran"]["lever"] is None and out["groups"]["returned"]["lever"] is None


def test_the_step_rule_needs_twenty_trades_and_one_standard_error_in_that_group():
    from monday.books import summarise_missed_groups
    ran = [{"group": "ran", "pct": 1.0 + (i % 3) * 0.1} for i in range(20)]
    out = summarise_missed_groups(ran, filled_pcts=[0.1] * 20)
    assert out["ran"]["evaluable"] is True and out["ran"]["beats_filled"] is True
    tight = summarise_missed_groups(ran, filled_pcts=[1.09] * 20)
    assert tight["ran"]["evaluable"] is True and tight["ran"]["beats_filled"] is False
    assert tight["ran"]["lever"] is None and tight["ran"]["step"] is None
    few = summarise_missed_groups(ran[:19], filled_pcts=[0.1] * 20)
    assert few["ran"]["evaluable"] is False and few["ran"]["lever"] is None


def test_each_missed_group_moves_only_its_own_lever():
    """v04 §9 corrects v1.20: ran moves the offset to 5/6 bps, returned moves the window 10 s -> 20 s.

    A group that beats the filled set must not move the other group's lever, which is what the
    single combined verdict did.
    """
    from monday.books import summarise_missed_groups
    cfg = {"execution": {"entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3, "entry_window_sec": 10}}
    ran = [{"group": "ran", "pct": 1.0 + (i % 3) * 0.1} for i in range(25)]
    returned = [{"group": "returned", "pct": -0.5}] * 25
    out = summarise_missed_groups(ran + returned, filled_pcts=[0.1] * 30, cfg=cfg)
    assert out["ran"]["lever"] == "entry offset" and out["returned"]["lever"] is None
    assert out["ran"]["step"]["from"] == {"entry_offset_bps": 2.0, "entry_offset_cap_bps": 3.0}
    assert out["ran"]["step"]["to"] == {"entry_offset_bps": 5, "entry_offset_cap_bps": 6}
    # the ran group's verdict never touches the window
    assert out["ran"]["moves"] == "entry offset" and out["returned"]["moves"] is None

    back = [{"group": "returned", "pct": 1.0 + (i % 3) * 0.1} for i in range(25)]
    out2 = summarise_missed_groups(back + ran[:0] + [{"group": "ran", "pct": -0.5}] * 25,
                                  filled_pcts=[0.1] * 30, cfg=cfg)
    assert out2["returned"]["lever"] == "entry window" and out2["ran"]["lever"] is None
    assert out2["returned"]["step"]["to"] == {"entry_window_sec": 20}
    assert out2["returned"]["step"]["from"] == {"entry_window_sec": 10.0}
    assert out2["returned"]["moves"] == "entry window"
    # 20 s is the last step: at 20 s the returned group has nowhere to go
    at_end = summarise_missed_groups(back, filled_pcts=[0.1] * 30,
                                     cfg={"execution": {"entry_window_sec": 20}})
    assert at_end["returned"]["at_final_step"] is True
    assert at_end["returned"]["beats_filled"] is True and at_end["returned"]["moves"] is None
    assert at_end["returned"]["step"]["to"] == {"entry_window_sec": 20}


def test_v5_runs_the_wider_offset_as_a_whole_account():
    log = lambda *a: None
    cfg = dict(CFG)
    cfg["books"] = {"V5": {"stop": "pct", "target": True, "entry_offset_bps": 5, "entry_offset_cap_bps": 6}}
    books = BookSet(cfg, log)
    m = market({"AAA": (99.99, 100.0)})
    books.on_minute(at("10:00"), [sig("AAA")], m)
    settled(books.books["V5"], m=m)
    pos = books.books["V5"].positions["AAA"]
    # A2B-29: this line used to assert the offset price as the entry, which recorded a price never
    # quoted and derived the levels from it. The offset is the limit (the ceiling), the fill is the ask.
    assert pos["entry"] == pytest.approx(100.0)
    assert pos["limit"] == pytest.approx(round(100.0 * (1 + 5 / 10000.0), 2))
    assert pos["ask"] == 100.0 and pos["entry_offset_bps"] == 5
    assert pos["stop"] == pytest.approx(round(pos["entry"] * (1 - 0.0065), 2))


def test_the_two_missed_groups_are_judged_separately_and_never_combined():
    from monday.books import summarise_missed_groups
    rows = ([{"group": "returned", "pct": 1.0}] * 25) + ([{"group": "ran", "pct": -0.5}] * 25)
    out = summarise_missed_groups(rows, filled_pcts=[0.1] * 30)
    assert out["returned"]["evaluable"] is True and out["returned"]["beats_filled"] is True
    assert out["returned"]["lever"] == "entry window"
    assert out["returned"]["step"]["to"] == {"entry_window_sec": 20}
    assert out["ran"]["evaluable"] is True and out["ran"]["beats_filled"] is False
    assert out["ran"]["lever"] is None
    assert out["filled"]["n"] == 30
    assert "V5" in out["reading"]
    few = summarise_missed_groups([{"group": "returned", "pct": 5.0}] * 19, filled_pcts=[0.1] * 30)
    assert few["returned"]["evaluable"] is False and few["returned"]["beats_filled"] is False


def test_stops_trigger_on_the_last_trade_not_the_bid():
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA")], m)
    # the bid is below the stop but the last trade is not: the broker would not trigger, and neither do we
    m.load({}, {"AAA": (99.0, 99.02, at("10:05"))})
    m.last_trade["AAA"] = (100.10, at("10:05"))
    book.on_minute(at("10:05"), [], m)
    assert "AAA" in book.positions, "a wide bid is not a stop trigger"
    # the last trade reaches the stop: it fires, and the sale is at the bid
    m.last_trade["AAA"] = (99.30, at("10:06"))
    book.on_minute(at("10:06"), [], m)
    assert "AAA" not in book.positions
    rec = book.closed[0]
    assert rec["rule"] == "stop" and rec["trigger_source"] == "last_trade"
    assert rec["exit"] == 99.0, "the sale price is the bid"


def test_v6_moves_the_floor_then_trails_the_high_water_mark():
    log = lambda *a: None
    cfg = dict(CFG)
    cfg["books"] = {"V6a": {"stop": "pct", "target": False, "profit_floor_pct": 1.30, "giveback_pct": 40}}
    book = VirtualBook("V6a", cfg["books"]["V6a"], cfg, log)
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA")], m)
    settled(book, m=m)
    entry = book.positions["AAA"]["entry"]
    floor = round(entry * 1.013, 2)
    # past the floor: the floor is now the exit level
    m.load({}, {"AAA": (floor + 0.5, floor + 0.52, at("11:00"))})
    m.last_trade["AAA"] = (floor + 0.5, at("11:00"))
    book.on_minute(at("11:00"), [], m)
    assert "AAA" in book.positions
    # run it up so the trail sits above the floor, then give back 40% of the gain
    m.last_trade["AAA"] = (104.0, at("11:05"))
    m.load({}, {"AAA": (103.98, 104.02, at("11:05"))})
    book.on_minute(at("11:05"), [], m)
    hwm = 104.0
    trail = entry + 0.6 * (hwm - entry)
    m.last_trade["AAA"] = (round(trail + 0.05, 2), at("11:10"))
    m.load({}, {"AAA": (round(trail + 0.05, 2), round(trail + 0.07, 2), at("11:10"))})
    book.on_minute(at("11:10"), [], m)
    assert "AAA" in book.positions, "above the trail level it holds"
    m.last_trade["AAA"] = (round(trail - 0.05, 2), at("11:11"))
    m.load({}, {"AAA": (round(trail - 0.05, 2), round(trail - 0.03, 2), at("11:11"))})
    book.on_minute(at("11:11"), [], m)
    assert "AAA" not in book.positions and book.closed[0]["rule"] == "trail_giveback"


def test_a_book_liquidates_at_its_own_daily_stop_and_takes_nothing_more_that_day():
    """SPEC v06 §8: each book's own stop, 2% below its equity at the session's open, liquidated at the
    first valid bid, and no entries for the rest of the session."""
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    m = market({"AAA": (99.99, 100.0), "BBB": (99.99, 100.0)}, when="09:40")
    book.on_minute(at("09:40"), [sig("AAA", 3), sig("BBB", 2)], m)
    settled(book, m=m, when="09:41")
    assert book.day_stop_level == pytest.approx(98000.0), "2% below the book's opening equity"
    held = dict(book.positions)
    assert held, "two positions before the stop"
    # the next minute gaps down through the level: both positions are sold at the first valid bid
    m = market({"AAA": (80.0, 80.02), "BBB": (80.0, 80.02)})
    book.on_minute(at("09:41"), [sig("CCC", 9)], m)
    assert book.positions == {}, "the book liquidates at its own stop"
    assert book.halted_for_day is True
    assert book.equity < book.day_stop_level
    rules = [c["rule"] for c in book.closed]
    assert rules.count("daily_stop") == len(held), rules
    # and it takes nothing more that session, however strong the signal
    m = market({"CCC": (99.99, 100.0), "DDD": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("CCC", 9), sig("DDD", 8)], m)
    assert book.positions == {}, "a stopped book takes no entries for the rest of the day"


def test_the_daily_stop_is_per_book_and_the_others_carry_on():
    log = lambda *a: None
    books = BookSet(CFG, log)
    m = market({"AAA": (99.99, 100.0)}, when="09:40")
    books.on_minute(at("09:40"), [sig("AAA", 3)], m)
    settled(*books.books.values(), m=m, when="09:41")
    v0 = books.books["V0"]
    v3 = books.books["V3"]
    assert v0.positions and v3.positions
    # V0 is at its level and V3 is not: V0 liquidates, V3 keeps its position untouched
    v0.mark()
    v0.day_stop_level = v0.equity + 1.0
    books.on_minute(at("09:41"), [], m)
    assert v0.positions == {} and v0.halted_for_day is True
    assert v3.positions and v3.halted_for_day is False


def test_a_stop_never_fills_above_its_own_level():
    """v06 §7 fill prices: a stop is a market sell at the bid at the touch, and it can never fill
    above its level. When the print went through the level and the bid sits above it, the fill is
    min(bid, level); with no quote the mark is the level; on a gap the mark is the open, below it."""
    from monday.books import MissedBook
    mb = MissedBook(CFG, lambda *a: None)
    p = {"symbol": "AAA", "qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.30,
         "a": {"open": True, "exits": []}}
    mb._exit_a(p, 99.60, 99.30, "10:00", False)      # the trade printed through, the bid is above
    assert p["a"]["exits"][-1]["px"] == pytest.approx(99.35), "min(bid, level), never above the level"
    p2 = {"symbol": "BBB", "qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.30,
          "a": {"open": True, "exits": []}}
    mb._exit_a(p2, 99.10, 99.20, "10:01", False)     # an ordinary touch: the bid is the fill
    assert p2["a"]["exits"][-1]["px"] == pytest.approx(99.10)
    p3 = {"symbol": "CCC", "qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.30,
          "a": {"open": True, "exits": []}}
    mb._exit_a(p3, 99.35, 99.00, "10:02", False)     # no quote: the mark is the level itself
    assert p3["a"]["exits"][-1]["px"] == pytest.approx(99.35)
    p4 = {"symbol": "DDD", "qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.30,
          "a": {"open": True, "exits": []}}
    mb._exit_a(p4, 98.10, 98.00, "10:03", False)     # a gap: the open, below the level
    assert p4["a"]["exits"][-1]["px"] == pytest.approx(98.10)


def test_costs_are_charged_on_both_sides_of_every_execution():
    """v06 §6 (CL-6, CL-13): commission $0.005 a share on the entry AND the exit, plus 0.02% slippage
    on both sides' notional. One side only would halve the cost line silently."""
    from monday.books import net_of_costs
    cfg = {"commission_per_share": 0.005, "slippage_pct": 0.02}
    qty, entry, exit_px = 200, 100.0, 101.0
    net = net_of_costs(100.0, entry, [{"px": exit_px, "qty": qty}], qty, cfg)
    commission = 2.0 * qty * 0.005
    slip = 0.0002 * (entry + exit_px) * qty
    assert net == pytest.approx(100.0 - commission - slip, abs=0.01)
    one_side = 1.0 * qty * 0.005 + 0.0002 * entry * qty
    assert net < 100.0 - one_side + 0.01, "both sides are charged, not one"
