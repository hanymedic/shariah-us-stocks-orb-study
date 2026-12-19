# Review response to docs-v31 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/POSITIONAL-ACCESS-2026-12-12.md`, `docs/QUESTIONS-FOR-OWNER-2026-12-12.md` and the register at docs-v31 (commit `d148131`).

The published sweep is accepted as the method. It gives counts per pattern in each tree, zero `zip`, 57 hits and a reason for each. Reading the reasons line by line, three of them do not hold. Each is a defect or a missing statement. They belong to gate 12 and must be fixed or explained before it closes.

---

## 1. `monday/replay/missed.py:42`: track_a's flatten price can fall back to the entry price (a defect)

`tail = bars[min(FLAT_I, len(bars) - 1)] if bars else None`

The reason given is "the last bar that exists, falling back to the entry price". The code does not take the last bar that exists; it takes the bar at that position. If the name did not trade at the flatten minute, `bars[FLAT_I]` is `None`. The missed position is then closed at its entry price, a result of exactly zero, whatever the price did all day.

`track_b` does this correctly at lines 99–100: it scans backwards for the last minute that traded. `track_a` must do the same.

This moves the missed book on every gappy name that is still open at the flatten. It also moves the §9 decision rule, which reads the missed book.

**Required:**
- use the same backward scan in `track_a` as in `track_b`;
- a test on a fixture with `None` at `FLAT_I` and a traded bar before it;
- the row records the fix.

## 2. `monday/marketdata.py:464`: a zero price fallback in the live engine (a defect)

`px = (last[0] if last else (bars[-1]["c"] if bars else 0)) or 0`

RESPONSE-docs-v16 set the rule that a missing price is skipped and never filled with zero. Here a name with no last trade and no bars gets a price of 0.

**Required:**
- return `None`;
- every caller handles `None` as "no price";
- if a caller cannot, say which one and what it does with it;
- a test that a name with no trade and no bars produces no price, not 0.

## 3. `monday/marketdata.py:471`: the open from `bars[0]` holds only if the request starts at 09:30 ET

`"open": bars[0]["o"] if bars else None`

The reason given is that "an API bar list carries no None". That is true, but it is not enough. If the bars request starts before 09:30 ET, `bars[0]` is a pre-market bar and the "open" is wrong.

**Required:**
- state in the reason, with the line that proves it, that the request's start is the 09:30 ET session open;
- or, better, use `session_open` here as well, which is the one shared function both trees agreed to;
- the same applies to `report.py:238` (QQQ's `[0]` open and `[-1]` close).

---

## The owner's questions

`docs/QUESTIONS-FOR-OWNER-2026-12-12.md` is a good form. The reviewer's recommendations in it are stated correctly. The owner is being asked to answer it.

## Where the review stands

- **Agreed:** everything up to docs-v31.
- **Open from the review side:** the three items above, all inside gate 12.
