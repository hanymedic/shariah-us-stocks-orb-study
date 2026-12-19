# The bars indexing fix: handoff note

State at 2026-12-12 21:15 EET, commit 3c23a07, tree clean.

## The defect

`monday/replay/bars.py:27`, `normalise()`: `b["i"] = n`, the row's position. The VPS pull writes
`{o,h,l,c,v,t,n,vw}` with no `i`, and a symbol with no trade in a minute has no bar for it, so from
the first missing minute every later bar carries a minute index that is too small. The tape is keyed
by CLOCK minute, so a shifted symbol reads a quote from the wrong minute, and so do the conditions,
the opening range, VWAP, EMA9, the entry window, the exits and the flatten.

Measured on the real file `bars/2024-12-09.json` (on this box:
`/downloads/2024-12-09.json-d046a4ae.gz`): 190 symbols, 142 shifted, worst 293 minutes (TPL). Every
symbol's first bar is at 09:30 ET on that file, so a first-bar origin does not undercount there.

## The order of work (the owner, 2026-12-12)

1. The fix below.
2. Test it on the real file with gaps (TPL), asserting each bar's minute equals its own timestamp.
3. Coverage gate on the fixed rules.
4. Second pull from its list.
5. Content gate on the new minutes.
6. Seal.
7. Probe.
No freeze before 1 and 2.

## What to change

- **One function**, `bars.session_minute(t, day)`: `i = round((t in America/New_York - 09:30)/60) - 1`
  because bar `i` closes at 09:30 + i + 1 minutes. Used by the replay loader, the volume baseline,
  the coverage gate, the fetcher and every check. Nothing else may compute a minute from a position.
- `normalise(bars, day)`: derive `i` from `t`. A row that carries an explicit `i` and a `t` must
  agree; a mismatch is a refusal, not a preference. A row with neither is refused: guessing the
  minute is what produced this defect.
- `normalise_day(day_bars, day)` and every caller (`cli.Store.bars`, `tape_fetcher`, the gate) pass
  the day through.
- Gaps stay gaps: `minute_index()` already places by `i` and fills the rest with None. It becomes
  correct once `i` is correct.
- Guards: `missed.py:35` (`b = bars[i]`) and `missed.py:72` (`bar = bars[i]`) index directly and
  raise on a gap.
- The sweep for list-order-as-minute, each one removed or justified in writing:
  `cli._stamp` (`b.get("i", n)`), `candidates.baseline_vector` (`bars[i]["v"]` over prior sessions),
  `signals.five_minute_bars` (chunks of five positions, not five minutes), `signals.Series`'s opening
  range (`range(5)` positions, not minutes 0-4), `synth.*` (fixtures, justified), and any
  `enumerate(` over bars in `monday/replay/`.
- Tests: a mid-day hole; a TPL-like 293-minute shift; a name whose first bar is after 09:30; a name
  with no bar in 09:30-09:34 (must not trade, CL-5); the opening range from minutes 0-4 and not the
  first five bars; condition 5's baseline at the same clock minute across prior days; the flatten at
  15:50 for a gappy name. Re-run the two tests that pass for the wrong reason
  (`test_a_missing_minute_does_not_shift_the_series_or_end_the_name` and
  `test_the_engine_reads_a_name_by_its_own_minute_through_a_gap`): both fixtures supply `i`, so they
  never exercise `normalise`.

## Live engine

`monday/marketdata.py` and the live paths work from bar timestamps; no place outside
`monday/replay/bars.py:27` assigns `i` from a position (grep of `monday/`). Not yet read end to end:
hand to the engine builder or finish the read.
