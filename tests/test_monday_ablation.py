"""Condition ablation and the time-of-day buckets: measurement only, priced by the run's own model.

GR-25: the entry rests at the §6 limit against the recorded path, the stop triggers on the bar's low,
the flatten is the session's, and the boundary is the seal's. Every test that prices a trade supplies
the tape, because without a path there is no entry.
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import ablation                                         # noqa: E402
from monday.replay import holdout as H                              # noqa: E402
from monday.replay.quote_source import RecordedPath                 # noqa: E402

DAY = "2026-12-14"
CFG = {"stop_loss_pct": 0.65, "take_profit_pct": 1.30, "start_capital": 100000.0, "position_pct": 20.0,
       "max_positions": 2, "cooldown_minutes": 30, "commission_per_share": 0.005, "slippage_pct": 0.02}


def bars_after(day, minute, close=101.0, rise=True):
    """Bars from the minute after the entry to 15:49, rising into the target or falling to the stop."""
    out = []
    hh, mm = [int(x) for x in minute.split(":")]
    price = 100.0
    while (hh, mm) < (16, 0):
        mm += 1
        if mm == 60:
            hh, mm = hh + 1, 0
        price = price * (1.003 if rise else 0.997)
        out.append(fakes.minute_bar(day, "%02d:%02d" % (hh, mm), price, price * 1.001,
                                    price * 0.999, round(price, 2), 1000))
    return out


def flat_bars(day, minute, px=100.0):
    """Bars that touch neither the stop nor the target, all day: the trade can only flatten."""
    out = []
    hh, mm = [int(x) for x in minute.split(":")]
    while (hh, mm) < (16, 0):
        mm += 1
        if mm == 60:
            hh, mm = hh + 1, 0
        out.append(fakes.minute_bar(day, "%02d:%02d" % (hh, mm), px, px + 0.02, px - 0.02, px, 1000))
    return out


def _minute(hhmm):
    """The quote minute index for a clock time: 09:30 is minute 0."""
    hh, mm = [int(x) for x in hhmm.split(":")]
    return (hh * 60 + mm) - (9 * 60 + 30)


def tape_at(day, minute, ask=100.0, spread=0.02, bids=None, sym="AAA"):
    """The recorded path for one entry: the fill minute's ask, plus a bid for any minute named.

    The fill minute's quote arrives 3 s after the decision instant, which is inside the 10 s the order
    rests. `bids` maps "HH:MM" to the bid at that minute's trigger, so an exit can be priced at a real
    quote instead of at its level.
    """
    m = _minute(minute)                       # the minute the order rests in: the decision bar + 1
    # EA-20: the first quote prints 2.2 s into the minute, after the decision (+2 s) and before the
    # order reaches the broker (+2.5 s), so it is the quote the order meets on arrival
    evs = {m: [[m * 60.0 + 2.2, ask - spread, ask, None],
               [m * 60.0 + 5.0, ask - spread, ask, None]]}
    for hhmm, bid in (bids or {}).items():
        k = _minute(hhmm)
        evs.setdefault(k, []).append([k * 60.0 + 0.2, bid, bid + spread, None])
    per = {k: RecordedPath(sorted(v, key=lambda e: e[0]), None) for k, v in evs.items()}
    return {day: {(sym, day): per}}


def tape_series(day, minute, bars, ask=100.0, spread=0.02, sym="AAA"):
    """A path for the entry minute and for every bar after it, bid one cent under the close."""
    m = _minute(minute)
    evs = {m: [[m * 60.0 + 2.2, ask - spread, ask, None]]}
    for b in bars:
        k = _minute(b["t"][11:16])
        if k <= m:
            continue
        evs.setdefault(k, []).append([k * 60.0 + 0.2, b["c"] - 0.01, b["c"] + spread, None])
    per = {k: RecordedPath(sorted(v, key=lambda e: e[0]), None) for k, v in evs.items()}
    return {day: {(sym, day): per}}


def cand(sym, minute, cond, ask=100.0, rel=1.0, day=DAY):
    return {"day": day, "symbol": sym, "minute": minute, "cond": cond, "ask": ask, "rel_strength": rel}


def all_seven(**over):
    cond = {c: True for c in ablation.CONDITIONS}
    cond.update(over)
    return cond


def test_removing_a_condition_takes_more_trades_and_the_table_says_by_how_much():
    candidates = [cand("AAA", "10:00", all_seven(c5=False), ask=100.0)]     # fails c5 only
    bars = {DAY: {"AAA": bars_after(DAY, "10:00", rise=True)}}
    doc = ablation.ablate(candidates, bars, CFG, tape_at(DAY, "10:00"))
    assert doc["full"]["trades"] == 0, "the full gate refuses it"
    drop5 = [r for r in doc["single_removals"] if r["dropped"] == ["c5"]][0]
    assert drop5["trades"] == 1 and drop5["delta_trades"] == 1
    assert drop5["net"] > 0 and drop5["win_rate"] == 100.0
    # removing a condition that was not the blocker changes nothing
    drop1 = [r for r in doc["single_removals"] if r["dropped"] == ["c1"]][0]
    assert drop1["trades"] == 0 and drop1["delta_net"] == 0
    assert len(doc["single_removals"]) == 7


def test_the_trade_is_priced_with_the_books_model_and_costs():
    candidates = [cand("AAA", "10:00", all_seven(), ask=100.0)]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00", rise=True)}}
    trades = ablation.run_variant(candidates, bars, ablation.CONDITIONS, CFG, tape_at(DAY, "10:00"))
    assert len(trades) == 1
    t = trades[0]
    assert t["entry"] == pytest.approx(100.0), "the §6 limit filled at the ask it was computed from"
    assert t["limit"] == pytest.approx(100.02)
    assert t["rule"] == "target" and t["exit"] >= 101.30, "the target is +1.30% of the price paid"
    assert t["costs"] == pytest.approx(0.005 * t["qty"] * 2 + (t["entry"] + t["exit"]) * t["qty"] * 0.0002,
                                       abs=0.01)
    assert t["net"] == pytest.approx(t["gross"] - t["costs"], abs=0.01)


def test_a_falling_name_stops_out_and_the_stop_fills_at_the_bid():
    bars = bars_after(DAY, "10:00", rise=False)
    candidates = [cand("AAA", "10:00", all_seven(), ask=100.0)]
    t = ablation.run_variant(candidates, {DAY: {"AAA": bars}},
                             ablation.CONDITIONS, CFG, tape_series(DAY, "10:00", bars))[0]
    assert t["rule"] == "stop" and t["exit"] <= 99.35 + 1e-9 and t["net"] < 0
    assert t["fill_source"] in ("bid", "open", "level"), "a stop never fills above its own level"


def test_a_bar_whose_low_reaches_the_stop_and_closes_above_it_is_still_a_stop():
    """GR-25's own test. The old model triggered on the close, so this bar stayed open."""
    # the fill minute is the one after the decision bar: 10:00, where this bar's low reaches the stop
    bars = [fakes.minute_bar(DAY, "10:00", 100.0, 100.10, 99.30, 100.05, 1000)] + flat_bars(DAY, "10:00")
    candidates = [cand("AAA", "10:00", all_seven(), ask=100.0)]
    tape = tape_at(DAY, "10:00")
    # GR-25 (§7.8): on the fill bar only a quote after the fill can be the stop's bid, so the bid
    # under the stop prints after the order filled (2.5 s into the minute), not at its start
    m = _minute("10:00")
    tape[DAY][("AAA", DAY)][m].events.append([m * 60.0 + 30.0, 99.29, 99.31, None])
    trades = ablation.run_variant(candidates, {DAY: {"AAA": bars}}, ablation.CONDITIONS, CFG, tape)
    assert len(trades) == 1
    t = trades[0]
    assert t["rule"] == "stop", "the low reached the stop; the close above it does not save the trade"
    assert t["exit"] == pytest.approx(99.29), "and it sells at the bid, never at the level that triggered it"
    assert t["at"] == "10:01" and t["ambiguous"] is True, "the exit is inside the fill minute"


def test_the_entry_rests_at_the_limit_and_a_name_that_never_comes_back_is_unfilled():
    """GR-25: buying the ask filled every candidate. The §6 limit does not."""
    candidates = [cand("AAA", "10:00", all_seven(), ask=100.0)]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00", rise=True)}}
    never = tape_at(DAY, "10:00", ask=100.50)
    trades = ablation.run_variant(candidates, bars, ablation.CONDITIONS, CFG, never)
    assert trades == [], "the ask never traded down to the limit, so there is no entry"
    assert ablation.run_variant.unfilled == 1, "and it is counted as unfilled, not as a trade"
    summary = ablation._variant(candidates, bars, ablation.CONDITIONS, CFG, never)
    assert summary["trades"] == 0 and summary["unfilled"] == 1
    filled = ablation.run_variant(candidates, bars, ablation.CONDITIONS, CFG, tape_at(DAY, "10:00"))
    assert len(filled) == 1 and ablation.run_variant.unfilled == 0


def test_the_flatten_comes_from_the_session_calendar_so_a_half_day_is_right():
    candidates = [cand("AAA", "10:00", all_seven(), ask=100.0)]
    bars = {DAY: {"AAA": flat_bars(DAY, "10:00")}}
    tape = tape_series(DAY, "10:00", bars[DAY]["AAA"])
    normal = ablation.run_variant(candidates, bars, ablation.CONDITIONS, CFG, tape)[0]
    assert normal["rule"] == "time" and normal["at"] == "15:50"
    half = ablation.run_variant(candidates, bars, ablation.CONDITIONS, CFG, tape,
                                session_ends={DAY: 209})[0]
    assert half["rule"] == "time" and half["at"] == "12:50", "13:00 close, ten minutes before it"
    assert half["at"] != normal["at"]


def test_a_config_that_asks_for_another_model_is_refused_by_name():
    candidates = [cand("AAA", "10:00", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00")}}
    tape = tape_at(DAY, "10:00")
    with pytest.raises(ablation.ModelDisagreement) as e:
        ablation.run_variant(candidates, bars, ablation.CONDITIONS, dict(CFG, stop_loss_pct=0.5), tape)
    assert "stop_loss_pct" in str(e.value)
    with pytest.raises(ablation.ModelDisagreement) as e:
        ablation.run_variant(candidates, bars, ablation.CONDITIONS, dict(CFG, flat_by="15:50"), tape)
    assert "flat_by" in str(e.value)


def dump_row(day, hhmm, sym, flags, ask=100.0, rs=1.0, score_known=7, entry_window=True):
    """One row in the replay's own encoding, exactly as the builder writes it."""
    return {"day": day, "minute": int(hhmm[:2]) * 60 + int(hhmm[3:]), "hhmm": hhmm, "symbol": sym,
            "flags": flags, "c1_bar": flags.get("c1"), "score": sum(1 for v in flags.values() if v is True),
            "score_known": score_known, "ask": ask, "bid": ask - 0.02, "rs": rs, "close": ask - 0.01,
            "vol": 2000, "base_vol": 1000, "orh": ask - 1, "vwap": ask - 0.5, "ema9": ask - 0.4,
            "entry_window": entry_window, "in_play": None}


def write_gz(path, rows):
    with gzip.open(str(path), "wt") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def write_tape(root, day, sym="AAA", minute="10:00", ask=100.0):
    """A tape directory holding one day's recorded path, in the fetcher's own encoding."""
    d = root / "tape"
    d.mkdir(parents=True, exist_ok=True)
    per = tape_at(day, minute, ask=ask, sym=sym)[day][(sym, day)]
    doc = {sym: {str(m): [list(e) for e in p.events] for m, p in per.items()}}
    (d / ("%s.json" % day)).write_text(json.dumps(doc))
    return d


def sealed_home(tmp_path, holdout_start="2025-12-12"):
    """The data root holding the seal, which is what the boundary is read from.

    GR-25 (§11.5): the one seal is at the data root, <store>/HOLDOUT-SEAL.json. The CLI tests keep the
    tape at tmp_path/tape, so the data root is tmp_path itself, and --home names the same folder.
    """
    home = tmp_path
    rules = home / "config.json"
    rules.write_text('{"frozen": "rules"}')
    H.seal(str(rules), str(home), holdout_start)
    return home


def test_the_reader_takes_the_replays_own_encoding(tmp_path):
    path = tmp_path / "candidates-2025.jsonl.gz"
    write_gz(path, [dump_row("2025-02-01", "09:31", "SYM00", all_seven(c1=False), entry_window=False),
                    dump_row("2025-02-01", "10:00", "SYM01", all_seven(), ask=50.06, rs=0.0013)])
    rows = ablation.load_candidates(str(path))
    assert len(rows) == 2
    first = rows[0]
    assert first["minute"] == "09:31" and first["day"] == "2025-02-01" and first["symbol"] == "SYM00"
    assert first["cond"]["c1"] is False and first["cond"]["c2"] is True
    assert first["entry_window"] is False
    assert rows[1]["rel_strength"] == 0.0013 and rows[1]["ask"] == 50.06


def test_a_null_flag_is_undecidable_not_a_failed_condition(tmp_path):
    """Condition 1's ask half and condition 7 need a quote: with no path they are null, not false."""
    flags = all_seven()
    flags["c7"] = None
    path = tmp_path / "candidates-2025.jsonl.gz"
    write_gz(path, [dump_row("2025-02-01", "10:00", "AAA", flags, score_known=6)])
    candidates = ablation.load_candidates(str(path))
    bars = {"2025-02-01": {"AAA": bars_after("2025-02-01", "10:00", rise=True)}}
    tape = tape_at("2025-02-01", "10:00")
    full = ablation._variant(candidates, bars, ablation.CONDITIONS, CFG, tape)
    assert full["trades"] == 0, "the full gate cannot decide c7 here, so it cannot take the trade"
    assert full["undecidable"] == 1, "and the row is counted as undecidable, not as a failure"
    without7 = ablation._variant(candidates, bars, [c for c in ablation.CONDITIONS if c != "c7"], CFG, tape)
    assert without7["trades"] == 1 and without7["undecidable"] == 0


def test_the_sealed_holdout_is_refused_not_filtered(tmp_path):
    path = tmp_path / "candidates-2025.jsonl.gz"
    write_gz(path, [dump_row("2025-02-01", "10:00", "AAA", all_seven()),
                    dump_row("2026-01-05", "10:00", "BBB", all_seven())])
    with pytest.raises(ablation.HoldoutRefused) as e:
        ablation.load_candidates(str(path), holdout_start="2025-12-15")
    assert "sealed holdout" in str(e.value)


def test_the_real_sample_dump_reads_cleanly():
    path = "/downloads/sample-candidates-2025.jsonl-fbdef831.gz"
    if not os.path.exists(path):
        pytest.skip("the sample dump is not present")
    rows = ablation.load_candidates(path)
    assert len(rows) == 6858, "the builder said 6,858 rows"
    assert all(r["cond"].keys() == set(ablation.CONDITIONS) for r in rows)
    assert all(r["score_known"] == 7 for r in rows)
    assert all(v is not None for r in rows for v in r["cond"].values())


def test_the_time_of_day_buckets_carry_trades_net_and_win_rate():
    candidates = [cand("AAA", "09:45", all_seven()), cand("BBB", "14:45", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "09:45", rise=True), "BBB": bars_after(DAY, "14:45", rise=False)}}
    tape = {DAY: {("AAA", DAY): tape_at(DAY, "09:45")[DAY][("AAA", DAY)],
                  ("BBB", DAY): tape_at(DAY, "14:45", sym="BBB")[DAY][("BBB", DAY)]}}
    rows = ablation.by_time_of_day(candidates, bars, CFG, tape)
    labels = [r["bucket"] for r in rows]
    assert labels == [b[0] for b in ablation.BUCKETS]
    first = [r for r in rows if r["bucket"] == "09:39-10:30"][0]
    last = [r for r in rows if r["bucket"] == "14:30-15:30"][0]
    assert first["trades"] == 1 and first["net"] > 0
    assert last["trades"] == 1 and last["net"] < 0


def test_the_report_is_a_table_someone_can_read_without_asking(tmp_path):
    candidates = [cand("AAA", "10:00", all_seven(c5=False))]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00", rise=True)}}
    tape = tape_at(DAY, "10:00")
    doc = ablation.ablate(candidates, bars, CFG, tape)
    doc["time_of_day"] = ablation.by_time_of_day(candidates, bars, CFG, tape)
    md = ablation.report_md(doc)
    assert "| removed | condition | trades |" in md
    assert "The sealed holdout is not read by this tool" in md
    assert "without c5" in md and "volume at least 1.5x" in md
    assert "rests at the §6 limit" in md and "unfilled" in md


def test_the_entry_window_sweep_moves_the_cutoff_and_reports_the_gradient():
    names = (("AAA", "09:45"), ("BBB", "10:15"), ("CCC", "11:45"), ("DDD", "14:45"))
    candidates = [cand(s, m, all_seven()) for s, m in names]
    bars = {DAY: {s: bars_after(DAY, m, rise=(s != "DDD")) for s, m in names}}
    tape = {DAY: {("AAA", DAY): tape_at(DAY, "09:45")[DAY][("AAA", DAY)],
                  ("BBB", DAY): tape_at(DAY, "10:15", sym="BBB")[DAY][("BBB", DAY)],
                  ("CCC", DAY): tape_at(DAY, "11:45", sym="CCC")[DAY][("CCC", DAY)],
                  ("DDD", DAY): tape_at(DAY, "14:45", sym="DDD")[DAY][("DDD", DAY)]}}
    sw = ablation.window_sweep(candidates, bars, CFG, tape)
    rows = {r["cutoff"]: r for r in sw["rows"]}
    assert list(rows) == list(ablation.CUTOFFS)
    assert rows["10:00"]["trades"] == 1                 # only the 09:45 name survives a 10:00 cutoff
    assert rows["10:30"]["trades"] == 2
    assert rows["11:30"]["trades"] == 2                 # 11:45 is after the cutoff
    assert rows["15:30"]["trades"] == 4
    assert rows["15:30"]["delta_net"] == 0, "the current cutoff is the baseline for the change"
    assert rows["10:00"]["delta_net"] < 0, "dropping the three later trades costs the winners"
    assert "smooth gradient" in sw["rationale"] and "8,000" in sw["rationale"]
    assert "no replay is re-run" in sw["assumption"]


def test_the_report_carries_the_sweep_and_its_warning(tmp_path):
    candidates = [cand("AAA", "09:45", all_seven()), cand("BBB", "14:45", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "09:45", rise=True), "BBB": bars_after(DAY, "14:45", rise=False)}}
    tape = {DAY: {("AAA", DAY): tape_at(DAY, "09:45")[DAY][("AAA", DAY)],
                  ("BBB", DAY): tape_at(DAY, "14:45", sym="BBB")[DAY][("BBB", DAY)]}}
    doc = ablation.ablate(candidates, bars, CFG, tape)
    doc["window_sweep"] = ablation.window_sweep(candidates, bars, CFG, tape)
    md = ablation.report_md(doc)
    assert "## Entry-window cutoff sweep" in md and "| 11:30 |" in md
    assert "a spike at exactly one value is noise" in md
    assert "Trades by entry time" not in md, "the buckets are off unless asked for"


# ------------------------------------------------------------------ threading the tape
def test_run_variant_carries_the_tape_and_counts_what_it_could_not_fill():
    candidates = [cand("AAA", "10:00", all_seven()), cand("BBB", "11:00", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00"), "BBB": bars_after(DAY, "11:00")}}
    tape = tape_at(DAY, "10:00")                      # AAA only: BBB has no path
    trades = ablation.run_variant(candidates, bars, ablation.CONDITIONS, CFG, tape)
    assert len(trades) == 1 and trades[0]["symbol"] == "AAA"
    assert ablation.run_variant.unfilled == 1, "BBB had no recorded path, so it never filled"


def test_variant_carries_the_tape():
    candidates = [cand("AAA", "10:00", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00")}}
    assert ablation._variant(candidates, bars, ablation.CONDITIONS, CFG, tape_at(DAY, "10:00"))["trades"] == 1
    empty = ablation._variant(candidates, bars, ablation.CONDITIONS, CFG, {})
    assert empty["trades"] == 0 and empty["unfilled"] == 1


def test_ablate_carries_the_tape():
    candidates = [cand("AAA", "10:00", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00")}}
    assert ablation.ablate(candidates, bars, CFG, tape_at(DAY, "10:00"))["full"]["trades"] == 1
    assert ablation.ablate(candidates, bars, CFG, {})["full"]["trades"] == 0


def test_window_sweep_carries_the_tape():
    candidates = [cand("AAA", "10:00", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00")}}
    sw = ablation.window_sweep(candidates, bars, CFG, tape_at(DAY, "10:00"))
    assert [r for r in sw["rows"] if r["cutoff"] == "15:30"][0]["trades"] == 1
    assert [r for r in ablation.window_sweep(candidates, bars, CFG, {})["rows"]
            if r["cutoff"] == "15:30"][0]["trades"] == 0


def test_by_time_of_day_carries_the_tape():
    candidates = [cand("AAA", "10:00", all_seven())]
    bars = {DAY: {"AAA": bars_after(DAY, "10:00")}}
    rows = ablation.by_time_of_day(candidates, bars, CFG, tape_at(DAY, "10:00"))
    assert sum(r["trades"] for r in rows) == 1
    assert sum(r["trades"] for r in ablation.by_time_of_day(candidates, bars, CFG, {})) == 0


# ------------------------------------------------------------------ the sharded dump
def shard(root, i, year="2025"):
    d = root / ("shard-%d" % i)
    d.mkdir(parents=True, exist_ok=True)
    return d


def bars_row(day, sym="AAA", px=100.0):
    return {"day": day, "symbol": sym,
            "bars": [fakes.minute_bar(day, "%02d:%02d" % (9 + (30 + m) // 60, (30 + m) % 60),
                                      px, px + 0.05, px - 0.05, px, 1000) for m in range(60)]}


def test_the_reader_globs_every_shard_directory_and_reads_both(tmp_path):
    """The dump is one directory per shard, each with per-year files. Two shards, two days: both
    must be read, from both the candidates and the bars."""
    a, b = shard(tmp_path, 0), shard(tmp_path, 1)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(b / "candidates-2025.jsonl.gz", [dump_row("2025-02-02", "10:00", "BBB", all_seven(), ask=50.0)])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_gz(b / "bars-2025.jsonl.gz", [bars_row("2025-02-02", sym="BBB", px=50.0)])

    cand_cov, bar_cov = {}, {}
    rows = ablation.load_candidates(str(tmp_path), coverage=cand_cov)
    bars = ablation.load_bars(str(tmp_path), coverage=bar_cov)
    assert {r["day"] for r in rows} == {"2025-02-01", "2025-02-02"}
    assert {r["symbol"] for r in rows} == {"AAA", "BBB"}
    assert set(bars) == {"2025-02-01", "2025-02-02"}
    assert len(cand_cov) == 2 and len(bar_cov) == 2, "one entry per shard file, both read"
    cover = ablation.check_shards(bar_cov, 2, "bars")
    assert cover["days"] == 2 and cover["asserted"] is True and cover["overlaps"] == []
    # a single shard directory on its own also reads, and is the same rows
    assert len(ablation.load_candidates(str(b))) == 1


def test_the_reader_also_takes_the_per_year_files_directly(tmp_path):
    """Passing the files rather than the root keeps working, for the sample dump and a single year."""
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    rows = ablation.load_candidates([str(a / "candidates-2025.jsonl.gz")])
    assert len(rows) == 1


def test_the_tape_is_read_from_the_directory_and_a_non_day_file_is_not_a_day(tmp_path):
    """A file in the tape directory that is not named for a day is not read as one."""
    d = write_tape(tmp_path, "2025-02-01")
    (d / "tape-state.json").write_text('{"done": []}')
    (d / "ablation.json").write_text('{"not": "a day"}')
    tape = ablation.load_tape(str(d))
    assert list(tape) == ["2025-02-01"] and ("AAA", "2025-02-01") in tape["2025-02-01"]


def test_the_tape_refuses_the_sealed_holdout_like_the_bars_do(tmp_path):
    d = write_tape(tmp_path, "2026-01-05")
    with pytest.raises(ablation.HoldoutRefused):
        ablation.load_tape(str(d), holdout_start="2025-12-12")


def test_a_missing_shard_is_refused_because_the_shards_do_not_add_up_to_the_window(tmp_path):
    """Two shards arrive, the window has three days: the run stops instead of reporting over a
    partial window."""
    a, b = shard(tmp_path, 0), shard(tmp_path, 1)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(b / "candidates-2025.jsonl.gz", [dump_row("2025-02-02", "10:00", "BBB", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_gz(b / "bars-2025.jsonl.gz", [bars_row("2025-02-02", sym="BBB")])
    bar_cov = {}
    ablation.load_bars(str(tmp_path), coverage=bar_cov)
    with pytest.raises(ablation.ShardCoverageError) as e:
        ablation.check_shards(bar_cov, 3, "bars")
    assert "development window is 3" in str(e.value)


def test_a_day_in_two_shards_is_refused_rather_than_double_counted(tmp_path):
    """Shards are supposed to cover disjoint days. Checked, not assumed."""
    a, b = shard(tmp_path, 0), shard(tmp_path, 1)
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_gz(b / "bars-2025.jsonl.gz", [bars_row("2025-02-01", sym="BBB")])
    bar_cov = {}
    ablation.load_bars(str(tmp_path), coverage=bar_cov)
    with pytest.raises(ablation.ShardCoverageError) as e:
        ablation.check_shards(bar_cov, 1, "bars")
    assert "not disjoint" in str(e.value)


# ------------------------------------------------------------------ the command line
def cli_base(tmp_path, home):
    return ["--candidates", str(tmp_path), "--bars", str(tmp_path), "--tape", str(tmp_path / "tape"),
            "--home", str(home)]


def test_the_tape_is_a_required_input_and_is_refused_by_name(tmp_path, capsys):
    a = shard(tmp_path, 0)
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    with pytest.raises(SystemExit):
        ablation.main(["--candidates", str(tmp_path), "--bars", str(tmp_path),
                       "--out", str(tmp_path / "a.json"), "--report", str(tmp_path / "a.md")])
    assert "--tape" in capsys.readouterr().err


def test_with_no_seal_the_run_is_refused_and_holdout_start_cannot_stand_in_for_it(tmp_path, capsys):
    """GR-25: the boundary is the seal's. An argument is an assertion, never a substitute."""
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_tape(tmp_path, "2025-02-01")
    bare = tmp_path / "home"
    bare.mkdir()
    out, rep = tmp_path / "a.json", tmp_path / "a.md"
    assert ablation.main(cli_base(tmp_path, bare) + ["--holdout-start", "2025-12-12",
                                                     "--out", str(out), "--report", str(rep)]) == 2
    assert "no HOLDOUT-SEAL.json" in capsys.readouterr().err
    assert not out.exists(), "nothing is written when the boundary is unknown"


def test_a_holdout_start_that_disagrees_with_the_seal_is_refused(tmp_path, capsys):
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_tape(tmp_path, "2025-02-01")
    home = sealed_home(tmp_path)
    out = tmp_path / "a.json"
    rc = ablation.main(cli_base(tmp_path, home) + ["--holdout-start", "2025-12-15",
                                                   "--out", str(out), "--report", str(tmp_path / "a.md")])
    assert rc == 2 and not out.exists()
    assert "disagrees with the seal" in capsys.readouterr().err


def test_the_cli_reads_the_shard_tree_and_refuses_without_the_window(tmp_path):
    """End to end: the two-shard dump runs with --dev-days and the report states the coverage; the
    same dump without --dev-days is refused and writes nothing."""
    a, b = shard(tmp_path, 0), shard(tmp_path, 1)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(b / "candidates-2025.jsonl.gz", [dump_row("2025-02-02", "10:00", "BBB", all_seven(), ask=50.0)])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_gz(b / "bars-2025.jsonl.gz", [bars_row("2025-02-02", sym="BBB", px=50.0)])
    write_tape(tmp_path, "2025-02-01")
    write_tape(tmp_path, "2025-02-02", sym="BBB", ask=50.0)
    home = sealed_home(tmp_path)
    out, rep = tmp_path / "out" / "ablation.json", tmp_path / "out" / "ablation.md"
    out.parent.mkdir()
    base = cli_base(tmp_path, home) + ["--out", str(out), "--report", str(rep)]

    assert ablation.main(base) == 4, "no --dev-days with a shard tree is refused"
    assert not out.exists() and not rep.exists()

    assert ablation.main(base + ["--dev-days", "2"]) == 0
    doc = json.load(open(out))
    assert doc["inputs"]["shards"]["days"] == 2 and doc["inputs"]["shards"]["files"] == 2
    assert doc["inputs"]["shards"]["asserted"] is True
    assert doc["inputs"]["days"] == 2
    assert doc["inputs"]["tape"]["days"] == 2
    assert doc["inputs"]["holdout_start"] == "2025-12-12", "the boundary is the seal's"
    assert "Dump coverage" in rep.read_text()

    assert ablation.main(base + ["--dev-days", "3"]) == 3, "a window the shards do not fill is refused"


def test_the_cli_refuses_a_candidate_day_the_tape_has_no_path_for(tmp_path, capsys):
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_tape(tmp_path, "2025-02-01")
    home = sealed_home(tmp_path)
    out = tmp_path / "a.json"
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven()),
                                              dump_row("2025-02-03", "10:00", "CCC", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01"), bars_row("2025-02-03", sym="CCC")])
    rc = ablation.main(cli_base(tmp_path, home) + ["--dev-days", "2", "--out", str(out),
                                                   "--report", str(tmp_path / "a.md")])
    assert rc == 3 and not out.exists()
    assert "no recorded path" in capsys.readouterr().err


def test_the_cli_refuses_a_shard_tree_whose_bars_hold_the_sealed_holdout(tmp_path):
    a = shard(tmp_path, 0)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01"), bars_row("2026-01-05")])
    write_tape(tmp_path, "2025-02-01")
    home = sealed_home(tmp_path)
    out = tmp_path / "ablation.json"
    rc = ablation.main(cli_base(tmp_path, home) + ["--dev-days", "1", "--out", str(out),
                                                   "--report", str(tmp_path / "a.md")])
    assert rc == 2 and not out.exists()


def test_a_candidate_day_in_two_shards_is_refused_too(tmp_path):
    """The rows would duplicate, which would double-count a trade. Bars can be disjoint while the
    candidate files overlap, so both dumps are checked."""
    a, b = shard(tmp_path, 0), shard(tmp_path, 1)
    write_gz(a / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(b / "candidates-2025.jsonl.gz", [dump_row("2025-02-01", "10:00", "AAA", all_seven())])
    write_gz(a / "bars-2025.jsonl.gz", [bars_row("2025-02-01")])
    write_gz(b / "bars-2025.jsonl.gz", [])
    write_tape(tmp_path, "2025-02-01")
    home = sealed_home(tmp_path)
    rc = ablation.main(cli_base(tmp_path, home) + ["--dev-days", "1", "--out", str(tmp_path / "a.json"),
                                                   "--report", str(tmp_path / "a.md")])
    assert rc == 3
    assert not (tmp_path / "a.json").exists()
