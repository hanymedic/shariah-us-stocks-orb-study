#!/usr/bin/env python3
"""Every positional access to a bar list in both trees, with a reason for each (gate 12).

A bar list here is MINUTE-indexed and a minute a name did not trade in is None, so any place that
treats a position as a minute, a count of bars as a count of minutes, or an index as "the first or
last bar" is a defect waiting for the first gappy day. This finds every such place mechanically and
refuses to call one safe without a written reason.

    python3 tools/positional_sweep.py            # print the table
    python3 tools/positional_sweep.py --md OUT   # write it as the register document

Exit code 1 if any hit has no reason, so this can gate a commit.
"""
import argparse
import os
import re
import sys

ROOTS = ["monday"]
PATTERNS = [
    (r"\[\s*0\s*\]", "index 0"),
    (r"\[\s*-1\s*\]", "index -1"),
    (r"\bbars\[", "bars[i]"),
    (r"\[\s*:\s*5\s*\]", "slice [:5]"),
    (r"enumerate\(", "enumerate"),
    (r"\blen\(\s*bars", "len(bars) as a minute count"),
    (r"\bzip\(", "zip of two lists"),
]

REASONS = {
    'monday/signals.py::for pos, b in enumerate(bars or []):': "session_open: it IS the function that finds the first bar that traded, and the minute comes from the bar's own timestamp or index; pos is only the fallback for a bare fixture that has neither",
    'monday/signals.py::t = bar_dt(chunk[0])': "five_minute_buckets: chunk[0] only stamps the bucket's clock time; every bar in the group is inside the same five minutes, so it is not read as the first price of anything",
    'monday/replay/missed.py::bars[last_i] and treating its absence as the entry price closes the position at exactly 0.00%': 'last_traded docstring, not code: it is the reason the backward scan exists',
    'monday/replay/missed.py::top = min(int(last_i), len(bars or []) - 1)': 'last_traded: the bound is a minute, clamped to the list length, not a count of bars',
    'monday/replay/missed.py::b = bars[j]': 'last_traded: the row at minute j, skipped on the next line when it is None',
    'monday/ablation.py::for bar in bars[i + 1:last_i + 1]:': 'price_trade: i and last_i are minute indices into a minute-indexed day, and a None row is skipped on the next line',
    'monday/ablation.py::bar = bars[last_i] if last_i < len(bars) else None': 'price_trade: last_i is the session\'s flatten minute, bounds-checked; a missing row falls back to the entry price and the trade is labelled close-no-bid',
    'monday/history.py::hist_rows = guarded.bars(syms, window[0], window[-1]) if window else {}': 'window[0] and window[-1] are DATES bounding a request, not bars',
    'monday/history.py::rows = self.bars(symbols, window[0], window[-1])': 'window[0] and window[-1] are DATES bounding a request, not bars',
    'monday/marketdata.py::"bars": len(bars)}': "a count of the API's own bars, reported as a count of records",
    'monday/marketdata.py::"open": bars[0]["o"] if bars else None,': "same: an API bar list carries no None, and bars[0] is the session's first bar",
    'monday/marketdata.py::px = (last[0] if last else (bars[-1]["c"] if bars else 0)) or 0': 'live bars come from the API with no None rows; [-1] is the last completed bar the feed returned',
    'monday/marketdata.py::self.bars[sym] = [dict(r) for r in rows]': "assigning the API's rows to the symbol, not indexing",
    'monday/marketdata.py::vw = sum(b["vw"] * b["v"] for b in bars) / vol if vol else bars[-1]["c"]': 'same: an API bar list carries no None',
    'monday/replay/bars.py::def minute_index(bars, minutes=MINUTES):': "minute_index: max over the bars' own i, not the list length",
    'monday/replay/bars.py::for n, b in enumerate(bars or []):': 'normalise: it IS the function that places a bar at its minute from its timestamp; enumerate supplies a row number for the error message only',
    'monday/replay/candidates.py::"close": bars[i]["c"], "vol": bars[i]["v"], "base_vol": base_vol,': 'minute_rows: reached only after the None check above',
    'monday/replay/candidates.py::if i >= len(bars) or bars[i] is None: # no candle in this minute: absent, not zero': 'minute_rows: skips a name with no candle in this minute',
    'monday/replay/candidates.py::if len(bars) > i and bars[i] is not None]': 'baseline_vector: the bounds and None check',
    'monday/replay/candidates.py::n = max([len(bars) for _d, bars in history_symbol_rows] or [0])': "baseline_vector: the longest prior session's minute count, not a bar count",
    'monday/replay/candidates.py::vals = [bars[i]["v"] for _d, bars in history_symbol_rows': 'baseline_vector: same clock minute in a prior session, None-filtered',
    'monday/replay/cli.py::for n, b in enumerate(bars):': 'atr_inputs _stamp: skips a None row before stamping',
    'monday/replay/cli.py::return bars[-1]["c"] if bars else None': 'bars_close: filters None, so [-1] is the last bar that exists',
    'monday/replay/engine.py::days = [d for d in sorted(history_by_day) if d < day][-14:]': 'compute_ranking relvol: first five MINUTES of a minute-indexed day, None-filtered',
    'monday/replay/engine.py::if i >= len(bars) or bars[i] is None:': 'entry prefilter: skips a name with no candle in this minute',
    'monday/replay/engine.py::if not any(i < len(bars) and bars[i] is not None for bars in seen.values()):': 'day loop: continues only if some name has a bar at this minute',
    'monday/replay/missed.py::b = bars[i] if i < len(bars) else None': 'track_a: bounds and None checked',
    'monday/replay/missed.py::bar = bars[i] if i < len(bars) else None': 'track_b: bounds and None checked',
    'monday/replay/missed.py::for i in range(start_i, min(FLAT_I, len(bars) - 1) + 1):': 'track_a: the range bound is the flatten bar, not a bar count',
    'monday/replay/missed.py::for j in range(last_i, -1, -1):': 'track_b: the exit price is the last minute that traded, not bars[last_i]',
    'monday/replay/missed.py::if bars[j] is not None: # the last minute that actually traded': 'track_b: the backward scan for the last minute that traded, None-checked on this line',
    'monday/replay/missed.py::last_i = min(FLAT_I, len(bars) - 1)': 'track_b: same bound as track_a',
    'monday/replay/missed.py::tail = bars[j]': 'track_b: taken only after the None check above',
    'monday/replay/missed.py::tail = bars[min(FLAT_I, len(bars) - 1)] if bars else None': 'track_a: the last bar that exists, falling back to the entry price',
    'monday/replay/port_scenarios.py::bars["QQQ"] = fakes.rising_bars(T.DAY, px=500.0, step=0.0, last_vol=1000)': 'a test scenario: fakes.rising_bars returns dense fixture bars',
    'monday/replay/port_scenarios.py::client.calls, "bars_page_failed" in events, len(bars.get("S001") or []))': 'a test scenario counting the bars a fake client returned',
    'monday/replay/port_scenarios.py::last = bars[-1]["c"]': 'a test scenario building its own dense fixture bars / a test scenario: dense fixture bars',
    'monday/replay/port_scenarios.py::ok = ("bars_page_failed" in events and client.calls == 2 and len(bars.get("S001") or []) == 1)': 'a test scenario counting the bars a fake client returned',
    'monday/replay/port_scenarios.py::quotes = {"S003": (round(bars["S003"][-1]["c"] - 0.01, 2), round(bars["S003"][-1]["c"] + 0.01, 2), now - timedelta(seconds=5)),': 'a test scenario: dense fixture bars',
    'monday/replay/port_scenarios.py::quotes = {n: (round(bars[n][-1]["c"] - 0.01, 2), round(bars[n][-1]["c"] + 0.01, 2),': 'a test scenario: dense fixture bars',
    'monday/replay/signals.py::"""': 'first_five_minute_volume: filters None before summing',
    'monday/replay/signals.py::# each open comes from the first minute that traded': 'bar_checks c6: both sides None-checked',
    'monday/replay/signals.py::Nothing here reads beyond the current bar: every series is a prefix over bars[0..i]. The volume': 'module docstring, not code',
    'monday/replay/signals.py::b = bars[i]': 'bar_checks: reached only after the None check above / evaluate: reached only after the None check above',
    'monday/replay/signals.py::b = bars[i] if i < len(bars) else None': 'gain_from_open: bounds-checked and None-checked before use',
    'monday/replay/signals.py::bars[0] can be None (no trade in the first minute), so the open comes from the first bar that': 'gain_from_open docstring, not code',
    'monday/replay/signals.py::first = [b for b in (bars or [])[:5] if b is not None]': 'first_five_minute_volume: filters None before summing',
    'monday/replay/signals.py::first = [bars[i] if i < len(bars) else None for i in range(5)]': 'Series opening range: bars is minute-indexed, so range(5) IS minutes 0-4, each slot checked for None',
    'monday/replay/signals.py::for i, b in enumerate(bars or []):': 'five_minute_bars: skips None and groups by minute // 5',
    'monday/replay/signals.py::groups = {}': 'five_minute_bars: skips None and groups by minute // 5',
    'monday/replay/signals.py::if i >= len(bars) or bars[i] is None:': 'bar_checks: early return when bars[i] is None / evaluate: early return when bars[i] is None',
    'monday/replay/signals.py::o, _late_open = live.session_open(bars)': 'gain_from_open: bounds-checked and None-checked before use',
    'monday/replay/signals.py::out = {"c1": False, "c2": False, "c3": False, "c4": False, "c5": False, "c6": False}': 'bar_checks: early return when bars[i] is None',
    'monday/replay/signals.py::return False, checks, "window"': 'evaluate: early return when bars[i] is None',
    'monday/replay/signals.py::rows = [(d, bars) for d, bars in (history.get(symbol) or []) if len(bars) > i]': 'volume_baseline: len(bars) > i is a bounds check on a minute-indexed list',
    'monday/replay/signals.py::s = series.at(i)': 'bar_checks: reached only after the None check above / evaluate: reached only after the None check above',
    'monday/replay/signals.py::vals = [bars[i]["v"] for _d, bars in rows if bars[i] is not None]': "volume_baseline: bars[i] guarded by 'is not None' on the same line",
    'monday/replay/size_tape.py::for i in range(0, min(len(bars), sig.FLAT_I + 1)):': 'any_condition_minutes: bounds-checked range, bar_checks handles a None',
    'monday/replay/tape_coverage.py::bar = bars[j] if j < len(bars) else None': 'exit_reads: bounds-checked and None-checked',
    'monday/report.py::"bars": {"records": len(bars), "symbols": len({b.get("symbol") for b in bars})},': 'a count of report records, not of minutes',
    'monday/report.py::first, last = float(qqq_bars[0]["o"]), float(qqq_bars[-1]["c"])': "the live report's QQQ bars come from the API with no None rows",
    'monday/signals.py::continue': 'five_minute_bars: skips a None row before bucketing',
    'monday/signals.py::for b in bars[1:]:': 'atr(): API bars, no None',
    'monday/signals.py::for i, b in enumerate(bars or []):': 'session_open: it IS the function that finds the first bar that traded',
    'monday/signals.py::hi = lo = None': 'opening_range: bar_dt(None) is None and the row is skipped',
    'monday/signals.py::if len(bars) < 2:': 'atr(): API one-minute bars carry no None; len < 2 is a real too-few-bars',
    'monday/signals.py::if not bars:': 'compute_signal: closes filter None',
    'monday/signals.py::if not o or last is None:': 'qqq_gain_from: the last bar that exists',
    'monday/signals.py::last = bars[-1]': 'compute_signal: live bars carry no None, and an unreadable last bar is caught by bar_dt below',
    'monday/signals.py::last = next((b for b in reversed(bars or []) if b is not None), None)': 'qqq_gain_from: now goes through session_open',
    'monday/signals.py::orh, orl = opening_range(bars)': 'compute_signal: first is the first bar that exists',
    'monday/signals.py::prev = bars[0]': 'atr(): API bars, no None',
}


def hits():
    out = []
    for root in ROOTS:
        for dirpath, _dirs, files in os.walk(root):
            for fn in sorted(files):
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dirpath, fn).replace(os.sep, "/")
                with open(path, encoding="utf-8") as f:
                    for n, line in enumerate(f, 1):
                        if "bar" not in line or line.lstrip().startswith("#"):
                            continue
                        for pat, why in PATTERNS:
                            if re.search(pat, line):
                                out.append({"file": path, "line": n, "why": why,
                                            "code": line.strip()[:110],
                                            "raw": " ".join(line.split())})
                                break
    return out


def reason_key(row):
    """A hit's reason key: the file and the code itself.

    Keyed by line number, every reason silently detaches on the next edit above it and the gate
    then reports the untouched code as unreasoned. Keyed by the code, a reason is attached to what
    it justifies: change the code and the reason is gone with it, which is the intent.
    """
    return "%s::%s" % (row["file"], row.get("raw") or " ".join(row["code"].split()))


def summary(rows):
    """Per pattern and per tree, zeros included: monday/replay/ and monday/ (live) separately."""
    pats = [w for _p, w in PATTERNS]
    out = ["| pattern | replay | live | total |", "| --- | --- | --- | --- |"]
    for pat in pats:
        rep = sum(1 for r in rows if r["why"] == pat and r["file"].startswith("monday/replay/"))
        live = sum(1 for r in rows if r["why"] == pat and not r["file"].startswith("monday/replay/"))
        out.append("| %s | %d | %d | %d |" % (pat, rep, live, rep + live))
    return "\n".join(out)


def table(rows):
    lines = ["| file:line | pattern | code | reason |", "| --- | --- | --- | --- |"]
    for r in rows:
        key = reason_key(r)
        lines.append("| %s | %s | `%s` | %s |" % (key, r["why"],
                                                 r["code"].replace("|", "\\|"),
                                                 REASONS.get(key, "**UNREASONED**")))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", default=None)
    a = ap.parse_args(argv)
    rows = hits()
    unreasoned = [r for r in rows if reason_key(r) not in REASONS]
    text = table(rows)
    if a.md:
        with open(a.md, "w") as f:
            f.write("# Positional access to bar lists, both trees (gate 12)\n\n")
            f.write("Generated by `python3 tools/positional_sweep.py`. A bar list is "
                    "minute-indexed and a minute a name did not trade in is None, so a position is "
                    "not a minute. Every hit carries a reason; a hit with none fails the script.\n\n")
            f.write(summary(rows) + "\n\n")
            f.write(text + "\n\n%d hit(s), %d unreasoned.\n" % (len(rows), len(unreasoned)))
    else:
        print(text)
    print("\n%d hit(s), %d unreasoned." % (len(rows), len(unreasoned)), file=sys.stderr)
    return 1 if unreasoned else 0


if __name__ == "__main__":
    sys.exit(main())
