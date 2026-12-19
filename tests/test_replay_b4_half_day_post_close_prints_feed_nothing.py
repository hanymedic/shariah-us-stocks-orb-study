"""B4: a half day's post-close prints feed nothing the next day reads (SPEC §2.7, §3.1, §8.3, §8.4).

On eight of the ten half days the bars run on to index 379 on prints after the 13:00 close. Those
are not session minutes (§2.7), yet the prior sessions behind the next day's ATR(14), its k and the
20-session volume baseline were read whole, so 170 minutes of post-close prints became the last
fourteen five-minute bars of the ATR and a third of the half day's volume. Only minutes inside a
session's own calendar hours may feed them.
"""
import json
import os

from monday.replay import cli, corporate, synth

HALF = 20                       # the half day is the last prior session, so the ATR window ends on it


def _days(n=22):
    return ["2025-11-%02d" % (d + 1) for d in range(n)]


def _write(root, days, post_close):
    os.makedirs(os.path.join(root, "bars"), exist_ok=True)
    for n, day in enumerate(days):
        if n == HALF:
            row = synth.make_day(seed=n + 1, symbols=4, minutes=380)
            for bars in row.values():
                if not post_close:
                    del bars[210:]
                    continue
                for b in bars[210:]:
                    # after the 13:00 close: wide ranges and heavy prints, none of them a session minute
                    b["h"] = round(b["c"] * 1.05, 4)
                    b["l"] = round(b["c"] * 0.95, 4)
                    b["v"] = b["v"] * 50
        else:
            row = synth.make_day(seed=n + 1, symbols=4)
        json.dump(row, open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(list(days), open(os.path.join(root, "days.json"), "w"))
    json.dump({days[HALF]: 209}, open(os.path.join(root, "session-overrides.json"), "w"))
    return cli.Store(root)


def _inputs(tmp_path, post_close):
    days = _days()
    store = _write(str(tmp_path / ("dirty" if post_close else "clean")), days, post_close)
    return store, cli.per_day_inputs(store, days[-1], corporate.Splits({}))


def test_the_atr_and_k_ignore_the_prints_after_a_half_days_close(tmp_path):
    _, (_b, _h, _r, atr_clean, k_clean, _c) = _inputs(tmp_path, post_close=False)
    _, (_b, _h, _r, atr_dirty, k_dirty, _c) = _inputs(tmp_path, post_close=True)
    assert atr_dirty == atr_clean, "post-close prints changed the ATR(14) the next day's stops use"
    assert k_dirty == k_clean


def test_the_volume_baseline_and_the_ranking_ignore_them_too(tmp_path):
    _, (_b, hist_clean, rank_clean, _a, _k, _c) = _inputs(tmp_path, post_close=False)
    _, (_b, hist_dirty, rank_dirty, _a, _k, _c) = _inputs(tmp_path, post_close=True)
    half = _days()[HALF]
    for sym, rows in hist_dirty.items():
        bars = dict(rows)[half]
        late = [i for i, b in enumerate(bars) if b is not None and i > 209]
        assert not late, "%s keeps %d minutes after the 13:00 close in its history" % (sym, len(late))
    assert rank_dirty["tradable"] == rank_clean["tradable"]


def test_history_for_cuts_the_half_day_at_its_close(tmp_path):
    store = _write(str(tmp_path / "h"), _days(), post_close=True)
    hist = cli.history_for(store, _days()[-1])
    half = _days()[HALF]
    for sym, rows in hist.items():
        bars = dict(rows)[half]
        assert all(b is None or int(b.get("i", n)) <= 209 for n, b in enumerate(bars))
        assert len([b for b in bars if b is not None]) == 210


def test_a_normal_session_keeps_every_minute(tmp_path):
    store = _write(str(tmp_path / "n"), _days(), post_close=True)
    hist = cli.history_for(store, _days()[-1])
    normal = _days()[HALF - 1]
    assert all(len(dict(rows)[normal]) == 390 for rows in hist.values())
