"""The candidate dump: rows, flags, nulls, files, and that it changes nothing about the replay."""
import gzip
import json
import os

import pytest

from monday.replay import candidates as C
from monday.replay import engine as E
from monday.replay import signals as sig
from monday.replay import synth


def _day(symbols=("AAA", "BBB"), minutes=40, drift=0.0005):
    """A small day of bars: prices drifting up so conditions 2, 3 and 4 are often true."""
    day = {}
    for k, sym in enumerate(symbols):
        bars, px = [], 50.0 + k
        for i in range(minutes):
            o = px
            px = px * (1 + drift)
            bars.append({"t": "09:%02d" % i, "o": o, "h": max(o, px), "l": min(o, px),
                         "c": px, "v": 1000 + 10 * i})
        day[sym] = bars
    return day


def _series(day):
    return {s: sig.Series(b) for s, b in day.items()}


def _baseline(day, minutes):
    return {s: [1000.0] * minutes for s in day}


class _NoSource:
    def path(self, symbol, minute):
        return None


def test_a_name_minute_with_no_condition_true_writes_no_row():
    day = _day(drift=-0.002)                      # falling: c4 false, price under vwap/ema9
    day["AAA"][0]["v"] = 1
    rows = C.minute_rows("2025-01-02", 10, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource())
    assert all(r["score"] >= 1 for r in rows)
    # the falling names cannot be above their own vwap and ema9 at every minute
    assert len(rows) < 2 * 1


def test_a_flag_without_a_quote_is_null_and_the_bar_half_is_kept():
    day = _day()
    rows = C.minute_rows("2025-01-02", 10, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource())
    assert rows
    for r in rows:
        assert r["flags"]["c1"] is None          # needs the ask
        assert r["flags"]["c7"] is None          # needs the spread
        assert isinstance(r["c1_bar"], bool)
        assert r["score_known"] == 5             # c2..c6 are decidable on bars alone
        assert r["ask"] is None and r["bid"] is None


def test_the_row_carries_the_values_the_flags_were_computed_from():
    day = _day()
    rows = C.minute_rows("2025-01-02", 10, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource())
    r = rows[0]
    for key in ("close", "vol", "base_vol", "orh", "vwap", "ema9", "rs", "hhmm"):
        assert key in r
    assert r["close"] == day[r["symbol"]][10]["c"]
    assert r["hhmm"] == "09:41"                  # bar 10 closes at 09:41


def test_a_minute_outside_the_entry_window_is_still_dumped_and_flagged():
    day = _day()
    # A2B-51: the row needs a decidable EMA9, and the replay now waits for nine present closes, so the
    # fixture's minute is inside that warm-up no longer - it is 10 (eleven closes) and the window opens
    # after it. The property is unchanged: an outside-window minute is dumped and flagged false.
    rows = C.minute_rows("2025-01-02", 10, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource(), entry_window=(20, 359))
    assert rows and all(r["entry_window"] is False for r in rows)


def test_a_minute_inside_the_window_is_flagged_true():
    day = _day()
    rows = C.minute_rows("2025-01-02", 20, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource(), entry_window=(8, 359))
    assert rows and all(r["entry_window"] is True for r in rows)


def test_a_row_cannot_see_a_later_bar():
    day = _day()
    short = {s: bars[:25] for s, bars in day.items()}
    a = C.minute_rows("2025-01-02", 20, list(day), day, _series(day),
                      _baseline(day, 40), None, _NoSource())
    b = C.minute_rows("2025-01-02", 20, list(short), short, _series(short),
                      _baseline(short, 25), None, _NoSource())
    strip = lambda rs: [{k: v for k, v in r.items()} for r in rs]  # noqa: E731
    assert strip(a) == strip(b)


def test_the_dumper_writes_one_file_per_year_and_the_bars_once_a_day(tmp_path):
    d = C.Dumper(str(tmp_path))
    day = _day()
    for dayname in ("2024-12-31", "2025-01-02", "2025-01-03"):
        d.start_day(dayname, day, source_kind="sip")
        d.row({"day": dayname, "minute": 1, "symbol": "AAA", "score": 3})
    out = d.close()
    assert set(out["by_year"]) == {"2024", "2025"}
    files = sorted(os.listdir(str(tmp_path)))
    assert files == ["bars-2024.jsonl.gz", "bars-2025.jsonl.gz",
                     "candidates-2024.jsonl.gz", "candidates-2025.jsonl.gz"]
    bars = [json.loads(l) for l in gzip.open(str(tmp_path / "bars-2025.jsonl.gz"), "rt")]
    assert [b["day"] for b in bars] == ["2025-01-02", "2025-01-03"]   # once per day, not per minute
    assert bars[0]["source"] == "sip"
    cands = [json.loads(l) for l in gzip.open(str(tmp_path / "candidates-2025.jsonl.gz"), "rt")]
    assert len(cands) == 2
    assert out["rows"] == 3 and out["days"] == 3


def test_the_dump_does_not_change_the_replay(tmp_path):
    """The dump is an observer: the same day must produce byte-identical decisions with and without."""
    from monday.replay import cli
    store = cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03"])
    day = store.days[1]
    day_bars, history, rank, atr, k = _inputs(store, day)
    base = dict(tape=store.tape(day), qqq=day_bars.get("QQQ"), tradable=rank["tradable"],
                relvol_base=rank["relvol_baseline"], atr=atr, k=k)
    plain = E.simulate_day(day, day_bars, history, **base)
    d = C.Dumper(str(tmp_path))
    dumped = E.simulate_day(day, day_bars, history, dump=d, dump_label="synthetic", **base)
    assert json.dumps(plain.decisions, sort_keys=True, default=str) == \
        json.dumps(dumped.decisions, sort_keys=True, default=str)
    assert len(plain.trades) == len(dumped.trades)
    assert d.close()["rows"] > 0


def _inputs(store, day):
    from monday.replay import cli
    return cli.per_day_inputs(store, day, None)[:5]


def test_in_play_is_false_for_a_name_outside_the_set_never_missing():
    day = _day(symbols=("AAA", "BBB", "CCC"))
    rows = C.minute_rows("2025-01-02", 20, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource(), in_play={"AAA"})
    by = {r["symbol"]: r["in_play"] for r in rows}
    assert by.get("AAA") is True
    assert by.get("BBB") is False and by.get("CCC") is False   # false, not null, once the set is known


def test_before_the_in_play_set_is_known_in_play_is_null():
    day = _day()
    # A2B-51: minute 10, not 2 - a row is only emitted once EMA9 is decidable, and that now takes nine
    # present closes. The property is unchanged: with no in-play set known, the field is null.
    rows = C.minute_rows("2025-01-02", 10, list(day), day, _series(day),
                         _baseline(day, 40), None, _NoSource(), in_play=None)
    assert rows and all(r["in_play"] is None for r in rows)


def test_base_vol_is_null_only_before_there_is_history():
    day = _day()
    rows = C.minute_rows("2025-01-02", 10, list(day), day, _series(day),
                         {s: [None] * 40 for s in day}, None, _NoSource())
    assert rows and all(r["base_vol"] is None and r["flags"]["c5"] is False for r in rows)
