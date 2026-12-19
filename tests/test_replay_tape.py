"""The tape fetcher: qualifying minutes only, resumable, and nothing invented (SPEC §11.3)."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import synth, tape_fetcher as TF   # noqa: E402

DAY = "2025-02-02"


def _store(tmp_path, days=2, symbols=2, prior=21):
    """A store with `prior` sessions before the day under test.

    Condition 5 needs the 20 prior sessions the spec asks for, so a fixture with two days cannot
    qualify at all and would make these tests pass on an empty plan.
    """
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"))
    if days <= 2:
        names = ["2025-01-%02d" % d for d in range(1, prior + 1)] + [DAY]
    else:
        names = ["2025-02-%02d" % (d + 1) for d in range(days)]
    json.dump(names, open(os.path.join(root, "days.json"), "w"))
    for n, d in enumerate(names):
        # the prior sessions carry normal volume and the session under test carries the spike,
        # so condition 5 has something real to compare against
        spike = 2.2 if d == DAY else 1.0
        db = synth.make_day(seed=n + 1, symbols=symbols, spike=spike)
        json.dump(db, open(os.path.join(root, "bars", "%s.json" % d), "w"))
    return root, names


class FakeSource:
    """Returns quotes for every minute asked for, at the bar's own price, and can fail a window."""

    def __init__(self, store, fail=False):
        self.store = store
        self.calls = 0
        self.fail = fail

    def quotes(self, symbols, start_iso, end_iso, **_kw):
        self.calls += 1
        if self.fail:
            raise RuntimeError("429 too many requests")
        syms = [symbols] if isinstance(symbols, str) else list(symbols)
        day = start_iso[:10]
        store = json.load(open(os.path.join(self.store, "bars", "%s.json" % day)))
        out = {}
        for sym in syms:
            rows = []
            for n, b in enumerate(store[sym]):
                t = "2025-02-02T%02d:%02d:00Z" % (14 + (30 + n) // 60, (30 + n) % 60)
                if start_iso <= t.replace("Z", "") <= end_iso:
                    rows.append({"t": t, "bp": b["c"] - 0.01, "ap": b["c"] + 0.01})
            if rows:
                out[sym] = rows
        return out


def test_only_the_qualifying_minutes_are_fetched_and_written(tmp_path):
    store, days = _store(tmp_path)
    out = str(tmp_path / "out")
    src = FakeSource(store)
    r = TF.fetch_day(DAY, store, src, out, {}, log=lambda *a: None)
    assert r["minutes"] > 0 and r["quotes"] > 0
    tape = json.load(open(os.path.join(out, "tape", "%s.json" % DAY)))
    minutes = set()
    for sym, per in tape.items():
        minutes |= {int(m) for m in per}
    assert minutes, "the tape must carry the minutes that qualified"
    # every written minute is one the gate's pull plan named, and nothing else is written: the
    # fetcher decides nothing now, it fetches the list (one copy of the rules)
    from monday.replay import cli as cli_mod
    st = cli_mod.Store(store)
    plan = TF.plan_day(store, DAY, cli_mod.load_splits(st))
    for sym in tape:
        want = {int(m) for m in (plan.get(sym) or ())}
        assert want, sym
        assert {int(m) for m in tape[sym]} <= want


def test_a_failed_window_leaves_the_minutes_absent_and_invents_nothing(tmp_path):
    store, days = _store(tmp_path)
    out = str(tmp_path / "out")
    r = TF.fetch_day(DAY, store, FakeSource(store, fail=True), out, {}, log=lambda *a: None)
    assert r["quotes"] == 0
    assert not os.path.exists(os.path.join(out, "tape", "%s.json" % DAY))


def test_it_resumes_and_skips_what_is_done(tmp_path):
    store, days = _store(tmp_path)
    out = str(tmp_path / "out")
    src = FakeSource(store)
    first = TF.fetch_day(DAY, store, src, out, {}, log=lambda *a: None)
    calls_after_first = src.calls
    state = json.load(open(os.path.join(out, "tape-state.json")))
    again = TF.fetch_day(DAY, store, src, out, state, log=lambda *a: None)
    assert again["quotes"] == 0 and src.calls == calls_after_first
    assert state[DAY]["done"]


def test_the_dry_run_counts_without_writing(tmp_path):
    store, days = _store(tmp_path)
    out = str(tmp_path / "out")
    src = FakeSource(store)
    r = TF.fetch_day(DAY, store, src, out, {}, dry_run=True, log=lambda *a: None)
    assert r["minutes"] > 0 and src.calls == 0
    assert not os.path.exists(os.path.join(out, "tape"))


def test_bars_without_an_i_field_take_their_minute_from_their_timestamp(tmp_path):
    """The pull writes {o,h,l,c,v,t,n,vw} with no i. The minute is the bar's own timestamp, never its
    position: a symbol with a gap would otherwise shift every later bar (CL-5)."""
    from monday.replay import bars as BARS
    rows = [{"o": 100, "h": 101, "l": 99, "c": 100.5, "v": 1000, "n": 5, "vw": 100.2,
             "t": "2024-12-09T14:%02d:00Z" % (30 + m)} for m in (0, 3, 4)]
    out = BARS.normalise(rows, "2024-12-09")
    assert [b["i"] for b in out] == [0, 3, 4]
    assert out[0]["o"] == 100 and "i" not in rows[0]          # the caller's rows are untouched
    # a row that cannot be placed is refused rather than numbered by where it sits
    with pytest.raises(BARS.UnindexedBar):
        BARS.normalise([{"o": 100, "h": 101, "l": 99, "c": 100.5, "v": 1000}], "2024-12-09")


def test_the_prior_sessions_are_loaded_once_per_day(tmp_path, monkeypatch):
    store, days = _store(tmp_path)
    loads = []
    real = TF.bars_mod.normalise_day
    def counting(doc, day=None):
        loads.append(1)
        return real(doc, day=day)
    monkeypatch.setattr(TF.bars_mod, "normalise_day", counting)
    TF.fetch_day(DAY, store, FakeSource(store), str(tmp_path / "out"), {}, log=lambda *a: None)
    # one load for the day itself plus one per prior session, never one per symbol: the prior window
    # is 21 sessions here, so 22 loads and not 22 x symbols
    assert len(loads) <= 2 + 21 + 2, loads


def test_the_cheaper_of_the_two_plans_is_chosen_and_used(tmp_path):
    store, days = _store(tmp_path, symbols=3)
    out = str(tmp_path / "out")
    src = FakeSource(store)
    r = TF.fetch_day(DAY, store, src, out, {}, log=lambda *a: None, batch="auto")
    assert r["calls"] == r["calls_planned"]
    assert r["calls_planned"] == min(r["windows"], r["minute_buckets"])
    assert r["plan"] in ("minute", "window")
    assert r["quotes"] > 0


def test_the_dry_run_reports_both_call_counts_without_calling(tmp_path):
    store, days = _store(tmp_path, symbols=3)
    out = str(tmp_path / "out")
    src = FakeSource(store)
    r = TF.fetch_day(DAY, store, src, out, {}, dry_run=True, log=lambda *a: None)
    assert src.calls == 0
    assert r["calls_planned"] == min(r["windows"], r["minute_buckets"]) and r["calls_planned"] > 0


def test_windows_group_a_burst_into_one_call():
    assert TF._windows([10, 11, 12, 40]) == [[10, 12], [40, 40]]


# ------------------------------------------------- RFC3339 with a real offset, winter and summer
def test_the_request_bounds_carry_the_offset_that_day_actually_had():
    from datetime import datetime, timezone
    from monday.replay import tape_fetcher as TF
    winter = TF._iso("2021-12-14", 0)
    summer = TF._iso("2022-06-14", 0)
    assert winter.startswith("2021-12-14T09:30:00")
    assert summer.startswith("2022-06-14T09:30:00")
    assert winter.endswith("-05:00"), winter        # EST
    assert summer.endswith("-04:00"), summer        # EDT
    assert datetime.fromisoformat(winter).astimezone(timezone.utc).hour == 14
    assert datetime.fromisoformat(summer).astimezone(timezone.utc).hour == 13
    assert datetime.fromisoformat(winter).astimezone(timezone.utc).minute == 30


def test_the_end_of_a_minute_bound_is_a_minute_later_in_the_same_offset():
    from monday.replay import tape_fetcher as TF
    assert TF._iso("2022-06-14", 5).endswith("-04:00")
    assert TF._iso("2022-06-14", 5, end=True).startswith("2022-06-14T09:36:00")
    assert TF._iso("2022-06-14", 5, end=True).endswith("-04:00")


def test_a_utc_quote_lands_on_the_exchange_minute_in_both_seasons():
    """14:30Z in December is the 09:30 bar; 13:30Z in July is the same bar, not one five hours off."""
    from monday.replay import tape_fetcher as TF
    for day, stamp in (("2021-12-14", "2021-12-14T14:30:05.123456789Z"),
                       ("2022-06-14", "2022-06-14T13:30:05.123456789Z")):
        tape = {}
        TF._add(tape, day, "AAA", {"t": stamp, "bp": 1.0, "ap": 1.1}, set(range(0, 390)))
        assert "0" in tape["AAA"], (day, tape)
        seconds = tape["AAA"]["0"][0][0]
        assert 0 <= seconds < 60, (day, seconds)


def test_a_nanosecond_timestamp_is_parsed_not_dropped():
    """The feed stamps to the nanosecond; fromisoformat before 3.11 refuses more than six digits."""
    from monday.replay import tape_fetcher as TF
    when = TF._parse_ts("2021-12-14T14:30:05.123456789Z")
    assert when.year == 2021 and when.minute == 30 and when.tzinfo is not None
    assert TF._parse_ts("2021-12-14T14:30:05.123456Z").microsecond == 123456
    assert TF._parse_ts("2021-12-14T14:30:05Z").second == 5


def test_a_quote_with_nanosecond_precision_reaches_the_tape():
    from monday.replay import tape_fetcher as TF
    tape = {}
    TF._add(tape, "2021-12-14", "AAA",
            {"t": "2021-12-14T14:31:00.987654321Z", "bp": 1.0, "ap": 1.1}, set(range(390)))
    assert "1" in tape["AAA"]                     # 09:31 ET, the second minute of the session
