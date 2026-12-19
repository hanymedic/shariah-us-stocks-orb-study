# Code review of `code/merged-2026-12-12` at `40af4e2`, pass 6 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Tree read:** `40af4e2`, zip sha256 `a29dde18…`, line numbers this tree's.

**Scope:** the replay's report (`monday/replay/report.py`, 1,141 lines), which prints the five-year number, and the shadow book (`monday/shadow.py`, 449 lines), which is the record for ranks 101 to 190.

---

### L25. The curve table prints a day mean and a t-statistic computed on trading days beside a session count of all days

`daily_curves` (`report.py`, 246) builds the curve over every replayed session, including the ones that traded nothing (`rets = [by_day.get(d, 0.0) / start for d in days]`, 268), and `build` passes `sessions` in from every `DayResult` (447). That part is right, and the module's docstring states the principle.

The statistics are computed on a different population: `day_pnl_mean`, `day_pnl_se` and `t_stat` all use `by_day.values()` (273-278), which holds only the days with at least one trade. `worst_day` and `best_day` are the same.

`render` then prints them in one row (1131): the `sessions` column is `c["days"]`, every session, and the next columns are `day_pnl_mean`, `day_pnl_se`, `t_stat` and `worst_day`, all trading-day figures, under a header that says `sessions | sessions traded | day mean $ | day SE | t`.

**Cost.** A reader takes the day mean as the mean over the sessions count beside it. On a book that trades 300 of 1,250 sessions the printed mean is about four times the true per-session mean, and the SE and the t-statistic move with it. `ranking()` (326) already does this correctly: it seeds every session with a zero before computing the SE and the bands. So the report contains two different day populations for the same statistic, and the one in the curve table is the one a reader will quote.

**Fix.** Compute the mean, the SE, the t-statistic and the worst day over `rets` (the all-session list the curve already uses), or add a column that says which population each figure is over.

**Test.** A two-session book that trades on one: assert `day_pnl_mean` equals half that day's P&L and that `t_stat` is computed on two points.

### L26. The shadow book's slot test compares against every real signal, not against the free slots

`shadow.py` `cycle` (150). When `slots_free_before > 0`, the test is `would_win = len(stronger_than) == 0` (189), where `stronger_than` counts every real and shadow signal of that minute above this one (177).

**Cost.** With two free slots and one real candidate, a shadow signal that is weaker than that real candidate would still have taken the second slot, and the book records `would_win_slot: false` and `outcome: "not taken: it would not have won a slot"`. The number the shadow book exists to produce, how much the two-slot cap cost, is understated exactly on the minutes when the real book had spare capacity. It also contradicts the module's own header, which says a shadow wins "if a slot was free and it was the strongest, or if it was stronger than the real signal that took the slot": with a spare slot there is no signal that took it.

**Fix.** With `k` slots free, a shadow wins if it is within the top `k` of the minute's combined strength ordering, not only if it is first.

**Test.** Two free slots, one real candidate and one weaker shadow candidate: assert `would_win_slot` is true and a shadow trade opens.

### L27. The shadow exits trigger on one snapshot price, not on the minute's range

`shadow.py` `track` (309). The A leg's stop fires on `last <= stop` (326) and its target on `last >= target + 0.01` (328); the B legs use `last` the same way (335, 340, 349). `last` is the snapshot's last trade at the moment the cycle runs, one print.

The live books were moved to the minute's low and high, and the paired ledger was moved to them for the same reason (L1 in pass 1). The shadow book, which is supposed to track the approved rules on ranks 101-190, still reads one print: a stop the minute's low touched and the close recovered from is missed, so the shadow keeps a position the real book would have stopped out, and a target the minute's high reached but the last trade did not is missed too.

**Cost.** The shadow book's virtual A and B results are not measured on the same trigger evidence as the books they are compared with, and the stop half of that bias is optimistic: the shadow under-reports losses on names 101-190, which is the population the slot-cap question is asked about.

**Fix.** Read the completed minute bar's low and high, as `books.VirtualBook` and `ledger.PairedLedger` now do, and record which source set the trigger.

**Test.** A minute whose low is below the shadow stop and whose last trade is above it: assert the shadow stops out.

---

## What this means for the run

None of the three blocks Monday: the shadow book and the replay's report are measurement, not execution. L25 is the one to fix first of the three, because it is the table a reader quotes the five-year result from, and a mean over a different population than the count beside it is the kind of number that gets carried into a decision.

**Every fix lands with its named test.** The existing suites pass with every finding above present, so their passing is not evidence for these points.
