# Assessment of the code review by Antigravity (11 Dec 2026)

**Reviewed:** "تقرير الفحص الشامل وفرم الاختبارات وخارطة تطوير الـ Auto Trading Agent", a 12-page PDF exported from Antigravity at 19:11 on 11 Dec 2026. A copy is in `antigravity-2026-12-11/`.
**Checked against:** the engine as delivered (commit `0766e98`) and the recorded Friday log.
**Evidence:**
- `docs/audit/delivered-engine-vs-all-scenarios.txt`: every replay scenario run against the delivered engine.
- New scenarios `accepted_buys_hold_slots`, `deployment_cap_is_total`, `halted_name_not_bought`, `stop_ban_after_execution`.
- Quote tests in `tests/test_signals.py`.

## Verdict in one paragraph

This is the strongest of the three reviews on the code. Every code defect it names that I could test is real. Four of them were **not** in my audit:
- **T18 (critical):** the full form of the slot bug. Five buys left `accepted` meant five orders and 100% of the account. I had found only the partial-fill case. The delivered engine, replayed, sends all five.
- **T19:** the 40% cap never bound.
- **T28–T30:** a halted name, or a crossed quote, passed the spread condition.
- **T25:** the stop ban was written before the stop executed.

All four are fixed now, each with a scenario that fails on the delivered engine and passes on the fixed one. Its consequence for the DST bug is sharper than mine: zero trades for about eight months a year. On Friday's numbers it agrees with me to the row (207 of 842).

Its weaker half is the strategy part:
- **"63 tests + 3,500 sessions" cannot be reproduced.** The test suite and the simulator (`brutal_test_suite.py`) were not supplied.
- **The improvement table is not evidence.** PF 0.49 → 2.36 and win rate 25% → 55% come from a synthetic market whose regimes the reviewer chose. A market simulated by the party proposing the filters tests the simulator, not the market.
- **The document is cut off** in the middle of E5. E6 and E7 are named in the table but never written out.

## Code findings, claim by claim

| ID | Claim | Check | Verdict |
|---|---|---|---|
| T18 CRITICAL | A buy left `accepted` or `partially_filled` is not added to `open_syms`; the loop buys every remaining candidate: 5 orders = $100,000 | replayed on the delivered engine: **5 orders** | **Correct, and new.** My finding 2 had only the partial-plus-held case. Same root cause, same fix. |
| T26 CRITICAL | bars `limit=1000`, no `next_page_token`. 207 of 842 rows (24.6%) blind: TSLA 11:22, NVDA 11:36, NFLX 11:57. With 100 names, 67 blind after half an hour | log and arithmetic | **Correct.** Identical to my finding 1. At 10:00 ET, 100 names × 30 bars leaves about 33 names with data. |
| T27 CRITICAL | `open_iso` fixed at `-05:00`: under DST the request starts 10:30 EDT, `orh = None`, **zero trades for about 8 months a year** | code | **Correct.** Same bug as my finding 12, with the consequence stated more precisely. |
| T28–T30 CRITICAL | bid = ask = 0 (halt, quote gap): `quote_prices` copies `last` into both, spread 0.000%, c7 true, blind market order. A crossed quote gives a negative spread that passes. No quote-age check | code; scenario `halted_name_not_bought` | **Correct, and new.** Fixed with `quote_check()` and the gates `no_quote`, `crossed_quote` and `quote_stale` (60 s). |
| T13 CRITICAL | any record with `prev == "genesis"` at `i > 0` was accepted, so a forged record could pass verification | code | **Correct.** My finding 6b. |
| T15 CRITICAL | a locked-out instance calls `append_log("system.jsonl")` outside the lock and races the head | code | **Correct.** My finding 7. "30 of 45 records lost in dead branches, verify still ok" could not be reproduced without their suite; the mechanism is real. |
| T19 | the 40% cap is `equity × 0.40` per order, with open positions not subtracted | code; scenario `deployment_cap_is_total` | **Correct, and new.** Fixed: the cap is now on the total deployed (positions at market plus working buys). |
| T23, T24 | reconciled and cancel-returned-filled sells do not set `blocked`, so re-entry is possible a second later | code | **Correct.** My finding 5. |
| T25 | the name goes on the day's stop list before the sell succeeds, even for an invalid-quote exit | code | **Partly correct.** The ban was written before execution; that is fixed. "Even for an invalid-quote exit" held only before the 13:34 ET quote gate. After it, a stop is decided only on a valid price. |
| T37 | the daily-stop liquidation does not check spread validity | design | **Not a defect.** The daily stop liquidates unconditionally by design. |
| T38 | the daily stop does not cancel working sells, so it sells the same position twice | code | **Correct.** My finding 3. |
| T02–T05, W05 | the documents name engine `4afe8498…` (1,540 lines) with the 2.5A shadow book; the ZIP holds `053263b7…` (1,515 lines) without it | sha256 and line count | **Correct.** My finding 16. The file has 1,514 lines; 1,515 counts the final newline. |
| W05 | `universe_v02_top100.csv` was **edited by hand** after generation (Microsoft Corp added), so its SHA-256 differs from the manifest and would stop the 09:24:58 check | manifest, builder | **The mismatch is correct** (my finding 14). **"By hand" is not shown.** The builder, given MSFT's name, rebuilds both files byte for byte, so a rerun is equally consistent. No 09:24:58 hash check exists in this engine. |
| W04 | the shadow loss of $467.99 (AVGO stop 340.00, META 676.74 at 11:37:14) came from invalid IEX quotes: the real account held META above 682.13 at that moment, and AVGO later reached 351.80, above the shadow's 349.48 target | `shadow.jsonl`, `state.json` | **Correct**: −285.00 and −182.99. Fixed by my finding 8 (shadows now use the quote gate). |
| L08 | MSFT held 301 minutes and closed −$31.55 at 15:50 | log | **Correct.** |

## Strategy findings (L01–L12, W01–W02)

These are proposals and opinions, not defects in the code. They mostly overlap the red-team review; the consolidated report maps each one.

| ID | Point | Verdict |
|---|---|---|
| L01 | a shooting-star candle (open 99.95, high 101.90, close 100.02 over ORH 100.00) is green and a breakout: 7/7 | **Valid.** c4 checks only close > open. Research item: candle close location (also Astra C03). |
| L02 | chasing: c1 has no distance cap; AVGO bought +3.9% above ORH | **Correct fact** (ORH 337.84, ask 351.00). Research item (Astra C01). |
| L03 | c6 is relative only: QQQ −2.5% under VWAP, a stock +0.10% passes | **Valid** (Astra C04). |
| L04 | c6 measures from today's open (`dailyBar.o`) and ignores yesterday's close: a −14.5% gap-down stock that bounces 0.6% passes as "stronger than the market" | **Valid, and new to the reviews.** Research item: log the gain from the previous close beside c6. |
| L05 | a fixed 0.65% / 1.30% across fast and slow names | **Valid** (Astra C06). |
| L06, L07 | B's 1-minute EMA9 exit gives back the runner; B's runner holds a slot | **Valid** (Astra C14, C15). |
| L08 | no time stop: MSFT held half the capacity for 301 minutes | **Correct fact.** Research item. |
| L09 | levels from the decision ask: a +0.18% slip turns 2:1 into 1.35:1 | **Arithmetic correct; the slippage is hypothetical.** Friday's fills were 0 to −10 bps, i.e. better than the ask (see the red-team assessment). |
| L11 | sector concentration: 20 semiconductor and AI names in the top 100, NVDA and AMD correlation ~0.92 | **Valid** (Astra C10). The correlation figure is theirs and unverified. |
| W01 | B splits a 1-share position into 0 + 1 shares: Alpaca rejects qty 0 (422), and the second half has no target | **Valid requirement for the Monday engine** (B is not built here). |
| W02 | moving B's stop to entry can race a fast reversal; Alpaca rejects a stop at or above the market (422) | **Valid if the Monday engine uses resting stop orders.** This engine manages exits itself each cycle and places no resting stops. |

## The enhancement roadmap (E1–E7)

| | Proposal | Their simulated PF |
|---|---|---|
| E1 | Stocks-in-play filter: opening volume ≥ 1.8× or gap ≥ +1% | 0.49 → 1.14 |
| E2 | entry window 09:39–11:45; distance cap `(ask − ORH) ≤ max(2.5 × ATR, 1.1% × ORH)`; volatility-adjusted ranking | → 1.35 |
| E3 | QQQ regime gate (no entries below 0.998 × QQQ VWAP with QQQ < −0.30%) and a ban on names more than 2% below yesterday's close | → 1.84 |
| E4 | ATR stops clamped to 0.35–1.15%, TP = 2 × stop, constant-risk sizing (0.14% of equity per trade) | → 2.06 |
| E5 | candle close location ≥ 0.58, and a 45-minute time stop | → 2.10 |
| E6, E7 | account B fix, sector diversification, marketable limits | → 2.36 (details missing: the document ends in E5) |

**None of these is applied.** Each changes a trading rule, and the owner's rule is that rules change only on his approval. The figures come from the reviewer's own simulated market, with regimes chosen by the reviewer (22% strong up, 32% choppy, 18% morning trap, 18% sell-off, 10% news). The simulator was not supplied, so the table cannot be checked. Even if it were, it would show only that the filters fit the simulator.

The right use of E1–E5 is the red-team review's protocol:
1. log each proposed quantity on every scored candidate (the fields are listed in the consolidated report);
2. pre-register the thresholds;
3. test them on recorded SIP data with a holdout.

## What it does not cover

These are in my audit and not in this review:
- a failed status read cancelled the order (finding 4);
- three of the four chain gaps (file truncation, reordering, the pre-unification tail);
- the daily stop filed as a time exit;
- exit records without validity;
- fills logging the planned quantity;
- `flat_by` ignored;
- `report.py` locked to the engine directory.

It also does not test the universe membership against the workbook.
