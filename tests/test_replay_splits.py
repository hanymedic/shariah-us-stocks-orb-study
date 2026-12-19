"""Splits: a 10:1 inside the baseline window must not make condition 5 pass (§11.1)."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import corporate as C, engine as R, signals as sig, synth   # noqa: E402


def _bars(v=1000, n=30, px=100.0):
    return [{"i": i, "o": px, "h": px * 1.001, "l": px * 0.999, "c": px, "v": v} for i in range(n)]


def test_a_ten_for_one_split_multiplies_pre_split_volumes_only():
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    assert sp.factor("AAA", "2024-06-09", "2024-06-10") == 10.0     # read on the ex-date: adjusted
    assert sp.factor("AAA", "2024-06-10", "2024-06-10") == 1.0      # the ex-date's own bars are raw
    assert sp.factor("AAA", "2024-06-09", "2024-06-09") == 1.0      # before it happened: nothing
    assert sp.factor("AAA", "2024-06-11", "2024-06-12") == 1.0


def test_adjusting_scales_volume_up_and_price_down_and_leaves_dollar_value():
    bars = C.adjust_bars(_bars(v=1000, px=100.0), 10.0)
    assert bars[0]["v"] == 10000 and bars[0]["c"] == pytest.approx(10.0)
    assert bars[0]["v"] * bars[0]["c"] == pytest.approx(1000 * 100.0)


def test_a_split_inside_the_baseline_window_does_not_make_condition_5_pass():
    """The defect: raw volume after a 10:1 split is 10x the pre-split baseline and passes with no
    signal. Adjusted, it does not."""
    day = "2024-06-12"
    today = _bars(v=10000, px=10.0)                    # post-split: 10x the shares at a tenth the price
    # 20 prior sessions, which is what condition 5 asks for before it will compare at all
    prior = [("2024-05-%02d" % d, _bars(v=1000, px=100.0)) for d in range(1, 22)]   # pre-split
    history = {"AAA": prior}
    i = 10
    raw_base = sig.volume_baseline(history, "AAA", i)
    assert today[i]["v"] >= 1.5 * raw_base             # passes on raw data: the manufactured entry
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    adj = C.adjust_history(history, sp, day)
    adj_base = sig.volume_baseline(adj, "AAA", i)
    assert today[i]["v"] < 1.5 * adj_base              # fails once the split is applied


def test_a_split_effective_tomorrow_does_not_change_todays_baseline():
    day = "2024-06-09"
    today = _bars(v=1000, px=100.0)
    prior = [("2024-06-%02d" % d, _bars(v=1000, px=100.0)) for d in range(1, 9)]
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})     # tomorrow
    adj = C.adjust_history({"AAA": prior}, sp, day)
    assert sig.volume_baseline(adj, "AAA", 10) == sig.volume_baseline({"AAA": prior}, "AAA", 10)


def test_the_gate_serves_adjusted_bars_and_nothing_else():
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    store = {("AAA", "2024-06-09"): _bars(v=1000, px=100.0),
             ("AAA", "2024-06-11"): _bars(v=10000, px=10.0)}
    feed = C.gated_feed(store, ["2024-06-09", "2024-06-11"], sp)
    ses = feed.session("2024-06-11")
    ses.advance_to(5)
    today = ses.bars("AAA")
    assert today[0]["v"] == 10000 and today[0]["c"] == 10.0            # today's bars are raw
    hist = ses.history("AAA", 5)
    assert hist[0][1][0]["v"] == 10000 and hist[0][1][0]["c"] == pytest.approx(10.0)


def test_v2_atr_is_measured_on_adjusted_prices():
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    prior = _bars(v=1000, px=100.0, n=390)
    adj = C.adjust_day_bars({"AAA": prior}, sp, "2024-06-09", "2024-06-11")
    a_raw = sig.atr14(sig.five_minute_bars(prior))
    a_adj = sig.atr14(sig.five_minute_bars(adj["AAA"]))
    assert a_raw and a_adj and a_adj == pytest.approx(a_raw / 10.0, rel=1e-6)


def test_a_day_without_splits_is_untouched():
    sp = C.Splits({})
    bars = _bars()
    assert C.adjust_bars(bars, sp.factor("AAA", "2024-06-09", "2024-06-11")) is bars


# ---------------------------------------------------------------- the refusal
def test_a_multi_year_run_without_splits_refuses_and_names_the_command(tmp_path):
    store = str(tmp_path / "store")
    os.makedirs(store)
    days = ["2021-01-04", "2025-12-31"]
    with pytest.raises(C.MissingSplits) as e:
        C.require(store, days, what="the replay")
    msg = str(e.value)
    assert "fetch_splits" in msg and "2021-01-04" in msg and "2025-12-31" in msg
    assert "condition 5" in msg


def test_a_single_year_store_may_run_without_splits(tmp_path):
    store = str(tmp_path / "store")
    os.makedirs(store)
    assert isinstance(C.require(store, ["2025-01-02", "2025-12-31"]), C.Splits)


def test_splits_present_satisfies_the_refusal(tmp_path):
    store = str(tmp_path / "store")
    os.makedirs(store)
    C.write(os.path.join(store, "splits.json"), {"AAA": [{"ex_date": "2024-06-10", "ratio": 10.0}]})
    sp = C.require(store, ["2021-01-04", "2025-12-31"])
    assert sp.factor("AAA", "2024-06-09", "2024-06-10") == 10.0


def test_the_tape_fetcher_refuses_the_same_way(tmp_path):
    from monday.replay import tape_fetcher as TF
    store = str(tmp_path / "store")
    os.makedirs(os.path.join(store, "bars"))
    json_days = ["2021-01-04", "2025-12-31"]
    import json as _j
    _j.dump(json_days, open(os.path.join(store, "days.json"), "w"))
    with pytest.raises(C.MissingSplits):
        TF.main(["--store", store, "--out", str(tmp_path / "out"), "--day", "2025-12-31"])


# ------------------------------------------------- the shapes the file can arrive in
import json   # noqa: E402
def test_a_flat_list_of_records_parses(tmp_path):
    p = tmp_path / "splits.json"
    p.write_text(json.dumps([
        {"symbol": "NVDA", "ex_date": "2024-06-10", "ratio": 10.0},
        {"symbol": "AMZN", "ex_date": "2022-06-06", "ratio": 20.0},
        {"symbol": "NOPE", "ex_date": "2022-06-06", "ratio": 1.0},          # no-op, dropped
    ]))
    sp = C.Splits.load(str(p))
    assert sp.factor("NVDA", "2024-06-09", "2024-06-10") == 10.0
    assert sp.factor("AMZN", "2022-06-03", "2022-06-06") == 20.0
    assert "NOPE" not in sp.table


def test_alpaca_action_shapes_parse(tmp_path):
    p = tmp_path / "splits.json"
    p.write_text(json.dumps({"corporate_actions": [
        {"symbol": "AVGO", "ex_date": "2024-07-15", "new_rate": 10, "old_rate": 1},
        {"symbol": "GOOGL", "effective_date": "2022-07-18", "ratio": 20.0},
    ]}))
    sp = C.Splits.load(str(p))
    assert sp.factor("AVGO", "2024-07-12", "2024-07-15") == 10.0
    assert sp.factor("GOOGL", "2022-07-15", "2022-07-18") == 20.0


def test_a_forward_dated_action_does_not_apply_before_its_date(tmp_path):
    """BKNG 25:1 on 2026-04-06 sits inside a run that ends earlier: it must never apply."""
    p = tmp_path / "splits.json"
    p.write_text(json.dumps({"splits": {
        "BKNG": [{"ex_date": "2026-04-06", "ratio": 25.0}],
        "CRWD": [{"ex_date": "2026-07-02", "ratio": 4.0}],
    }}))
    sp = C.Splits.load(str(p))
    assert sp.factor("BKNG", "2026-03-30", "2026-04-02") == 1.0     # read before the ex-date
    assert sp.factor("BKNG", "2026-03-30", "2026-04-06") == 25.0    # read on it: applies
    assert sp.factor("CRWD", "2026-06-01", "2026-06-30") == 1.0


def test_a_2024_split_never_restates_2022_bars():
    sp = C.Splits({"NVDA": [("2021-07-20", 4.0), ("2024-06-10", 10.0)]})
    # a 2022 bar read on a 2022 day is already post-2021: no split falls between it and its reader
    assert sp.factor("NVDA", "2022-03-01", "2022-03-01") == 1.0
    # the same 2022 bar read in 2025 carries the 2024 split, and only that one: the 2021 split
    # happened before the bar and is already inside its price
    assert sp.factor("NVDA", "2022-03-01", "2025-01-02") == 10.0
    # a 2024 bar read in 2024: the 2024 split has not touched its own day
    assert sp.factor("NVDA", "2024-06-09", "2024-06-10") == 10.0
    assert sp.factor("NVDA", "2024-06-10", "2024-06-10") == 1.0


# ------------------------------------------------- the engine's helpers are the ones used
def test_the_engine_helper_is_used_when_the_tree_has_it(monkeypatch):
    from monday import signals
    seen = {}

    def fake_restate(day, rows):
        seen["day"], seen["rows"] = day, rows
        return 7.0

    monkeypatch.setattr(signals, "restate_factor", fake_restate, raising=False)
    monkeypatch.setattr(signals, "apply_splits", lambda *a, **k: None, raising=False)
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    assert sp.factor("AAA", "2024-06-09", "2024-06-10") == 7.0
    assert seen["day"] == "2024-06-09"
    assert seen["rows"] == [("2024-06-10", 10.0)]     # the engine's own signature: pairs


def test_there_is_no_second_implementation_behind_the_engine_helper(monkeypatch):
    """The replay asks monday.signals and has no fallback of its own: if that breaks, so does the
    replay, loudly, rather than drifting onto a private copy of the rule."""
    from monday import signals

    def boom(*a, **k):
        raise RuntimeError("engine helper called")

    monkeypatch.setattr(signals, "restate_factor", boom)
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    with pytest.raises(RuntimeError):
        sp.factor("AAA", "2024-06-09", "2024-06-10")


def test_their_helper_and_ours_agree_when_both_exist(monkeypatch):
    """A probe: if their maths ever disagrees with the rule, the run stops instead of drifting."""
    from monday import signals
    if not (hasattr(signals, "restate_factor") and hasattr(signals, "apply_splits")):
        pytest.skip("engine helpers not in this tree yet")
    for day, asof, want in (("2024-06-09", "2024-06-10", 10.0), ("2024-06-10", "2024-06-10", 1.0)):
        sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
        assert sp.factor("AAA", day, asof) == want


def test_the_diagnostic_run_is_stamped_and_says_it_is_not_a_result():
    from monday.replay import report as RPT
    meta = {"data_source": "sip", "splits": "none", "first_day": "2021-01-04",
            "last_day": "2025-12-31", "rules_sha": "-"}
    md = RPT.render(RPT.build([], [], meta=meta))
    assert "SPLITS NOT APPLIED" in md.split("\n")[0]
    assert "not a result" in md
    # and the same build with splits applied carries no such stamp
    md2 = RPT.render(RPT.build([], [], meta=dict(meta, splits="applied")))
    assert "SPLITS NOT APPLIED" not in md2


# ------------------------------------------------- the ATR calibration is the engine's, per v04 §8
def test_the_atr_window_is_the_last_fourteen_completed_bars_not_the_opening_range():
    """The regression that produced stops roughly twenty times too wide: reading the opening range."""
    from monday import signals as engine_sig
    from monday.replay import cli, synth
    store = cli._SyntheticStore(["2025-02-%02d" % (d + 1) for d in range(1, 6)])
    day = store.days[4]
    atr, cal = cli.atr_inputs(store, day, None)
    assert cal["k"] and cal["median_atr_pct"]
    assert 0 < cal["median_stop_width_pct"] < 20          # a stop width in percent, not 20x
    assert abs(cal["median_stop_width_pct"] - 0.65) < 0.35  # centred on the approved stop by design
    # every name's ATR comes from atr_window, so it is measured at the prior close
    for sym, a in list(atr.items())[:3]:
        rows = []
        for d in store.days[:4]:
            for b in cli._stamp(store.hist(d)[sym], d):
                rows.append(b)
        fives = engine_sig.atr_window(rows)
        assert a == engine_sig.atr(fives, 14)


def test_the_calibration_k_is_the_stop_over_the_median_atr_not_a_median_of_ratios():
    from monday import signals as engine_sig
    rows = {}
    for n, atr_pct in enumerate((0.10, 0.20, 0.90)):
        sym = "S%d" % n
        bars = []
        px = 100.0
        for i in range(14 * 3):
            # a five-minute bar whose true range is atr_pct% of price, repeated
            rng = px * atr_pct / 100.0
            # A2B-26: the timestamp carries its offset. Naive times were read as UTC, which put every
            # bar of this fixture at 04:xx-07:xx ET - outside the regular session the calibration
            # measures, so the fixture was describing a session that never existed.
            bars.append({"t": "2025-02-0%dT%02d:%02d:00-05:00" % (1 + i // 78, 9 + (i % 78) // 12,
                                                                  (i % 12) * 5),
                         "o": px, "h": px + rng, "l": px, "c": px, "v": 1000})
        rows[sym] = bars
    cal = engine_sig.calibrate_atr(rows)
    med = cal["median_atr_pct"]
    assert abs(cal["k"] - 0.65 / med) < 1e-6


# ------------------------------------------------- the store may arrive as a path or as an object
def test_require_accepts_a_store_object_with_a_root(tmp_path):
    store = str(tmp_path / "store")
    os.makedirs(store)
    C.write(os.path.join(store, "splits.json"), {"AAA": [{"ex_date": "2024-06-10", "ratio": 10.0}]})

    class Store:
        root = store

    sp = C.require(Store(), ["2021-01-04", "2025-12-31"], what="the replay")
    assert sp.factor("AAA", "2024-06-09", "2024-06-10") == 10.0


def test_require_refuses_a_store_object_whose_root_has_no_file(tmp_path):
    store = str(tmp_path / "store")
    os.makedirs(store)

    class Store:
        root = store

    with pytest.raises(C.MissingSplits) as e:
        C.require(Store(), ["2021-01-04", "2025-12-31"], what="the replay")
    msg = str(e.value)
    assert os.path.join(store, "splits.json") in msg
    assert "None" not in msg


def test_a_store_with_no_directory_at_all_says_so_and_never_prints_none_as_a_path():
    class Bare:
        pass

    with pytest.raises(C.MissingSplits) as e:
        C.require(Bare(), ["2021-01-04", "2025-12-31"], what="the replay")
    msg = str(e.value)
    assert "None" not in msg
    assert "no root directory" in msg


# ---------------------------------------------------------------- the applied-splits log (§2, §13.8)
def test_every_applied_split_is_logged_with_its_name_ratio_and_effective_date():
    """§2: "every split applied is logged with the name, the ratio and the effective date"."""
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    C.adjust_history({"AAA": [("2024-06-09", _bars())]}, sp, "2024-06-10")
    rows = sp.applied_rows()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "AAA"
    assert rows[0]["ratio"] == 10.0
    assert rows[0]["ex_date"] == "2024-06-10"
    assert rows[0]["first_day"] == "2024-06-10" and rows[0]["last_day"] == "2024-06-10"
    assert rows[0]["sessions"] == 1 and rows[0]["bar_days"] == 1


def test_a_split_that_restates_no_bar_is_not_logged_as_applied():
    """Known is not applied: a bar read on its own day is raw, so nothing was restated."""
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    C.adjust_day_bars({"AAA": _bars()}, sp, "2024-06-10", "2024-06-10")
    C.adjust_day_bars({"AAA": _bars()}, sp, "2024-06-09", "2024-06-09")
    assert sp.applied_rows() == []
    assert sp.applied_count() == 0


def test_a_split_effective_after_the_run_is_never_logged():
    """A forward-dated split is in the file and in no adjustment, so it is in no log."""
    sp = C.Splits({"BKNG": [("2026-04-06", 25.0)]})
    for d in ("2026-03-02", "2026-03-03", "2026-03-04"):
        C.adjust_day_bars({"BKNG": _bars()}, sp, "2026-03-02", d)
    assert sp.applied_rows() == []


def test_the_log_counts_each_split_once_and_sums_its_sessions():
    sp = C.Splits({"AAA": [("2024-06-10", 10.0)]})
    for d in ("2024-06-10", "2024-06-11", "2024-06-12"):
        C.adjust_history({"AAA": [("2024-06-09", _bars())]}, sp, d)
    rows = sp.applied_rows()
    assert len(rows) == 1
    assert rows[0]["sessions"] == 3
    assert rows[0]["first_day"] == "2024-06-10" and rows[0]["last_day"] == "2024-06-12"


def test_the_merged_log_is_one_row_per_split_with_the_sessions_summed():
    a = [{"symbol": "AAA", "ratio": 10.0, "ex_date": "2024-06-10", "first_day": "2024-06-10",
          "last_day": "2024-06-12", "sessions": 3, "bar_days": 3}]
    b = [{"symbol": "AAA", "ratio": 10.0, "ex_date": "2024-06-10", "first_day": "2024-06-13",
          "last_day": "2024-06-14", "sessions": 2, "bar_days": 3}]
    rows = C.merge_applied(a, b)
    assert len(rows) == 1
    assert rows[0]["sessions"] == 5
    assert rows[0]["first_day"] == "2024-06-10" and rows[0]["last_day"] == "2024-06-14"


def test_the_report_prints_every_applied_split_with_name_ratio_and_date():
    from monday.replay import report as RPT
    doc = RPT.build([], meta={"data_source": "sip", "splits": "applied",
                              "splits_applied": [
                                  {"symbol": "NVDA", "ratio": 10.0, "ex_date": "2024-06-10",
                                   "first_day": "2024-06-10", "last_day": "2024-07-05",
                                   "sessions": 18, "bar_days": 19}]})
    md = RPT.render(doc)
    assert "## Splits applied (§2, §13.8)" in md
    assert "| NVDA | 10.0000 | 2024-06-10 |" in md
    assert "1 split(s) were applied" in md
    assert "Splits applied: 1" in md


def test_the_report_says_plainly_when_no_split_was_applied():
    from monday.replay import report as RPT
    doc = RPT.build([], meta={"data_source": "sip", "splits": "applied", "splits_applied": []})
    md = RPT.render(doc)
    assert "No split was applied in this run" in md
    assert "Splits applied: 0" in md
    doc = RPT.build([], meta={"data_source": "sip", "splits": "none", "splits_applied": []})
    assert "unadjusted diagnostic" in RPT.render(doc)


def test_a_run_writes_the_applied_splits_log_and_the_report_line(tmp_path):
    """End to end through the CLI's own run(): the log is what the run did, not a recount."""
    import json as _j
    from monday.replay import cli
    root = tmp_path / "store"
    (root / "bars").mkdir(parents=True)
    days = ["2025-02-03", "2025-02-04", "2025-02-05"]
    for n, d in enumerate(days):
        _j.dump(synth.make_day(seed=n + 1, symbols=3), open(root / "bars" / ("%s.json" % d), "w"))
    _j.dump(days, open(root / "days.json", "w"))
    _j.dump({"splits": {"SYM00": [{"ex_date": "2025-02-04", "ratio": 4.0}]}},
            open(root / "splits.json", "w"))
    out = str(tmp_path / "out")
    doc, md = cli.run(days, cli.Store(str(root)), out,
                      {"data_source": "sip", "synthetic": False}, quiet=True)
    rows = doc["meta"]["splits_applied"]
    assert [r["symbol"] for r in rows] == ["SYM00"], rows
    assert rows[0]["ratio"] == 4.0 and rows[0]["ex_date"] == "2025-02-04"
    assert rows[0]["first_day"] == "2025-02-04"
    on_disk = [_j.loads(x) for x in open(os.path.join(out, "splits_applied.jsonl"))]
    assert on_disk == rows
    assert "| SYM00 | 4.0000 | 2025-02-04 |" in md


def test_the_cli_passes_the_root_not_the_object(tmp_path):
    """The defect the box hit: require() got a Store, found no path, and refused with "there is no None"."""
    import json as _j
    from monday.replay import cli
    root = tmp_path / "store"
    (root / "bars").mkdir(parents=True)
    _j.dump(["2025-02-03"], open(root / "days.json", "w"))
    _j.dump(synth.make_day(seed=1, symbols=3), open(root / "bars" / "2025-02-03.json", "w"))
    store = cli.Store(str(root))                   # a real Store: it carries .root
    seen = {}
    real = C.require

    def spy(store_arg, days, what="replay", allow_missing=False):
        seen["store"] = store_arg
        return real(store_arg, days, what=what, allow_missing=True)

    C.require = spy
    try:
        cli.run([], store, str(tmp_path / "out"),
                {"data_source": "synthetic", "synthetic": True}, quiet=True, unadjusted=True)
    finally:
        C.require = real
    assert isinstance(seen["store"], str), "require must receive a path, not the Store object"
    assert seen["store"] == str(root)
