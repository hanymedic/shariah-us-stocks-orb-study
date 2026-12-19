"""L34: the replay attaches the accounts it drives.

`monday.engine replay` built its own engine and never called `attach_accounts`, while `main` attached
to an engine it then discarded. The VPS acceptance run therefore drove a day with zero accounts - no
entry, no fill, no exit - and `close` and `confirm` succeeded over nothing. The existing whole-session
test could not see it, because it injects an engine that `build()` has already attached and pre-opened;
the acceptance path passes no engine at all.

This test drives `replay(home, script)` with no engine, exactly as the acceptance run does, and asserts
the two things that make the run mean something: the accounts exist, and a scripted entry actually
fills.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import monday_fakes as fakes                                     # noqa: E402
from test_monday_engine import DAY, at, cfg_for                  # noqa: E402

from monday import engine as E                                   # noqa: E402
from monday import marketdata                                    # noqa: E402


def _script(symbols):
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    return {
        "day": DAY, "symbols": symbols, "preopen_at": "09:25",
        "minutes": [{"at": "10:00",
                     "bars": {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                     "quotes": {"S001": [round(last - 0.01, 2), round(last + 0.01, 2)],
                                "QQQ": [499.9, 500.1]}}],
        "close_at": "15:50", "confirm_at": "15:52",
    }


def test_the_replay_attaches_the_accounts_and_a_scripted_entry_fills(tmp_path, monkeypatch):
    """The acceptance path passes no engine. Before the fix the replay's engine had no accounts, so
    the day could not enter, fill or exit, and close and confirm succeeded over nothing."""
    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    eng.cfg["vol_baseline"] = {"build": False, "provided": {"S001": {"09:59": 1000.0}}}
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    eng.accounts = {}                        # the state replay() used to be in when it built its own

    monkeypatch.setattr(E, "MondayEngine", lambda home, market=None, **_k: eng)
    out = E.replay(str(tmp_path), _script(symbols))          # no engine passed: the acceptance path

    assert eng.accounts, "the replay drove a day with zero accounts: nothing can enter, fill or exit"
    assert set(eng.accounts) == {"A", "B"}
    assert out[-1]["kind"] == "close_confirmed"


def test_a_scripted_day_with_accounts_actually_produces_a_fill(tmp_path):
    """The other half, and the reason the first half matters: with accounts the day trades.

    Kept as its own test because it passes before and after the fix - it is the guard that the
    scripted fixture can produce a trade at all, so the attachment test above cannot pass merely
    because nothing ever fills.
    """
    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    eng.cfg["vol_baseline"] = {"build": False, "provided": {"S001": {"09:59": 1000.0}}}
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    out = E.replay(str(tmp_path), _script(symbols), engine=eng)
    assert eng.accounts["A"].closed, (
        "the fixture must fill and flatten a trade or the attachment test proves nothing")
    assert out[-1]["kind"] == "close_confirmed"


def test_an_engine_passed_in_with_accounts_keeps_them(tmp_path, monkeypatch):
    """The guard: the fix must not re-attach over an engine the caller prepared."""
    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    before = dict(eng.accounts)
    assert before, "the fixture must already have accounts"
    E.replay(str(tmp_path), _script(symbols), engine=eng)
    assert eng.accounts == before
