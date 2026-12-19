# Assessment of the red-team review (Astra, 11 Dec 2026)

**Reviewed:** `red-team-astra-2026-12-11/` — the challenge book (16 challenges, C01–C16), two scripts and their outputs, kept here as received.
**Checked against:** the recorded Friday session in `sessions/2026-12-11/` and the audited engine.
**Executable checks:** `tests/test_red_team_claims.py` (8 tests).

## Verdict in one paragraph

The review is right on the thing that matters most. Four trades on one IEX session prove nothing about an edge. Every proposed change has to be tested as research against a replay and a holdout before it touches the rules. Its arithmetic holds, and both of its scripts reproduce their outputs exactly from the archive (17/17 and 18/18).

It has three weaknesses:
- It reads the Friday rejection log as if every row were a real check. A quarter of the rows are not checks: 207 of the 842 are empty records from the bars-truncation defect, which the review did not detect.
- It presents an adverse-fill risk (C07) as if Friday showed it. On Friday every fill was at or better than the ask.
- One illustrative payoff row breaks the account B rule it is meant to illustrate.

None of these weaknesses overturns a challenge. They change the evidence quoted for C02 and C07.

## Facts it states about Friday

| Claim | Check | Verdict |
|---|---|---|
| 4 entries: NFLX 09:44, MSFT 10:49, META 11:30, AVGO 13:18 | decisions.jsonl | **Correct** |
| Ask above the opening-range high: NFLX 1.0413%, MSFT 0.2429%, META 1.1251%, AVGO 3.8953% | recomputed | **Correct** |
| MSFT accepted at a 0.215% spread | decisions.jsonl | **Correct** |
| 842 rejection rows; c1 failed 373, c6 failed 282, both 279 | recomputed | **Correct** |
| phi(c1, c6) = 0.7807 | its own script prints 0.7805 | **Typo** (immaterial) |
| "IEX / 5-minute / 10-stock experiment" | IEX and 10 names are correct. Bars and EMA were 1-minute; only the cycle spacing was about 5 minutes (1 to 6 minutes apart). | **Partly correct** |
| The Monday SIP two-account engine is not in the archive | yes, and the 2.5A shadow-book engine (4afe8498) is missing as well | **Correct** |
| One real target, two invalid-quote exits, one time exit | exits.py tally | **Correct** |

### Where the evidence is weaker than stated

1. **207 of the 842 rows carry no conditions at all.** They are the symbols the truncated bars request returned nothing for (audit finding 1): TSLA from 11:22, NVDA from 11:36, NFLX from 11:57, and others later. Counting them as "neither c1 nor c6 failed" inflates the association:
   - The 567 rows that were actually scored give **phi = 0.695**.
   - One row per symbol-minute gives **0.671**.

   The association is still strong, but the stated figure overstates it. More importantly, Friday's rejection tape is **incomplete**: for hours, three of the ten names were never scored. Any conclusion from that tape about which conditions matter (C02) is drawn from a censored sample.
2. **C07 / H3, the adverse fill:** the mechanism is real. Levels are set from the decision ask, and only a partial buy re-anchors on its average fill (the user's decision at 13:21). Friday did not show it, though:
   - All four buys filled **at or below** the IEX ask, by 0 to −10 bps.
   - The realised R at entry was 2.0 to 2.54, not below 2.

   That is likely an IEX artefact: the IEX ask sits above the NBBO, so the fill looks good. On SIP the decision ask will be the NBBO, and the review's concern becomes the live one.
3. **`paired_exit_payoffs.csv` row −0.65%:** under account B the runner's stop moves to the entry once the target is hit. The runner cannot normally exit at −0.65%; its floor is the entry, less slippage or a gap. Every other row is correct, including the central point: the runner must exit **above +1.30%** for B to beat A on the same entry.

## The 16 challenges

| ID | Challenge | Verdict | Note |
|---|---|---|---|
| C01 | Breakout freshness (AVGO +3.9% over ORH) | **Valid research question** | A distance cap is a rule change. Log the distance normalised by ATR or OR range on every candidate first. |
| C02 | Redundant conditions | **Valid, evidence overstated** | See the 207 no-data rows above. An ablation needs the full SIP tape. |
| C03 | Volume can be distribution | **Valid** | c5 was the most frequent failure on Friday (502 times). Candle close-location is cheap to log. |
| C04 | Relative strength in a falling market | **Valid** | The +0.10% vs QQQ −2.00% case does pass c6. Log QQQ's position against its VWAP as a field, not a filter. |
| C05 | Late entries until 15:30 | **Valid** | A 15:29 entry has 21 minutes to reach +1.30%. Bucket the results by entry time. |
| C06 | One 0.65% stop for every name | **Valid** | Nothing to change before data exists. |
| C07 | Fill skews the 2:1 | **Valid mechanism; not observed Friday** | See above. The Monday logs must record decision ask → fill → levels → exit fill per trade. |
| C08 | 0.30% spread vs 0.65% stop | **Valid, and sharper than stated** | The stop is set from the ask and read off the bid. A 0.30% spread leaves only about 0.35% of quote movement before the stop; MSFT at 0.215% left about 0.435%. |
| C09 | Choosing between more than 2 signals | **Valid** | The shadow book (2.5A) already logs the losers' virtual outcomes, so this can be measured without a rule change. |
| C10 | Correlated positions (NVDA + AMD) | **Valid** | Log the sector of each pair held together. |
| C11 | Universe: 190 is not the literal union of the indices | **Factually right, already decided** | The owner chose the 190 pool "as is" (11 Dec). It is recorded as a decision, not a defect. |
| C12 | Stop ban for the whole day | **Valid research question** | The shadow book can record hypothetical re-entries. |
| C13 | News, gaps, halts | **Valid** | Stratification needs event flags in the tape. |
| C14 | A and B are confounded | **Valid, and the most important for the design** | B's runner holds a slot that A has free, so the two accounts diverge after the first runner. Comparing whole-account P&L does not measure the exit rule. See the recommendation below. |
| C15 | Runner economics | **Correct arithmetic** | B beats A only if the runner exits above +1.30%. |
| C16 | Real edge vs paper illusion | **Correct** | This is the frame for all of the above. |

## What it does not cover

The review is about the strategy. It does not look at whether the code does what the rules say, and that is where the session's real losses of information happened. All of the following were in the code (see `docs/AUDIT-2026-12-12.md`) and none was in the review:
- truncated bars;
- a third position possible through a working buy;
- a daily stop that did not cancel working orders;
- shadow exits without the quote gate;
- a missing cooldown after reconciled exits;
- a status-read error that cancelled orders;
- gaps in the chain.

A strategy test run on an engine with those defects measures the defects.

## Recommendations taken from the review (none changes a trading rule)

1. **Paired A/B ledger (C14, C15).** For every real entry, record what A's exit and B's exit would each have produced on the *same* fill. This works exactly like the shadow book does for names 101–190. Whole-account A vs B stays as the operational result; the paired ledger is the measurement of the exit rule.
2. **Log, don't filter (C01, C03, C04, C05, C08, C10, C13).** Add these fields to every scored candidate:
   - distance over ORH, in % and in OR-range units;
   - candle close location and wick;
   - QQQ against its VWAP;
   - minutes left to flat_by;
   - spread as a share of the stop;
   - the sector of any position already held;
   - an earnings or news flag.

   No threshold is applied until a pre-registered test on a holdout says so.
3. **Measure execution on SIP (C07).** Record decision ask, fill, the realised R at entry, and the exit fill against its level, per trade.
4. **Treat Friday's tape as censored.** Exclude it from any condition-importance analysis, or use only its scored rows and say so.
