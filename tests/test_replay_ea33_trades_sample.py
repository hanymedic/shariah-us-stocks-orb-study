"""EA-33: the quotes-only decision is measured on a 20-day development sample of trade prints.

On main there is no way to fetch a trade print or to measure what the quotes-only tape costs, and
the report does not say the tape is quotes only.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import trades_sample as S       # noqa: E402
from monday.replay import tape_fetcher as F        # noqa: E402

DAY = "2023-03-01"


def _t(book, kind, stop, target, entry, exit_px, minute, ambiguous=False, shares=10.0):
    return {"book": book, "symbol": "AAA", "kind": kind, "stop": stop, "target": target,
            "entry": entry, "exit": exit_px, "exit_bar": minute, "ambiguous": ambiguous,
            "shares": shares}


def test_the_sample_is_twenty_development_days_and_refuses_the_holdout():
    days = ["2022-%02d-%02d" % (m, d) for m in range(1, 13) for d in (3, 10, 17, 24)]
    days += ["2025-12-12", "2025-12-15"]
    got = S.pick_days(days, "2025-12-12")
    assert len(got) == 20 and got[0] == "2022-01-03" and got[-1] == "2022-12-24"
    assert all(d < "2025-12-12" for d in got)
    with pytest.raises(S.HoldoutDay):
        S.refuse_holdout(["2022-01-03", "2025-12-15"], "2025-12-12")
    with pytest.raises(S.HoldoutDay):
        S.pick_days(days, None)


def test_the_three_cases_are_counted_apart_with_the_dollar_difference():
    trades = [
        (DAY, _t("V0", "stop", 49.5, 51.0, 50.0, 49.5, 10)),              # stop, a print at it
        (DAY, _t("V0", "stop", 49.5, 51.0, 50.0, 49.5, 11)),              # stop, no print at it
        (DAY, _t("V0", "target", 49.5, 51.0, 50.0, 51.0, 12)),            # target, printed through
        (DAY, _t("V0", "target", 49.5, 51.0, 50.0, 51.0, 13)),            # target, never through
        (DAY, _t("V0", "stop", 49.5, 51.0, 50.0, 49.5, 14, True)),        # one bar: target first
        (DAY, _t("V0", "stop", 49.5, 51.0, 50.0, 49.5, 15, True)),        # one bar: stop first
        (DAY, _t("B", "stop", 49.5, 51.0, 50.0, 49.5, 16, True)),         # B, only the target printed
        ("2023-03-02", _t("V0", "stop", 49.5, 51.0, 50.0, 49.5, 10)),     # not a sample day
    ]
    prints = {DAY: {"AAA": {
        "10": [[600.1, 49.6, 100], [600.5, 49.5, 100]],
        "11": [[660.1, 49.6, 100]],
        "12": [[720.2, 51.01, 100]],
        "13": [[780.2, 51.0, 100]],
        "14": [[840.1, 51.02, 100], [840.9, 49.4, 100]],
        "15": [[900.1, 49.5, 100], [900.9, 51.05, 100]],
        "16": [[960.3, 51.01, 100]],
    }}}
    doc = S.measure(trades, prints, [DAY])
    assert doc["stop_only"] == {"n": 2, "no_print_at_level": 1}
    assert doc["target_only"] == {"n": 2, "no_print_through_target": 1}
    b = doc["both_in_one_bar"]
    assert (b["n"], b["stop_first"], b["target_first"], b["only_target_printed"]) == (3, 1, 1, 1)
    # V0: 10 shares from 49.5 to 51.0 = 15; B: 5 at 51.0 and 5 at the entry 50.0 = 7.5 + 2.5
    assert doc["pnl_difference"] == pytest.approx(25.0)
    md = S.render(doc)
    assert "Stop and target in one bar | 3" in md and "$25.00" in md


def test_the_pull_list_names_only_the_sample_days_trigger_minutes():
    trades = [(DAY, _t("V0", "stop", 49.5, 51.0, 50.0, 49.5, 10)),
              (DAY, _t("V0", "b_runner_ema9", 49.5, 51.0, 50.0, 50.5, 20)),
              ("2023-03-02", _t("V0", "target", 49.5, 51.0, 50.0, 51.0, 12))]
    rows = S.pull_rows(trades, [DAY])
    assert rows == [{"day": DAY, "symbol": "AAA", "minute": 10, "what": "trades-sample"}]


def test_fetch_reads_the_trades_endpoint_and_merges_into_the_day_file(tmp_path):
    calls = []

    class Src:
        def trades(self, symbols, start_iso, end_iso):
            calls.append((tuple(symbols), start_iso))
            return {"AAA": [{"t": start_iso, "p": 49.5, "s": 100}]}

    out = str(tmp_path)
    os.makedirs(os.path.join(out, "trades-sample"))
    path = os.path.join(out, "trades-sample", "%s.json" % DAY)
    json.dump({"AAA": {"9": [[540.0, 50.0, 1]]}}, open(path, "w"))
    S.fetch([{"day": DAY, "symbol": "AAA", "minute": 10}], Src(), out, log=lambda *_: None)
    doc = json.load(open(path))
    assert doc["AAA"]["9"] == [[540.0, 50.0, 1]] and doc["AAA"]["10"][0][1] == 49.5
    assert calls and calls[0][0] == ("AAA",)


def test_the_fetcher_has_a_trades_endpoint():
    assert F.TRADES == "/v2/stocks/trades"
    assert callable(getattr(F.AlpacaQuotes, "trades", None))
