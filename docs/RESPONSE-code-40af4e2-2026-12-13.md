# Code review of `code/merged-2026-12-12` at `40af4e2` (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Scope of this pass:**
- the replay's day loop (`monday/replay/engine.py`), its books (`monday/replay/books.py`) and its signals (`monday/replay/signals.py`);
- the live signal and baseline (`monday/signals.py`);
- the live virtual books (`monday/books.py`);
- the live entry limit (`monday/accounts.py`);
- the costs, in every module.

The rest of the tree follows in a later pass.

**What holds up:**
- **Costs** are 0.02% per execution on both sides, as a cost line, everywhere they appear.
- **The live entry limit** matches §6 exactly: the 1¢ floor, 2 bps, the 3 bps cap, whole cents below $33.33, ceiling to the cent, and the effective offset in cents, bps and R.
- **`half_up_cent`** is correct, including 1.005.
- **The flatten** is derived from the session's close, so half days flatten at 12:50.
- **The fill rules** in `exit_for_bar` (stop at the open on a gap, else `min(bid, level)`; target at its level, or the open on a gap up) match §7.
- **`first_five_minute_volume`** sums the minutes that exist.

The findings below are ranked by what they do to the number. R1 to R3 are timing defects in the replay. All three change the five-year figures, and none of the existing tests can catch them, because each test checks a function, not where in time the function is called.

---

## The replay: blocking the run

### R1. Exits are evaluated on the signal bar, before the order exists

`engine.py`, the day loop. At iteration `i` the entry is decided at the close of bar `i`, and `acct.open(..., i + 1, ..., bar=i)` stores `entry_minute = i + 1` and `entry_bar = i`. The exits loop then runs in the same iteration, on bar `i`:
- its guard is `if pos.get("entry_bar", pos["entry_minute"]) > i: continue`;
- `i > i` is false, so bar `i` is evaluated.

Bar `i` is the signal candle. All of it happened before the decision, and so before the order was sent at `(i + 1) * 60 + latency`.
- **A wide signal bar** (low more than 0.65% below the fill) books a stop the market never gave the position.
- **A long upper wick** can do the same for the target.

**Fix:** skip every bar before the fill minute: `if i < pos["entry_minute"]: continue`.

**Test:** an entry whose signal bar's low is below the stop and whose later bars never reach it. No exit.

### R2. The fill-minute rule is applied to the wrong bar

`on_entry_bar = (pos["entry_minute"] + 1 == i)` is true at `i = entry_minute + 1`, the second bar after the fill. On that bar the target is suppressed (`probe["target"] = None`), so a genuine target on the first full bar after the fill is thrown away.

On the fill minute itself (`i = entry_minute`), both levels are tested against the whole bar's high and low. That includes the seconds before the fill:
- a high from before the fill can book a target that was never available (optimistic);
- a low from before the fill books a stop, but it is not flagged ambiguous.

§7 (CL-11): "an exit inside the fill minute is allowed, on prices after the moment of the fill only … With only a candle, if it cannot be told whether the low came before or after the fill, the minute counts as a stop and is counted among the ambiguous minutes."

**Fix:**
- `on_entry_bar = (pos["entry_minute"] == i)`;
- on that bar, the target is not available;
- a stop on that bar is marked `ambiguous`;
- if trade prints for the minute are on the tape, use them instead of the bar, as §11.3 allows.

**Tests:**
- a target reached on the first full bar after the fill is taken;
- a high on the fill bar books no target;
- a low on the fill bar books a stop with `ambiguous` true.

### R3. The 10-second order window starts before the order is sent

`rest_against_path(path, lim["limit"], (i + 1) * 60.0, lifetime)` starts the window at the minute boundary. The order is sent at `(i + 1) * 60 + latency`, 2 s later by the declared latency. The same loop already uses that time for the quote (`at_send`). So the replay can fill on asks from the two seconds before the order existed.
- On a breakout the ask is lowest in those seconds, so this fills orders the live engine would miss, at prices it would not get.
- It also moves §9's ran/returned split, because the cancel time moves.

§6 counts the 10 s from the broker's acceptance.

**Fix:** start the window at `(i + 1) * 60 + latency_s`, capped at the end of the minute as now. If an acceptance latency is ever declared, add it as well.

**Test:** an ask at or below the limit only in the first 2 s of the minute. No fill.

### R4. VWAP: the two trees compute different numbers

- **The replay** (`Series`) uses the typical price, `(h + l + c) / 3`, for every bar.
- **The live engine** (`session_vwap`) uses the bar's own `vw` when present.

§2 (CL-14): "Σ(vw × v) / Σv". So condition 2 and B's VWAP exit can differ between live and replay on the same bars.

**Fix:**
- one function in both trees: `vw` when the bar carries it, the typical price only when it does not;
- if the store holds no `vw`, say so in the report's header, because then the replay knowingly differs from live.

### R5. Condition 5's baseline: both trees leave out minutes with no trades, and live does not require 20 sessions

§4 condition 5 says the same minute's average over the 20 prior sessions, all 20 required. CL-5 says a missing minute is a minute with no trade, so its volume is **0**. Both trees average only the sessions that traded in that minute:
- **the replay:** `vals = [... if bars[i] is not None]; sum(vals) / len(vals)`;
- **live:** `build_vol_baseline` takes, for each minute, the last 20 *dates that had a bar in that minute*. That reaches back past 20 sessions on a thin name, and it never requires 20 at all (one date is enough).

The baseline is overstated wherever minutes go untraded, so condition 5 is harder than the rule. Live and replay also disagree with each other.

**Fix, one function for both trees:**
- the last 20 sessions, as sessions, not as dates with a trade at that minute;
- a missing minute counts as 0;
- the sum is divided by 20;
- `None` (no baseline) when fewer than 20 sessions exist;
- split-adjusted, as now.

**Test:** a minute that traded in 15 of the 20 sessions has a baseline of the sum divided by 20, identical in both trees.

### R6. V1 and V4 silently trade without their filter if the in-play set is not formed

The in-play set is built only `if i == 5 and in_play is None and relvol_base`. If bar 5 is skipped (the loop `continue`s when no name has a bar at that minute), or if `relvol_base` is empty, `in_play` stays `None`. The filter line then reads `... and in_play is not None and sym not in in_play: continue`, which lets every name through. V1 and V4 become V0 for that day, and nothing records it.

**Fix:**
- build the set from bars 0–4 at the first iteration at or after 5, whatever happens at bar 5;
- if it still cannot be formed, V1 and V4 take no entries that day and write `data_gap` with the reason.

**Test:** an empty relative-volume base. V1 has no trades, and a `data_gap` row is written.

### R7. On a half day, an entry can be decided at the flatten bar

The entry window runs to `ENTRY_LAST_I = 359`. The loop stops at `flat_i`, which is 199 on a half day, so entries are allowed up to 199. An entry decided at `i = flat_i`:
- fills in minute `flat_i + 1`;
- but is flattened at the close of bar `flat_i`, in the same iteration, before its own fill.

The spec has no explicit rule here. It sets 15:30 and 15:50 on a normal day: a 20-minute gap. **Proposal, for agreement:** on any session, the last entry decision is 20 minutes before the flatten, which is 12:30 on a half day. If that is not agreed, it goes to the owner.

### R8. A gap open above the target is not ambiguous (minor; it errs against us)

If the bar opens at or above `target + 1¢`, the open printed first, so the target was reached before any low in that bar. `exit_for_bar` treats a bar with both levels in it as ambiguous and takes the stop. Mirror the existing gap-down logic: an open beyond either level decides the order.

### R9. The calibration's fallbacks

- `atr_inputs` (`cli.py`): with no tradable set given, it calibrates `k` on "every name with an ATR". §8 says the tradable names. Refuse instead of falling back.
- Both calibrations accept an ATR built from as few as 3 five-minute bars (`len(fives) >= 3`). §8 says the 14 most recent completed. Require 15 rows (14 true ranges); otherwise leave the name out of the median.
- The config note `atr_mult_source: "calibrated on the whole pool"` contradicts §8 and the code. Correct the wording.

---

## The live engine

### L1. The live virtual books do not use the §8 execution model

`VirtualBook.on_minute`:
- **Entry at the ask, always filled** (`entry_px = ask` for V0–V4, `ask + bps` for V5). §8 says: "the limit rule of §6 against the recorded ask path". `entrywatch` already samples the ask for 10 s after an order, so the data exists.
- **Triggers on one snapshot price per minute** (`trigger = last or bid`). §7 says a trade print triggers and a bid alone triggers nothing, and the paired ledger was moved to the minute's low and high for exactly this reason. The books still miss any touch that happens inside the minute, and they fall back to the bid as a trigger.
- **The gap rule compares the stop with `snap.get("open")`, which is the session's open, not the minute's.** A name that opened below its later stop level then fills every stop at the day's open.

So the live V0–V6b results will not be comparable with the replay's V0–V6b, which is the comparison the books exist for.

**Fix:** the live books call the same `rest_against_path`, `exit_for_bar` and fill functions as the replay, fed with the recorded ask path and the completed minute bar.

The real accounts A and B are not affected. Their stops and targets are legs at the broker.

### L2. The snapshot VWAP fallback

`vwap = session_vwap(bars) or snap.get("vwap")` falls back to the dailyBar figure that CL-14 rules out. If there is no bar VWAP, condition 2 is false. Drop the fallback.

### L3. Stale comment

`compute_signal`'s comment says condition 6 "is NOT judged" when there is no 09:30 candle; the code judges it on the late open, as the owner's answer to question 3 requires. Correct the comment, so the next reader does not "fix" the code back to it.

---

## What this means for the run

- **Blocking:** R1 to R7. Each changes trades or prices in the five-year figures. R1, R2 and R3 change every day.
- **Not blocking the run, but owed before any live-versus-replay comparison of the books:** L1.
- **Owed before Monday's session:** L2, and the B entry path note below.

**A note, not a finding:** account B enters through two separate limit orders, a bracket for one half and an OTO for the other. They can fill differently: one fills and one does not, or both fill at different prices. That makes B's position different from A's for reasons that are not the exit rule. Record how often it happens in the first sessions. If it is frequent, the split should happen after a single fill.

**Every fix lands with its named test.** The existing suites passed with all nine replay defects present, so their passing is not evidence for these points.
