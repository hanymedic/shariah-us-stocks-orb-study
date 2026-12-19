# Consolidated report: three reviews of the paper-trading agent

**Date:** 12 Dec 2026
**Subject:** the package `Paper-Trading-Complete-2026-12-11.zip`: the Friday engine, its session log, the universe, and the approved specification.

| Review | By | Scope | Evidence it ships | Can it be reproduced? |
|---|---|---|---|---|
| Code audit | Claude | code, log, universe | 203 pytest tests and 20 replay scenarios in this repository, plus a run against the delivered engine | yes: `python3 -m pytest` |
| Red-team challenge book | Astra | strategy logic and experiment design | 2 scripts and their outputs | **yes**: both scripts rebuild their outputs byte for byte |
| Code review and roadmap | Antigravity | code, logic, proposed rule changes | a 12-page PDF; "63 tests + 3,500 sessions" cited | **no**: the test suite and the simulator were not supplied; the PDF ends mid-section |

Each review is assessed claim by claim:
- [`../AUDIT-2026-12-12.md`](../AUDIT-2026-12-12.md) (the code audit);
- [`RED-TEAM-ASSESSMENT.md`](RED-TEAM-ASSESSMENT.md) (Astra);
- [`ANTIGRAVITY-ASSESSMENT.md`](ANTIGRAVITY-ASSESSMENT.md) (Antigravity).

## Bottom line

1. **The delivered engine was not safe to run at the specified scale.** All of these are confirmed by replaying the delivered code, and all are fixed in this repository:
   - with 100 names, most of the universe goes blind within the first half hour;
   - from March to November it would take no trade at all;
   - a busy open could put 100% of the account into five positions;
   - a halted name could be bought blind.
2. **No trading rule has been changed.** Every fix makes the engine do what the approved rules already say, or protects the data and the log.
3. **No review shows that the strategy makes money, and none can.** Four trades on one IEX session are no sample. The two reviews that propose rule changes agree on *what* to measure (stretch over ORH, market regime, candle quality, late entries, stop width, sector overlap, the A/B confound). Only a replay on recorded SIP data with a holdout can say which change helps. Antigravity's improvement table (PF 0.49 → 2.36) comes from a market it simulated itself and is not evidence.
4. **The most important design point for the next engine** comes from both strategy reviews: whole-account A vs B does not measure the exit rule. A paired per-entry ledger does.

## Code defects: who found what

✔ = found and correct · ◐ = partly · — = not raised

| # | Defect | Severity | Claude | Antigravity | Astra | Status |
|---|---|---|---|---|---|---|
| 1 | bars request truncated at 1,000 bars across all names: half the watchlist blind from 11:22 ET on Friday, most of 100 names within 30 minutes | critical | ✔ | ✔ T26 | — (analysed the affected rows as if valid) | fixed |
| 2 | a buy not yet filled does not take a slot: up to 5 orders, 100% of the account | critical | ◐ (partial-fill case) | ✔ T18 (full case) | — | fixed |
| 3 | session open hard-coded `-05:00`: under DST, no opening range, **no trades about 8 months a year** | critical | ✔ | ✔ T27 | — | fixed |
| 4 | halted, missing or crossed quote passes the spread condition; quote age not checked | critical | — | ✔ T28–T30 | — | fixed |
| 5 | hash chain: genesis restart anywhere, tail truncation, reordering, pre-unification tail | high | ✔ (all four) | ◐ T13 (genesis restart) | — | fixed |
| 6 | a locked-out instance writes to the chain | high | ✔ | ✔ T15 | — | fixed |
| 7 | the 40% deployment cap never binds | high | — | ✔ T19 | — | fixed |
| 8 | the daily stop does not cancel working orders (double sell) | high | ✔ | ✔ T38 | — | fixed |
| 9 | a failed status read cancels the order | high | ✔ | — | — | fixed |
| 10 | no cooldown after a reconciled or cancel-filled exit | high | ✔ | ✔ T23, T24 | — | fixed |
| 11 | shadow exits ignore the quote gate (the −$467.99 shadow loss at 11:37) | high | ✔ | ✔ W04 (evidence) | — | fixed |
| 12 | the stop ban is written before the stop executes | medium | — | ◐ T25 | — | fixed |
| 13 | daily-stop exit classified as a time exit | medium | ✔ | — | — | fixed |
| 14 | exit records carry no quote validity or spread | medium | ✔ | — | — | fixed |
| 15 | fills log the planned quantity on a partial fill | medium | ✔ | — | — | fixed |
| 16 | `flat_by` ignored (hard-coded 15:50) | medium | ✔ | — | — | fixed |
| 17 | `report.py` reads state only from the engine directory | low | ✔ | — | — | fixed |
| 18 | universe manifest holds another build's hashes | low | ✔ | ✔ W05 ("hand-edited": not shown) | — | fixed; builder reproduces the CSVs byte for byte |
| 19 | `compute_signal` docstring describes old rules | low | ✔ | — | — | fixed |
| 20 | engine `4afe8498` (with the 2.5A shadow book) missing; the Monday engine not written | open | ✔ | ✔ T02–T05 | ✔ | **open**: needs the package's author |

Both other reviews raised one item that is not a defect:
- **Antigravity T37:** the daily stop does not check the spread. By design it liquidates unconditionally.
- **Astra's phi of 0.78** between c1 and c6: it is inflated by the 207 empty rows from defect 1. The scored rows give 0.695.

## Strategy questions: where the two strategy reviews agree

None of these is a defect. They are hypotheses to test, and none has been applied.

| Question | Astra | Antigravity | Friday evidence | What to log first |
|---|---|---|---|---|
| Chasing stretched breakouts | C01 | L02, E2 | AVGO +3.90% over ORH | distance over ORH in % and in OR-range or ATR units |
| Breakout candle quality | C02, C03 | L01, E5 | — | close location in the range, upper wick |
| Market regime | C04 | L03, E3 | — | QQQ against its VWAP, QQQ from the open |
| Gap-down names counted "strong" | — | L04, E3 | — | gain from the previous close beside c6 |
| Late entries | C05 | E2 | AVGO 13:18; window to 15:30 | minutes left to `flat_by` |
| One stop width for every name | C06 | L05, E4 | — | 1-minute ATR, OR width |
| Fill vs decision ask | C07 | L09 | fills 0 to −10 bps, better than ask (IEX) | ask, fill, realised R at entry, exit fill vs level |
| Spread vs stop | C08 | — | MSFT 0.215% leaves ~0.435% to the stop | spread as a share of the stop |
| Ranking among more than 2 signals | C09 | E2 | 6 slot rejections | shadow book outcomes (2.5A) |
| Sector overlap | C10 | L11 | — | sector of each pair held together |
| Universe: liquid vs in play | C11 | E1 | the owner chose the 190 pool "as is" | opening RVOL, gap, pre-market volume |
| Stop ban for the day | C12 | — | 61 `no_reentry` rejections | hypothetical re-entries in the shadow book |
| News, gaps, halts | C13 | E3 | — | earnings or news flag, halt flag |
| A/B confound | C14 | L07 | — | **paired A/B ledger per entry** |
| Runner economics | C15 | L06 | — | runner exit vs +1.30% |
| Dead positions | — | L08, E5 | MSFT 301 min, −$31.55 | holding time and MFE/MAE |
| B order mechanics | — | W01, W02 | — | requirements for the Monday engine |

## Recommendations

### Before any session
1. Supply engine `4afe8498` with the 2.5A shadow book, or rebuild 2.5A on top of this repository.
2. Build the Monday engine on this repository, not on the delivered code. All 20 scenarios and the whole-day simulations stay as its gate.
3. Recompute the top-100 ranking on SIP (the manifest says so).

### For the Monday engine, rule-neutral
4. **Paired A/B ledger:** for every real entry, record A's and B's outcome on the same fill.
5. **Candidate tape:** log every field in the table above on every scored candidate, so each proposal can be tested later without re-running the market.
6. **B order mechanics:** handle a 1-share split (W01). If resting stops are used, handle Alpaca's rejection of a stop at or above the market (W02).

### Research only, behind the owner's approval
7. Each of E1–E7 and C01–C13 as a pre-registered test on recorded SIP data with a holdout, one at a time, reporting every variant tried (Astra's protocol).

## Numbers that differ between the reviews

| Number | Claude | Astra | Antigravity | Correct |
|---|---|---|---|---|
| rejection rows | 842, of which 207 empty | 842 (all treated as checks) | 207 / 842 = 24.6% blind | 842 rows: 207 empty, 567 scored on the seven conditions, 68 refused for other reasons |
| phi(c1, c6) | 0.695 on scored rows | 0.7807 (text), 0.7805 (script) | — | 0.7805 all rows; 0.695 scored |
| engine line count | 1,514 | — | 1,515 | 1,514 lines (`wc -l`) |
| R at entry | 2.0–2.54 (actual fills) | below 1 (hypothetical +0.35 fill) | 1.35 (hypothetical +0.18%) | actual Friday 2.0–2.54; the risk is real on SIP |
| current strategy | not estimable | not estimable | PF 0.49, win 25.1% (their simulation) | not estimable from the available data |
