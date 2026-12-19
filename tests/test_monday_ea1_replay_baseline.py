"""EA-1 on the replay side: a short look-back was used and never reported.

`session_runner` built the baseline with `signals.build_vol_baseline(hist_rows, lookback)` and ran the
day with whatever came back - empty or partial. Condition 5 then cannot hold for the names the window
is missing, so the day trades less than the rules say and the result carries no record of it. This is
the failure fce829e closed on the live path; the replay never reaches that code, because it passes its
baseline in as `provided`.

The replay LABELS rather than refuses: refusing would remove sessions from a five-year run, and a run
whose length depends on how much history the store happened to hold is a different experiment.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import signals                                       # noqa: E402


def _rows(days, per_day=3):
    out = []
    for d in range(days):
        for m in range(per_day):
            out.append({"t": "2026-11-%02dT09:%02d:00-05:00" % (d + 1, 30 + m),
                        "o": 100.0, "h": 100.1, "l": 99.9, "c": 100.0, "v": 1000, "vw": 100.0})
    return out


def test_a_short_window_yields_no_baseline_for_the_lookback():
    """The fact the label exists for: 19 sessions against a 20-session lookback is nothing at all."""
    assert signals.build_vol_baseline({"AAA": _rows(19)}, 20) == {"AAA": {}}
    assert signals.build_vol_baseline({"AAA": _rows(20)}, 20)["AAA"], "20 sessions must produce a baseline"


def test_the_replay_never_reaches_the_live_builder():
    """fce829e is live-only: `history.session_runner` passes `vol_base` in as `provided`."""
    import inspect
    from monday import history as history_mod
    src = inspect.getsource(history_mod.session_runner)
    assert '"vol_base": vol_base' in src, "the replay stopped passing its baseline in as provided"
    # and the live builder returns early on a provided baseline, so its refusal cannot fire here
    from monday import engine as engine_mod
    esrc = inspect.getsource(engine_mod.MondayEngine._build_vol_baseline)
    assert 'spec.get("provided")' in esrc


def test_the_day_records_whether_its_baseline_was_short():
    import inspect
    from monday import history as history_mod
    src = inspect.getsource(history_mod.session_runner)
    assert '"baseline_short"' in src and "vol_baseline_short" in src
    years = inspect.getsource(history_mod.run_years)
    assert "baseline_short" in years and "Baseline coverage" in years, \
        "run_years does not count the short days into the report"
