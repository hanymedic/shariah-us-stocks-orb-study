# Code review of `code/merged-2026-12-12` at `40af4e2`, pass 4 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Tree read:** `40af4e2`, zip sha256 `a29dde18…`, line numbers this tree's.

**Scope:** `monday/ledger.py` and the places that drive it, because this is the instrument the whole A/B question rests on. The consolidated report's own line is that whole-account A versus B does not measure the exit rule and a paired per-entry ledger does; this module is that ledger.

---

### L18. The two paths are judged on different evidence, so the difference between them is not the exit rule

`ledger.py` `observe` (60). For account A's path:

- the stop triggers on the minute's low, `if lo and lo <= rec["stop"]` (73);
- the target triggers on the minute's high, `elif hi and hi >= round(target + 0.01, 2)` (75).

For B's first half:

- the stop triggers on the low (86), consistent with A;
- the target triggers on the **last trade**, `elif last and last >= round(target + 0.01, 2)` (88).

For B's runner:

- the breakeven stop triggers on the **last trade** (96);
- the original stop, when the target has not been reached, triggers on the **last trade** (104).

The module's own docstring says a minute's low and high decide the trigger because a stop the low touched and the close recovered from is still a stop. That is applied to A and to B's first half, and not to B's runner. And it says the target is a trade a cent through, which is the high, and that is applied to A and not to B's first half.

**Cost.** Both differences run in the runner's favour: the runner survives minutes whose low pierced its stop, and B's first half misses targets whose cent-through print was not the last trade. The `difference_b_minus_a` that this file exists to produce is therefore partly the trigger rule, not the exit rule, and the report prints it as the measurement of the exit rule.

**Fix.** Pass `lo` and `hi` into both paths and use the same three tests for both: stop on `lo <= level`, target on `hi >= target + 0.01`, time on the flatten. One function, called twice, with the rule as the only parameter that differs.

**Test.** A minute whose low is below the runner's stop and whose last trade is above it: assert both paths stop. A minute whose high is a cent through the target and whose last trade is below it: assert both paths take the target.

### L19. The 15:50 close finishes open records without evaluating the 15:50 exit

`engine.py` `close` (1237) calls `self.ledger.force_close_all(...)` directly. `_ledger_observe` is not called from `close`, and the live loop does not run a 15:50 `on_minute`: at `flat_by` it calls `close` and `continue`s (1461). So the last observation any open trade gets is 15:49.

`force_close_all` (160) calls `_finish` for every open record regardless of whether either path has an exit. A trade still open at the close is written with `a.exits == []` and `b.exits == []`, `pnl` 0 on both, and `difference_b_minus_a` 0.

**Cost.** Every trade that runs to the flatten, which is the population the time rule exists for, enters the paired summary as a tie. The report's `paired` block (report.py, 385) sums those zeros into `b_minus_a`, so the measurement is diluted by exactly the trades where the exit rule matters most.

**Fix.** Call `_ledger_observe(now, sigs, force_flat=True)` in `close` before `force_close_all`, with the flatten minute's bid, low and high, so both paths take their time exit at 15:50. If a path still has no exit, do not write a result: write the record with a `missing_exit` flag and leave it out of the summary.

**Test.** A trade open at 15:49 with no exit; call `close`; assert both paths carry a time exit at the 15:50 price and that the summary counts it.

### L20. The ledger's stop is not the same basis on every record, and it follows A only

`_ledger_observe` (1091) registers the stop as `e.get("stop") or entry_levels(decision_ask)[0]`. After an immediate fill, `e["stop"]` is the fill-based level (`accounts._relevel_from_fill`); after a pending fill it is the ask-based level set in `_entries` before the order was sent. So two records in the same session are measured with stops derived from two different prices, and the docstring's "both paths start from the same decision ask" is true of one and not the other.

The loop iterates `a.entries` only, so a trade B takes and A cannot (the divergence the module exists to explain) has no paired record at all.

**Cost.** The paired sample mixes two stop bases, which changes when a stop triggers by the size of the fill-versus-ask difference, and it silently omits the trades where the two accounts diverged, which are the ones the divergence log says matter.

**Fix.** Register `entry_levels(decision_ask)` explicitly, so the basis is the same for every record and matches the docstring; and register from either account, with `account` on the record, when only one of them took the trade.

**Test.** One immediate fill and one pending fill in the same session: assert both records carry the same stop basis. A trade B takes and A does not: assert a paired record exists with `account: "B"`.

---

## What this means for the run

The paired ledger is the one measurement the owner's design question turns on, and as built it compares two paths judged differently, drops the flatten population to ties, and mixes two stop bases. None of these is a crash; all three change the number the ledger exists to produce, in the runner's favour on the first.

**Every fix lands with its named test.** The existing suites pass with every finding above present, so their passing is not evidence for these points.
