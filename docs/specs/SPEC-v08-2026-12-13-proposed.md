# Specification v08 (proposed) — the rules for the Monday build and the five-year replay

**Status:** proposed on 13 December 2026, for the owner's approval. Until he approves it, v07 is in force. It changes v07 in two places only, both already decided by the owner on 13 December and listed in §0.0; every other line is v07's, unchanged.

**What it supersedes, once approved:** SPEC v07 of 13 December 2026 (`docs/specs/SPEC-v07-2026-12-13.md`), and through it v06 to v01. Where v08 and v07 differ, v08 governs; the differences are only those in §0.0. Elsewhere this document is v07 word for word, and "v07" in the sections below names the text it carries over.

**What v07 is for:** v06 was written before 13 December's independent audit, the fixes that audit produced, and the owner's rulings of that night. v07 states the rules as they now stand, so that a reader with no knowledge of 13 December can check code against this document without reconstructing the night. Nothing here is a narrative: every section is a rule, and every rule names its source — a finding id (`A2B-nn`), a register row in `docs/CHANGELOG-DECISIONS.md` (`vNNN`), a ruling of the owner's, or a file and line.

**How to read it:**
- A rule not written here does not run. That is §1 and it has not changed.
- "Must" and "does not" are the operative words. A sentence without one is a definition.
- Where a rule was reversed, the reversal is stated as a reversal and the earlier rule is named (§0.3). A reader must never have to find a reversal by diffing history.
- Where a claim cannot be traced to a file, a line, a register row or a ruling, it is not in this document.

---

## 0.0 What v08 changes from v07

| Rule | v07 said | v08 says | Source | Section |
|---|---|---|---|---|
| **Trade prints in the replay (EA-33)** | §11.3: trades are fetched on demand for the fill minute and every minute in which a level may have been crossed | Trade prints are **not** fetched. The tape is quotes only. A stop or target is still triggered by trades, read through the one-minute SIP bar (its high and low are built from trade prints); quotes price the decision, the fill and every exit sold at the bid. What is lost is the order of prints inside one minute, settled by §11.4. A 20-day development sample of trade prints measures the bias, and the report gives it as a number | the owner's decision of 13 Dec 2026, recorded in `docs/OWNER-DECISIONS.md`; external audit finding EA-33 | §11.3, §11.4 |
| **When a replay entry order meets the market (EA-20)** | silent: the replay tested the limit against the ask path from the decision instant | The order meets the quote standing when the broker has it: the decision instant plus an order-arrival delay. Marketable at arrival, it fills at that ask; otherwise it rests until the 10 s lifetime of §6 ends. The delay is **500 ms**, an assumption and not a measurement, until it is measured from live (`sent_ts` → `accepted_ts`). The run is repeated at 0, 250 and 500 ms; 500 ms is the headline, 0 ms is labelled optimistic | the owner's decision of 13 Dec 2026; external audit finding EA-20 | §11.3 |

## 0. What changed since v06, and where it is written

This table is a map, not the body. Each row is stated as a rule in the section it names.

### 0.1 Rules that changed

| Rule | Finding | Section |
|---|---|---|
| V4 takes the calibrated `k`; the live books no longer keep a declared 1.0 | A2B-27, `v165`, `v168` | §8.4 |
| EMA9 does not exist until nine actual closes; a missing minute is not a close | A2B-51, ruling | §4.3, §11.9 |
| The calendar's close wins over the tape's; an exit is priced at the last bar at or before its minute, never the session open | A2B-49, ruling | §11.7 |
| A flatten minute with no bars is still the flatten | A2B-50 | §11.8 |
| An authorized unseal is applied before the day filter, and the holdout is replayed | A2B-53 | §11.5 |
| A one-share B position is held whole under A's rule, in the ledger as in the account | A2B-39, A2B-39b, `v171` | §7.3 |
| Before the target, the original stop closes both B halves | A2B-33 | §7.4 |
| The benchmark takes no slot among the hundred tradable names | A2B-46 | §3.2 |
| The tradeable gate is membership of the locked set, not the rank number | A2B-16 | §3.3 |
| A halted name is no candidate for the books or the shadow book | A2B-28 | §3.6, §8.7 |
| The shadow book opens only inside the entry window | A2B-32 | §8.7 |
| A virtual book's open position keeps its quote subscription | A2B-30 | §2.6 |
| A halted account stops new shadow trades, not the exits of the ones open | A2B-34 | §7.9 |
| B's second half tests the quote's age at its own send | A2B-18 | §6.7 |
| The entry window ends with the minute the order was accepted in | A2B-19 | §6.6 |
| A cancellation noticed after the window joins the missed book | A2B-24 | §9.2 |
| Yesterday's virtual-book exits do not enter today's report | A2B-41 | §12.2 |
| Account divergences reach the state file the report reads | A2B-43 | §12.3 |
| The published page describes the cycle that published it | A2B-40 | §12.4 |
| The confirmation's verdict reaches the exit status, and the record says whether it verified | A2B-13, A2B-13b | §12.5 |
| The acceptance verdict says what this invocation measured | A2B-54 | §13.2 |
| A refusal carries the ET trading day it was judged for, and is cleared by a retry | A2B-06, A2B-06b | §12.6 |
| The status verdict judges the heartbeat's age | A2B-08 | §12.7 |
| The cancel-all row counts what the broker confirmed | A2B-23 | §12.8 |
| A subscribe acknowledgement must confirm authentication | A2B-03 | §2.7 |
| A print for a sealed minute cannot reopen it | A2B-15 | §2.8 |
| A retry clears the previous refusal | A2B-06 | §12.6 |
| The refusal-key scan walks the package | A2B-06b | §13.3 |
| A sparse finished bar is kept; the bucket still forming is not | A2B-09, `v-ATR` rows | §8.3 |
| The restart's bar backfill lands in the live market, or says it did not | A2B-02 | §2.9 |
| The engine publishes a heartbeat when it starts | A2B-05 | §12.7 |
| The prior session's bars load on a normal day, not only on a restart | A2B-25 | §8.3 |
| A stream that never delivered a first message raises an alert | A2B-04 | §2.7 |

### 0.2 Rules that did not change but are now enforced by a test they did not have

| Rule | Test |
|---|---|
| A daily stop whose liquidation fails is retried, not believed finished (A2B-22) | `tests/test_monday_a2b22_daily_stop_retries.py` |
| The account snapshot and the report cover one history (A2B-42) | `tests/test_monday_a2b42_state_and_report_cover_one_history.py` |
| The report reads the decision latency off the row the engine writes it on (A2B-44) | `tests/test_monday_a2b44_report_reads_latency_from_entry_decision.py` |
| A stream that never delivered a first message raises an alert (A2B-04) | `tests/test_monday_a2b04_feed_never_arrived.py` |

### 0.3 Reversals, stated as reversals

| Was | Is | Why |
|---|---|---|
| V4 keeps its declared `atr_mult` of 1.0. Asserted by EA-29 at `c8c4b74` and signed off at batch 14. | V4 takes the calibrated `k`, the same one V2 takes. | SPEC v06 line 281 defines V4 as "all changes together: V1 + V2 + V3", and line 279 defines V2's change as the stop width `k × ATR(14)`. V4 therefore inherits it. The old test was rewritten to the new property, not deleted (`2c990ab`, `v165`, `v168`). |
| A session whose bars stop early closes where they stop, with its own test. | The calendar's close wins; the tape cannot move it. | §11.1: a missing later bar cannot change a decision on an identical earlier prefix. The rule contradicted the spec in force, and the spec wins (`9d2e9e95`, A2B-49). |

No other rule in v06 was reversed on 13 December. Where a fix narrowed a rule rather than reversing it, the limit is written in the section and in §15.

---

## 1. Authority and general rules

- **Authority:** this document is the single reference. A rule not written here does not run.
- **Account:** paper only. No live keys anywhere.
- **Duration:** 10–20 SIP sessions before any judgement on the strategy or any decision about real money.
- **The +10% target:** a measure of the experiment, not a reason to add risk. A day with no trades is acceptable.
- **Code freeze:** 09:25–16:05 ET. An in-session change is for emergencies only, made after telling the owner, and logged with the time and the fingerprint before and after.
- **Numbers:** every number comes from the log or the account state, with its timestamp. An assumed number is labelled as one.
- **The owner decides what the spec does not settle.** Where the specification is silent and a choice moves a number, the owner rules and the ruling is recorded in `docs/CHANGELOG-DECISIONS.md` with its date and its reason. A builder's inference is not a ruling.

## 2. Data and infrastructure

### 2.1 The feed
- **Data:** everything on SIP (Algo Trader Plus), through one engine on one stream connection, with two account states. The subscription is tied to the owner, so paper keys read SIP.
- **The benchmark is subscribed with the stocks.** The live trade request must carry QQQ beside the 190 stocks, because condition 6 needs QQQ's gain from the same completed candle (A2B-01). A stock feed that works and a benchmark that is absent produces a full day of refused entries, and the refusal must say which condition failed.
- **The subscribe acknowledgement is checked.** Both the greeting and the subscribe ack are examined: an error frame at either point sets the refusal, records its message, emits `stream_auth_refused` and raises. A connected socket that will never deliver a quote is a refusal, not a session (A2B-03).
- **A stream that never delivered a first message raises an alert** rather than returning null (A2B-04).

### 2.2 The server
- An independent VPS in the owner's name, with a systemd service, a single-instance lock and a watchdog alert.

### 2.3 Bars
- **Bars are indexed by their own minute.** Bars are never numbered by their position in a list. A missing minute means no trade in that minute for that name, and it shifts nothing else.
- **A print for a sealed minute cannot reopen it.** The minutes whose candle has been written are recorded; a late print for one of them is dropped and counted in `late_prints_after_seal`, never used to start a second bucket (A2B-15).
- **A finished sparse bar is a real bar and is kept; the bucket still forming at the decision moment is excluded.** The five-minute aggregation, the ATR window and the calibration window all use this one implementation (A2B-09; the register's 12 December rows in section B record the five-minute ATR rule and its tests).

### 2.4 VWAP
- Cumulative from 09:30 to the candle being judged: Σ(vw × v) / Σv over that session's regular-hours bars. The snapshot's `dailyBar` is not used.

### 2.5 Split adjustment
- Every value taken from a session before a split is restated in today's units: volume × ratio, price ÷ ratio. This applies to the condition-5 baseline, to V2's and V4's ATR and to any other look-back.
- **Live:** the baseline is fetched split-adjusted (`adjustment=split`).
- **Replay:** the bars are pulled raw; day *D* is adjusted only by splits effective on or before *D*. Pre-adjusted history would carry splits that happen after *D*, and that is look-ahead.
- Every split applied is logged with the name, the ratio and the effective date.

### 2.6 Quotes on demand
- Bars and trades are subscribed for all 190 names; quotes only for names where conditions 1–6 hold, **or where a position or an order is open, including a virtual book's position and a shadow-book trade**. A book's position is a position: it is marked and exited on the same quotes (A2B-30).
- A name's first quote comes from a REST snapshot, timed as a stage (§6.9).

### 2.7 Session calendar
- The store carries `session-overrides.json`, the flat map `{day: last session bar index}`: 389 for a 16:00 close, 209 for a 13:00 close.
- A day the map does not name is a 16:00 session, and the report says how many such days there were.
- **A real run of more than five sessions refuses to start without the calendar.** Without it every half day flattens on post-close prints, and nothing in the bars distinguishes those days from normal ones.
- The file is generated, not hand-written: `tools/make_session_overrides.py` classifies every day in `days.json` from the exchange's rules, refuses a session it cannot classify, and cross-checks against `session-calendar-detail.json` when that file is present.

### 2.8 The store
- **1,255 sessions** in the calendar, **1,245 at index 389 and 10 at 209** (the ten early closes), cross-checked with no disagreements.
- **1,254 days carry tape.** 2021-12-13 has no tape and no reads to miss.
- **The holdout begins 2025-12-12 and covers 251 sessions.**
- Every name-day that could not be evaluated is written to `data_gap` with the name, the minute and the reason.

### 2.9 Restarts
- A process that starts after the open recovers, before its first cycle: today's bars (so VWAP and EMA9 do not start at the restart), the previous session's tail (so the ATR measures the series the calibration measures) and the stored calibration.
- **The bar backfill lands in the live market or records that it did not.** A market that cannot take the bars is a recorded failure (`bars_backfill_failed`, `market_cannot_load`, `names: 0, bars: 0`), never a success the market does not hold (A2B-02).
- **The prior session's bars load on every day, not only on a restart** (A2B-25).
- The engine publishes a heartbeat when it starts, not only when a cycle ends (A2B-05).

## 3. Universe

### 3.1 The pool and the hundred
- **The pool:** the 190 names approved at 17:36 ET on 11 Dec. All 190 are scored; the top 100 by 20-session average traded value are tradable.
- **The full 20 sessions:** the ranking and condition 5 both need all 20 prior sessions. A name with fewer is not ranked and does not qualify.

### 3.2 The benchmark takes no slot
- **QQQ is never one of the hundred.** It is ranked in `values` so the report can say where it stood, but it is excluded from `ranked` before the cut (A2B-46).
- §3.1's hundred is a hundred **stocks**. A day with 99 stocks and QQQ in the set is a defect, not a 100-name day.

### 3.3 Tradeable means membership, not rank
- A name is tradeable when it is in the lock's own `tradeable` list. Every gate asks that question through one function.
- The rank number is a fallback only where no universe has been locked (a unit test driving the entry path, or a process before pre-open).
- A name the lock excluded is not a candidate at any rank, however short the day is of 100 qualified names (A2B-16).

### 3.4 The shadow book
- Ranks 101–190 go to the shadow book. Its virtual entries use the decision quote of §4 and the levels and exits of §6–§7.

### 3.5 The hash
- The pool's hash is logged before 09:25 ET.

### 3.6 Halts
- A halted name is refused for the accounts, **and is no candidate for the virtual books or the shadow book**. All three paths ask one question of one source, the stream's `statuses` channel (A2B-28).
- A resume lifts it.

## 4. Entry: the seven conditions

### 4.1 Windows
- **Observation:** 09:30–09:35 ET.
- **The opening range:** the high and low of the 09:30–09:34 candles, and nothing else. A name with no candle in that window has no range: condition 1 cannot hold, it does not trade that day, and it is written to `data_gap`.
- **Entry window:** 09:39–15:30 ET **inclusive**. A decision at 15:30 is inside; nothing after it is.

### 4.2 The seven conditions
All seven on the same completed 1-minute candle:

| # | Condition | Judged on |
|---|---|---|
| 1 | close > ORH, **and** the ask > ORH | the candle's close; the ask on the decision quote |
| 2 | close > session VWAP (§2.4) | the candle's close |
| 3 | close > EMA9 of 1-minute closes (§4.3) | the candle's close |
| 4 | a green candle (close > open) | the candle |
| 5 | volume ≥ 1.5 × the same minute's average over the 20 prior sessions on SIP, split-adjusted; all 20 required | the candle |
| 6 | the stock's gain from its open > QQQ's gain from its open | both at that same candle's close |
| 7 | NBBO spread ≤ 0.30% of the mid | the decision quote |

Conditions 1 (its ask part) and 7 are execution conditions and sit on the quote the order will use. The rest sit on the candle, so the signal can be reproduced from the log.

### 4.3 EMA9 waits for nine actual closes
- **EMA9 does not exist until nine actual closes have completed.** Until then condition 3 does not pass and the name is not ready.
- **A missing minute is not a close.** A minute with no bar does not count toward the warm-up.
- **From the ninth close on, live and the replay must evaluate condition 3 identically**, from the same closes, with no divergence in the value they compute.
- **This is the owner's ruling of 13 December 2026, and it is his reasoning:** the replay exists to answer one question — with the data available at the moment of the decision, could live have entered? Here the answer is no. An EMA from eight closes is arithmetically possible with a seed value, but the specification did not settle the warm-up, and waiting for nine closes is live's current behaviour. There is no stated strategic reason that would justify bringing the first entry opportunity forward (A2B-51, `0ce993e2`).
- The rule is fixed before the five-year run and is not to be reopened as an accident.

### 4.4 The decision quote
- It is the last quote at or before the decision time.
- Decision time = the candle's close + the measured latency from that close to the order being sent (§6.9, stage times).
- Until that latency is measured live it is a declared **2 s**, and the report prints which figure it used.
- The 5 s quote-age guard (§5) applies to this quote.

### 4.5 Priority and re-entry
- **Priority:** the strongest against QQQ takes the slot. The rest are logged as passed over.
- **Re-entry:** 30-minute cooldown after any exit, including a breakeven runner exit. No re-entry that day after the original −0.65% stop. A runner stopped at its entry price is classed **breakeven**, not a stop, and does not ban.

## 5. Guards: refusals outside the seven conditions

| Guard | Refuses | Threshold |
|---|---|---|
| Stale candle | scoring a name whose last completed candle closed more than X ago | **X = 180 s** |
| Halted / untradable | scoring a name reported halted (`statuses` channel) or not in the locked tradeable set | until a resume message |
| No quote | an entry when the bid or ask is missing or zero | — |
| Crossed quote | an entry, or an exit mark, on bid > ask | — |
| Stale quote | **each submission** on a quote older than Y, measured from its exchange timestamp to the moment that order is sent | **Y = 5 s** |
| Deployment cap | an order that would take total deployment (positions at market + working buys) above 40% of equity | 40% |
| Working buy holds a slot | a third position while a buy is still working | 2 slots |

**Execution guards:**
- A failed order-status read keeps the order pending.
- Every engine exit, and the daily stop, cancels working orders and confirms the cancel first.
- The cooldown starts on every recorded exit, from the broker's `filled_at`.
- The no-re-entry ban is written when the original stop executes.
- An order whose cancel was received but whose status is `filled` is recorded as an execution, not as a cancel.
- **The cancel-all row counts what the broker confirmed**: `canceled` for each order whose answer says canceled, cancelled, rejected or expired; `filled` for each that turned out to be a fill; `requested` for the size of the selection. A row that prints `canceled: 0` on a cycle that cancelled everything is a false record of the cycle boundary (A2B-23).

## 6. Entry orders

### 6.1 The order
A **limit order**. Market orders remain only for the engine's own exits.

### 6.2 The limit price
The decision ask plus the larger of 1¢ and 2 bps, capped at 3 bps, with tick rounding:
```
offset = min( max(0.01, 0.0002 × ask), 0.0003 × ask )
limit  = ceil_to_cent(ask + offset)
```
- Below $33.33 the one-cent tick wins and the offset is exactly 1¢.
- Every entry records its effective offset in cents, in bps of the ask, and as a fraction of R.
- The daily and weekly reports give the count and share of entries below $33.33 and their mean offset in bps beside the entries above.
- A widened offset (§9) steps in whole cents below $33.33: 1¢ → 2¢.

### 6.3 Lifetime
- At most **10 s, counted from the broker's acceptance**, and never past the end of its own minute.
- The time spent fetching the snapshot is not deducted. A slow snapshot is caught by the 5 s quote guard.

### 6.4 The levels
- stop = fill × (1 − 0.0065); target = fill × (1 + 0.0130).
- The fill is the price actually paid; for a partial fill, the average fill.
- Both are rounded to the cent by **one shared function**, half-up. Live and replay call the same function; Python's `round` is not used.
- R = (fill − stop) × shares, computed from the rounded stop.

### 6.5 How the levels reach the broker
1. The limit buy is sent as a **bracket**, with its legs computed from the decision ask, so a stop exists at the broker from the moment of the fill.
2. When the fill is known, both legs are **replaced** with the fill's levels.
3. The time from fill to replace-accepted is logged as a stage.
4. If a replace is rejected: the ask-based legs stay; the rejection is logged with the stop, bid, ask and last trade; the engine retries once; if the retry also fails the position keeps the ask-based legs and the trade is flagged in the report.

### 6.6 The window ends with the accepted minute
- The lifetime's end is measured on the clock the window starts on: `60 − (acceptance instant mod 60)`, fractional seconds included.
- A window computed from the cycle clock instead of the acceptance clock can run past the end of the minute the order belongs to, and the watcher's own clamp does not save it (A2B-19).

### 6.7 Each submission tests the quote's age
- The age is tested at the top of `enter`, before the first POST, **and again immediately before the second half is posted**.
- A second half whose quote aged past the limit is not sent: it is logged as `second_half_refused_stale_at_send` with the age, the limit and the first half's order id, and the first half keeps the bracket it was accepted with (A2B-18).

### 6.8 Partial fills and costs
- **Partial fill:** at the end of the lifetime the remainder is cancelled. The filled quantity keeps its levels from the average fill, sent as an OCO for that quantity.
- **Costs on every execution, entry and exit, in every book and in the replay:** commission $0.005 a share and slippage 0.02% of the execution's notional, as a cost line. Slippage never moves the execution price and a limit never fills above its limit. The actual slippage against the NBBO is logged beside the modelled figure.

### 6.9 Recorded on every order
The send and cancel time; the limit and the ask at send; the highest and lowest ask while the order rests; the number of quote updates; the last trade beside the ask at each end; for a cancelled order, whether and when the ask returned to the limit within 60 s; and the stage times: candle close → snapshot returned → order sent → order accepted → fill → legs replaced.

## 7. Accounts A and B (real)

Two paper accounts, $100,000 each, the same engine, the same signals and the same entry timing. **The only difference is the exit.**

### 7.1 A
The whole position exits at the target or the stop.

### 7.2 B
- The entry is split in two; an odd share goes to the second half.
- The first half exits at the target.
- After the target, the second half's stop moves to the entry (the fill).
- The second half then exits on the first of: that stop; a completed 1-minute candle closing below EMA9; a completed candle closing below VWAP; the 15:50 flatten.
- Candle exits are judged on a candle within the 180 s freshness guard, never on a tick.

### 7.3 A one-share position is held whole
- **A 1-share B position is held whole, exits under A's rule, and is logged.** The order path posts a whole bracket and records `split: whole_single_share` with the rule written out.
- **The ledger must agree.** A position of fewer than two shares registers as one lot: the original stop, the target, no breakeven and no candle exits. The split for two shares or more is unchanged (A2B-39).
- Three implementations of this rule exist — the account's order path, the paired ledger and the replay's book — and they must agree. On 13 December the ledger was the one that disagreed, and it was the one that writes the published record (`v171`).
- **On a half day the money does not differ and the record does.** The old split left a zero-share first half open at the flatten, so the day wrote two exits for one share. A reader counting exits or shares exited from such a day gets a two-share position that never existed (A2B-39b).
- **A one-share position on an early-close day carries to the session end and is asserted**, so the exclusion of the candle exits is covered where it matters most.

### 7.4 Before the target, the original stop covers the whole position
- When a print reaches the original stop before the first half has reached its target, **both halves exit**: same price, same minute, same quote-defect flag, same fill source. One stop, one sale.
- Once the first half is out at its target, the runner's stop is breakeven and only the second half can be closed there (A2B-33).
- A stop rejected with HTTP 422 triggers an immediate engine sell, logged with the stop, bid, ask and last trade.

### 7.5 Divergence
When B holds a second half and A is empty, A can take a signal that B cannot. Each case is logged with the stock and the time, **and the divergence must reach the state file the report reads**; a projection that drops the key publishes zero on exactly the days the comparison exists to show (A2B-43).

### 7.6 Triggers
- A stop triggers when a **trade** prints at or below it.
- A target triggers only when a trade prints **at least 1¢ above** it.
- A bid or ask on its own triggers nothing.
- This holds for the brackets, B's runner, the shadow book, the virtual books and the replay.

### 7.7 Fill prices
- **Stop:** a stop becomes a market order when touched, so it fills at the bid at that moment, at the level or worse. With no quote it fills at the level. If the bar opens below the stop, it fills at the open.
- **Target:** a resting limit sell, so it fills **at the target price**.

### 7.8 An exit inside the fill minute
It is allowed, on prices after the moment of the fill only. With trade prints the sequence is exact. With only a candle, if it cannot be told whether the low came before or after the fill, the minute counts as a stop and is counted among the ambiguous minutes.

### 7.9 Engine exits
- B's runner, the daily stop and the flatten: cancel the brackets, confirm the cancel, then sell the quantity actually held; the quote must be valid (spread ≤ 0.30%, not crossed, not stale), otherwise the exit is marked against the last trade and the refused quote is logged in `quotes.jsonl`.
- **A halt on the account the shadow book reads stops new shadow entries and nothing else.** Open shadow trades are marked and take their protection exits whatever the account's state, the flatten included (A2B-34).
- **A daily stop whose liquidation fails is retried, not believed finished** (A2B-22).

### 7.10 The daily stop
- **Trigger:** each account's equity falls **2% below that account's equity at the session's open**. $98,000 is that rule at a $100,000 open, not a second rule.
- **What happens:** the account liquidates at the first valid bid, with the 0.02% cost line on top; it takes no new entries for the rest of the session; the other account carries on.

### 7.11 The flatten
- At the bar **whose close is 15:50**, cancel everything, confirm the cancel, and close every position in both accounts.
- At 15:52, confirm zero positions and zero orders; otherwise send an alert.
- On a half day the flatten follows the calendar's close, ten minutes before it, and the record says the session's own time rather than "15:50".

### 7.12 Quote defect
A quote is defective when it is missing, crossed, stale (older than 5 s) or wider than 0.30%.

| Exit | With a defective quote |
|---|---|
| A stop or a target (a leg at the broker) | **The engine sends nothing.** The leg triggers on a trade print. In the replay and the books, with no valid quote, a stop fills at the level, or at the open on a gap, never at "the last valid bid" |
| A position with **no** leg at the broker | the engine's own check of the level stays active and acts on a trade print |
| B's candle exits | the engine waits for a valid quote, for at most **3 completed candles** or until the flatten, whichever comes first; then sells at market and classes the exit `quote_defect`. The runner's stop at its entry stays live at the broker during the wait. The wait is logged in `quotes.jsonl` |
| The daily stop and the flatten | **never wait.** No position may stay overnight |

In every report, each `quote_defect` exit and each halt sits on its own line, with its count and its result, and is not merged into the averages.

**Exit classes in every report:** real target; real stop; breakeven runner; B second-half exit with its reason; time exit at the flatten; daily stop; quote defect.

## 8. Virtual books

### 8.1 The books
| Book | Definition |
|---|---|
| **V0** | the approved rules exactly (§4–§6), A exits |
| **V1** | V0 + stocks in play: only the top 20 names by relative volume at 09:35 (first-5-minute volume ÷ mean of the same window over the prior 14 sessions) |
| **V2** | V0 with stop = k × ATR(14) on 5-minute bars; target +1.30% and size 20% as in V0 |
| **V3** | V0 with no target: hold to 15:50 with the same stop |
| **V4** | all changes together: V1 + V2 + V3 |
| **V5** | V0 at a 5 bps entry offset, capped at 6 bps |
| **V6a** | no target. Once a trade prints ≥ entry × 1.013, the floor is `max(entry × 1.013, entry + 0.60 × (HWM − entry))`. The floor only moves up. Flat at 15:50 |
| **V6b** | the same as V6a with the first floor at **entry × 1.0065** |

Each book runs its own slots, cash, cooldown and stop ban, as a whole account. **The real accounts are compared with V0 only.**

### 8.2 Execution model, the same for every book
| Event | Model |
|---|---|
| Decision | the decision quote of §4 |
| Entry | the limit rule of §6 against the recorded ask path (V0–V4, V6a, V6b at the §6 offset; V5 at 5 bps, cap 6 bps) |
| Levels | from the modelled fill, rounded by the shared half-up function |
| Stop | triggers when a **trade** ≤ stop; fills at the bid at that moment, at the level when there is no quote, at the open on a gap |
| Target | triggers when a trade ≥ target + 1¢; fills **at the target** |
| Floor or trail (V6) | triggers when a trade ≤ the current floor; fills at the bid |
| Flatten | at the bar whose close is the session's flatten minute, at the bid |
| Daily stop | 2% below the book's equity at the session's open; liquidates at the first valid bid |
| Costs | commission $0.005 a share and 0.02% slippage as a cost line, on every execution |

### 8.3 The ATR that multiplies k
- The ATR is the **completed five-minute ATR(14)**: the 14 most recent completed five-minute bars, spanning the previous session where needed, split-adjusted.
- The bucket still forming at the decision moment is excluded; a finished sparse bucket is kept.
- The one-minute ATR is kept beside it as a reading and is never the number a stop is built from.
- `sig["atr14"]` carries the five-minute value; `atr_1min` carries the reading.

### 8.4 k, and V4 takes it
- k is set before 09:30 each day so that the **median** of k × ATR% across the 100 tradable names, measured at the previous session's close, equals 0.65%. k is logged every day.
- **V2 and V4 both take k.** SPEC v06 line 281 defines V4 as "all changes together: V1 + V2 + V3" and line 279 defines V2's change as the stop width k × ATR(14); V4 therefore inherits it (A2B-27).
- Both books declare `atr_mult: null` in `monday/config.json`; the calibration supplies the value.
- **A book with `stop: "atr"` and no multiplier takes no entries.** It logs `book_parameter_missing` and returns before the entry loop until the calibration produces k. A null multiplier never means 1.0 (A2B-27, `v168`).
- **A residual, recorded and not fixed:** `_stop_for` still defaults to 1.0 when `atr_mult` is absent. It is unreachable through the entry path and reachable by any other caller.

### 8.5 The candidate list
- A book is offered names that are ready, in the locked tradeable set, **not halted**, and inside the entry window.
- The virtual books' candidates and the shadow book's candidates are built by the same rules from the same sources (A2B-28, A2B-32).

### 8.6 Reporting
- **Every book is reported in R as well as in dollars.** R is a trade's result divided by the risk it was entered with (entry minus stop, times shares).
- Each book's report also shows the mean dollars at risk per trade.
- After-the-fact filters (chase cap, prior close, entry window, QQQ gate, candle quality, time stop) are computed from V0's log and promoted to a whole book before they are trusted. Every book is declared before the first session; every result is published.
- **A day's book totals cover that day.** A reused home keeps its log directory, so the report keeps only the rows of the session it reports; rows written before the date was recorded carry none and are kept, because a log that cannot say which day it belongs to cannot be filtered honestly (A2B-41).

### 8.7 V6 promotion
If a V6 book is ever promoted to a real account: the floor sits at Alpaca as a resting stop, so it survives an engine crash; the engine recomputes the floor on each new HWM and replaces that stop; a replacement rejected with 422 triggers an immediate sell. None of this is built until the promotion is approved.

## 9. The missed book

### 9.1 Tracking
- **Opening:** a cancelled entry opens a missed position at the **first ask after the cancel**.
- **Tracking:** it follows A's and B's exits, measured in % of notional. The result of the trade that took the slot is netted against it.
- **Split by mechanism:** the **returned group** (the ask came back to the limit within 60 s) and the **ran group** (it did not).

### 9.2 A miss noticed after the window is still a miss
- The drain of cancelled-unfilled entries runs in the cycle, after the entry path returns, **whatever it returned**.
- A pending order cancelled after the entry window closed joins the missed book and gets its §9 row. A miss is a fact about the day whether or not the engine was still allowed to enter when it was noticed (A2B-24).

### 9.3 The decision rule
After 10 sessions each group is judged on its own, and each group moves only its own lever:

| Group | Lever | Rule |
|---|---|---|
| ran | the **offset** | one step (to V5's 5 bps / 6 bps cap) only if the group's mean % return beats the filled set's by more than 1 SE, with ≥ 20 trades |
| returned | the **window** | one step, 10 s → **20 s**, under the same test. **20 s is the last step** |

A 1-SE one-sided test fires by chance about 16% of the time, and with two groups about 30% for at least one. That is accepted because each step is single and reversible. V5 confirms an offset change as a whole portfolio before it goes live.

## 10. Latency

- **Recorded:** exchange timestamp against receipt time, for every stream message, reduced to p50, p95 and max per minute.
- **Untrustworthy minute:** p95 above **500 ms**. A 10-second window measured in such a minute is marked untrustworthy.
- **Which minutes decide:** only minutes inside the real entry window.
- **In the daily report:** the number of untrustworthy minutes; every window measurement that fell in one, listed apart; the stage times of §6.9.
- **The 07:00 ET start** is a connectivity and clock check only. Its figures are logged and decide nothing.
- **The declared 2 s (§4.4)** is replaced by the measured median from candle close to order sent once a full session has been measured. The report states which it used.

## 11. The blind historical replay

**What the owner asked for, in his words (12 Dec):** day by day over five years, candle by candle, with exposure only to the agreed entry time, as if run blind.

### 11.1 The information rule
At minute *t* of day *D*, the engine may read only:
- **today:** 1-minute bars that closed at or before *t*; quotes and trades with a timestamp ≤ *t*;
- **the past:** complete sessions strictly before *D*;
- **the universe ranking and the volume baseline:** the 20 sessions before *D* only;
- **corporate actions:** only those effective on or before *D*. Intraday prices are raw.

It may never read: any bar after *t*, today's high, low or close, any later day, any result, or any statistic computed over the whole period.

**A missing later bar cannot change a decision on an identical earlier prefix.** Removing bars after a decision must leave the decision, its exit and its price unchanged.

### 11.2 How the rule is enforced in code
1. **One gate:** the replay reads data only through a gate object that holds the clock and refuses any request beyond it (`LookaheadError`).
2. **The future-perturbation test:** for sampled days and minutes *T*, every bar after *T* is replaced with noise; every decision at or before *T* must come out identical.
3. **The history-perturbation test:** changing day *D*'s bars, or any later day's, must not change the universe ranking or the volume baseline used on day *D*.

### 11.3 Data
- **Bars:** 1-minute SIP bars, raw, for the 190 names and QQQ, five years, indexed by their own minute, split-adjusted only by splits effective on or before the replayed day.
- **Quotes:** fetched on demand, for the minutes where conditions 1–6 already hold and for open positions. Which minutes to fetch is decided from data ≤ *t*, and only quotes ≤ *t* are used.
- **Trades (v08, EA-33):** not fetched. The tape is quotes only. A stop or target triggers on a trade print, and the replay reads the print through the one-minute SIP bar: a stop when the bar's low is at or below it, a target when the bar's high is at least 1¢ above it. What the bar cannot give is the order of prints inside the minute; §11.4 settles it.
- **The 20-day trades sample (v08, EA-33):** trade prints are fetched for 20 development-window sessions only, never a holdout session, for the minutes where a level was crossed. The report states, from them: how many stop and how many target triggers in the sample had no print at or through the level in that minute; how many ambiguous minutes the prints settle the other way; and the difference that makes to the result in dollars.
- **Order arrival (v08, EA-20):** an entry order meets the quote standing at the decision instant plus the order-arrival delay (500 ms, an assumption until measured from live). Marketable then, it fills at that ask; otherwise it rests until its 10 s lifetime ends. The run is repeated at 0, 250 and 500 ms, and the report sets them side by side with 500 ms as the headline.
- **The same definitions as live:** the opening range, the conditions on the candle's close, cumulative VWAP, the decision quote with the declared latency, the shared rounding, the costs on both sides and the fill prices. The replay and the live engine call the same functions wherever both have the data.

### 11.4 Ambiguous minutes
Inside one minute the path is unknown: the tape holds no trade prints (§11.3, v08). If a bar spans both the stop and the target, **the stop is assumed to have come first**, unless the bar's open already settles the order. The same holds in the fill minute. The 20-day trades sample of §11.3 measures what this costs.
- The summary of every historical report states how many trades had an ambiguous minute and their share of all trades.
- Beside the official result it shows the result if those trades had hit the target first; the gap is the known size of the replay's bias toward loss.
- Survivor bias (today's Sharia membership) is stated at the top of every historical report.

### 11.5 The holdout
- **Development window:** the first four years. **Holdout:** the last 12 months (251 sessions from 2025-12-12), sealed.
- **Unsealing:** the gate refuses holdout days unless an unseal token equals the sha256 of the frozen rules file. Its hash is recorded before the holdout is opened, and it is opened once.
- **An authorized unseal is applied before the day filter, and the filter is skipped while the seal is open.** The invocation that unseals must replay the holdout, and so must every invocation after it, because the filter reads the seal's own record and not merely the presence of a boundary (A2B-53).
- No parameter is tuned after unsealing. A failed holdout is a result and is published as a failure. "The last year was a different market" may be written down as a hypothesis; it does not overturn the result and does not justify changing a number and testing again on the same data.

### 11.6 The close, the flatten and the exit price
- **When the calendar names the day, the close is the calendar's**, whatever the tape holds. A tape that stops early cannot pull the close or the flatten earlier (A2B-49).
- The tape's last bar is the fallback only for a day the calendar does not name.
- **The flatten is ten minutes before the close**, and the entry deadline is twenty minutes before it.
- **The flatten minute is never skipped, even when it has no bars.** A forced exit is required; a minute with no bars is not a reason to leave a position open with no exit and no P&L (A2B-50).
- **An exit is priced at the last bar at or before its own minute.** It is never priced at the session open, which is a price that did not trade then, and never at the earlier close of a tape that stopped short.
- **A position with nothing at or before its exit minute is left unpriced and recorded as unresolved.** It is not given an invented price. The same price rule applies at the daily-stop exit and at the flatten (A2B-49).
- **The unresolved count must reach the report and the index.** A counter written into a result object that nothing reads is a fix that looks like it reports something and does not (`v171`, and the sweep ordered on 13 December).

### 11.7 Which dates a run consumes
- The day list comes from the store's `days.json`. `--day`, `--days`, `--start` and `--limit` select from it.
- The holdout filter is applied to that list, after the unseal (§11.5).
- A day in the calendar with no tape is not in the run and is not counted as a missed read.

### 11.8 EMA9 in the replay
§4.3 applies to the replay without exception: nine actual closes before EMA9 exists, a missing minute is not a close, and from the ninth close on the replay and live must agree. Three replay fixtures that had assumed an EMA at the third close were corrected to properties the ruling keeps, not loosened (A2B-51, A2B-51b).

### 11.9 How the five-year result is reported
- **The primary figure: every day starts from $100,000.** Each day's result is independent of the days before it, so days are comparable and the statistics are valid. The strategy is judged on this figure.
- **Beside it, the compounded curve:** $100,000 on the first day, each later day trading the equity the previous day ended with, with the deepest drawdown on the way. Nothing is judged on it alone.
- **Beside both, R:** per trade, per book; the mean dollars at risk per trade; the costs as their own line.
- **Per book and per account:** return before and after costs; trades, win rate, mean win and loss in R and in dollars; max drawdown; the exit classes of §7.12; QQQ over the same days, as the full return and the return on the actual deployment. The full return is the last close over the first open, overnight gaps included.
- **Development window and holdout are reported separately, never pooled.**

### 11.10 The random-entry test
**The question:** do the entry conditions add anything over chance?

**Where:** the development window only, after the V0 run, on the same data, with the same code paths. The holdout is never used for it.

**Two variants, 200 runs each:**

| Variant | Kept from V0 | Randomised |
|---|---|---|
| **R-time** | every V0 trade's name and day | the entry minute: uniform over that day's entry-window minutes in which the name passes the §5 guards. Conditions 1–6 are not required. A minute that collides with a full slot, a cooldown or a ban is redrawn; if none remains, the trade is skipped and counted |
| **R-name** | every V0 trading day and the number of V0 entries that day | the names, drawn uniformly from that day's 100 tradable names that pass the guards, and the minutes as in R-time |

**Seeds:** 1 to 200 for each variant, numpy's default generator (PCG64), each seed logged.

**Metric:** the mean R per trade after costs, with the mean daily dollars on the $100,000-per-day basis beside it.

**Decision rule (fixed before the first run):**

| V0's mean R against the random runs | Reading |
|---|---|
| above the 95th percentile of **R-time** and of **R-name** | the signal adds value, both in when it enters and in where |
| above the 95th percentile of R-name, but not of R-time | the value lies in which name-days the conditions pick, not in the minute of entry |
| not above the 95th percentile of R-name | no evidence that the conditions add anything over random entries with the same exits |

**Reported:** V0's percentile in each distribution; each distribution's median, 5th and 95th percentiles; the number of skipped random trades; the seeds. The result is published whatever it is.

## 12. The session record, the report and the page

### 12.1 One cycle, one picture
The state file, the heartbeat and the published page must describe the same cycle. State is saved before the payload is built, so a page can never describe the previous cycle while the heartbeat describes this one (A2B-40).

### 12.2 A day's report covers that day
See §8.6: book exits carry their session date and the report keeps only its own day's rows (A2B-41). The account snapshot and the report must cover one history (A2B-42).

### 12.3 Divergences survive the save
A divergence recorded in memory must reach the state file the report reads (A2B-43). A projection that silently drops the key publishes zero on exactly the days the comparison exists to show.

### 12.4 The confirmation's verdict reaches the exit status
- The `confirm` command returns **3** when the record's kind is `close_confirmation_failed`.
- The session loop sets `confirmed` from that kind, not from having run, and writes the kind and the true value into the session-end record.
- `main` returns 3 for a session that ran and did not verify; 0 means the day verified; 2 means the session was refused.
- The record is tested for what it says about verification, driven end to end through the session loop, with the real checker and not a stub (A2B-13, A2B-13b).

### 12.5 A refusal carries its day
- `state["session_refused"]` is never written alone: `session_refused_day` is written with it, by one function, and that function is the only place either key is assigned.
- The day is the ET trading date the calendar judged.
- The outer watchdog goes OFF only when the reason is present **and** its day is today in ET; when the day is old or missing it alerts rather than going quiet.
- **A retry clears the previous refusal**: the pre-open clears the loaded reason before its own attempt, and records that it did (`refusal_cleared`, `session_refusal_cleared`) (A2B-06, A2B-06b).

### 12.6 The status verdict judges the heartbeat's age
`monday.watchdog state` uses the same `heartbeat_stale_sec` limit as the check and makes the same allowance: once today's session has ended the process is expected to stop writing. A quiet heartbeat behind a unit that still answers `active` is not `ok` (A2B-08).

### 12.7 The acceptance verdict says what it measured
- An unmatched selector is a usage error: it prints the unknown and the known ids, writes nothing, and returns 2.
- Every run records `selection` {only, ran, of_total, complete, not_run_here}.
- A subset run's verdict is "partial: N of M items ran in this invocation", never the full pass.
- A full run says "all automated checks pass" only when every item has a result (A2B-54).

## 13. Acceptance: what must pass before the first session

### 13.1 The gate
1. The 20 replay scenarios of this repository, ported to the new engine.
2. The whole-day simulation invariants: slots, window, sizing, deployment, cooldown, ban, 7/7, flat, daily stop, chain, P&L, no blind buy. v06 cited these as `tests/test_day_simulation.py`; **that file is not in the tree** - it is absent at every head checked on 13 December, on `main`, on the code branch and on the fixes' branch - so the invariants are named here and the citation is not repeated.
3. The blind-replay contract: `tests/contract/` run against the replay function.
4. The Monday-path scenarios of v06 §13.4, each still in force: a limit entry cancelled at 10 s; a partial fill at 10 s followed by the OCO; a full fill with the bracket posted from the ask and both legs replaced, the replace time logged; a replace rejected with the ask-based legs kept; the missed book opening at the first ask after the cancel; B with odd and 1-share quantities; a stop rejected with 422; the V6a and V6b floor arithmetic; the daily stop at 2% below an opening equity that is not $100,000; the 15:52 zero check; a stream drop of more than 2 minutes; a halt and resume from `statuses`; a name under $33.33; the stage times; a quote subscribed when conditions 1–6 first hold and dropped when they no longer hold and nothing is open.
5. The rules of 12 December, each with a scenario (v06 §13.5), still in force.
6. The random-entry test (§11.10).
7. The quote-defect scenarios (v06 §13.7), still in force.
8. The replay report's contents (§11.9).

### 13.2 Rules added on 13 December, each with a test
- V4 takes the calibrated k; a book with no k takes no entries (`tests/test_monday_a2b27_v4_takes_the_calibrated_k.py`).
- EMA9 waits for nine actual closes (`tests/test_replay_a2b51_ema9_waits_for_nine_closes.py`).
- The calendar's close wins and an exit is priced at its own minute (`tests/test_replay_a2b49_the_tape_end_does_not_move_an_exit.py`).
- An empty flatten minute still flattens (`tests/test_replay_a2b50_an_empty_flatten_minute_still_flattens.py`).
- The benchmark takes no slot (`tests/test_replay_a2b46_benchmark_takes_no_slot.py`).
- An unsealed holdout is replayed (`tests/test_monday_a2b53_unsealed_holdout_replays.py`).
- A one-share B is whole, including on a half day (`tests/test_monday_a2b39_one_share_is_a_whole_position.py`).
- Before the target, the stop closes both halves (`tests/test_monday_a2b33_stop_before_target_closes_both_halves.py`).
- A halted name is no virtual candidate (`tests/test_monday_a2b28_halted_name_is_no_virtual_candidate.py`).
- The shadow opens only in the window (`tests/test_monday_a2b32_shadow_opens_only_in_the_window.py`).
- A virtual position keeps its quote (`tests/test_monday_a2b30_virtual_position_keeps_its_quote.py`).
- A halt stops new shadow trades and not the exits (`tests/test_monday_a2b34_halt_does_not_stop_the_shadow_flatten.py`).
- The second half tests its own quote age (`tests/test_monday_a2b18_second_half_quote_age.py`).
- The window never passes its minute (`tests/test_monday_a2b19_window_never_passes_the_minute.py`).
- A miss after the window joins the missed book (`tests/test_monday_a2b24_missed_after_the_window.py`).
- Yesterday's exits stay out of today's report (`tests/test_monday_a2b41_yesterdays_book_exits.py`).
- Divergences survive the save (`tests/test_monday_a2b43_divergences_survive_the_save.py`).
- The page is this cycle (`tests/test_monday_a2b40_the_page_is_this_cycle.py`).
- The confirmation's verdict reaches the exit status (`tests/test_monday_a2b13_confirm_exit_status.py`, `tests/test_monday_a2b13b_session_end_says_whether_it_verified.py`).
- The acceptance verdict says what ran (`tests/test_monday_a2b54_acceptance_verdict_says_what_ran.py`).
- A refusal carries its day (`tests/test_monday_a2b06b_a_refusal_carries_its_day.py`).
- A stale heartbeat is not healthy (`tests/test_monday_a2b08_stale_heartbeat_is_not_healthy.py`).
- Cancel-all counts what the broker confirmed (`tests/test_monday_a2b23_cancel_all_counts_what_the_broker_confirmed.py`).
- The subscribe ack must confirm authentication (`tests/test_monday_a2b03_subscribe_ack_must_confirm_auth.py`).
- A late print cannot reopen a sealed minute (`tests/test_monday_a2b15_late_print_cannot_reopen_a_minute.py`).
- The backfill lands in the live market (`tests/test_monday_a2b02_backfill_lands_in_the_live_market.py`).
- A feed that never arrived raises an alert (`tests/test_monday_a2b04_feed_never_arrived.py`).
- The heartbeat is published at start (`tests/test_monday_a2b05_heartbeat_at_start.py`).
- The prior session's bars load on a normal day (`tests/test_monday_a2b25_prior_session_on_a_normal_day.py`).
- The daily stop retries a failed liquidation (`tests/test_monday_a2b22_daily_stop_retries.py`).
- The state and the report cover one history (`tests/test_monday_a2b42_state_and_report_cover_one_history.py`).
- The report reads latency off the row that carries it (`tests/test_monday_a2b44_report_reads_latency_from_entry_decision.py`).
- The gate is membership of the locked set (`tests/test_monday_a2b16_shadow_name_is_not_tradeable.py`).
- The size is computed at the price the order is valued at (`tests/test_monday_a2b21_size_at_the_limit.py`).
- The ATR calibration ignores after-hours rows (`tests/test_monday_a2b26_atr_calibration_ignores_after_hours.py`).
- `equity_ok` means an equity was measured (`tests/test_monday_a2b20_equity_ok_needs_the_field.py`).
- The sampler stops at the close (`tests/test_monday_a2b09*`).
- A rerun that fails leaves no pass (`tests/test_monday_a2b14_failed_rerun_clears_the_pass.py`).

### 13.3 A structural test must walk the package
The refusal-key scan asserts that exactly one function writes `session_refused` and `session_refused_day`, and that nothing writes either outside a function. It walks every module under `monday/`, including subpackages, and it fails if the visited list does not contain a replay module — so a broken walk cannot pass on an empty set (A2B-06b).

## 14. Decisions (closed)

Every decision of v06 §14 remains closed and in force. These are added on 13 December:

| # | Item | Decision | Source |
|---|---|---|---|
| 23 | V4's stop | V4 takes the calibrated k, the same as V2 | A2B-27, SPEC v06 line 281 |
| 24 | EMA9 warm-up | nine actual closes; a missing minute is not a close; live and replay agree from the ninth | the owner, 13 Dec |
| 25 | The close | the calendar's close wins over the tape's | A2B-49 |
| 26 | An unpriced exit | left unresolved and recorded, never priced at the session open | A2B-49 |
| 27 | A one-share B | held whole under A's rule, in the ledger as in the account | A2B-39 |
| 28 | The stop before the target | closes both B halves | A2B-33 |
| 29 | The holdout | an authorized unseal is applied before the day filter and the holdout is replayed | A2B-53 |
| 30 | The benchmark | takes no slot among the hundred | A2B-46 |

Nothing else is open. The 2 s latency is a declared number whose replacement rule is fixed (§10), not an open decision.

## 15. Limits: what this document does and does not pin

A specification that hides its limits is read as promising more than it does. These are the limits as they stand on 13 December 2026.

### 15.1 What the seal pins
- The seal pins the **frozen rules document** — the file whose sha256 is the unseal token — and it gives **provenance** to a commit: the run's index records the rules hash, the sealed commit and the commits between.
- **It does not pin the stop widths, the exits or the sizes.** Those are constants in `monday/replay/books.py`, and a change to them does not change the seal.
- A reader who sees "rules frozen" beside a rules hash must not conclude that the code which produced a number is the code the seal covers. Where the code is newer than the sealed document, the record says so in words (`v167`).
- After 13 December the deployed `monday/config.json` no longer equals the sealed document, because A2B-27 changed it. That is expected and is not a fault. The run obeys newer code than the sealed document, and the deploy record states it.

### 15.2 What the test suite cannot see
- **The nine deploy scripts are executed by no test in the tree.** The suite imports Python modules; the scripts in `monday/deploy/bin/` are shell and Python it never loads. One test names a `deploy/bin` path in passing and none runs one.
- **A gate that passes is therefore blind to A2B-07, A2B-10, A2B-11, A2B-12 and A2B-45**, all of which live in those scripts: a failed alert command starting the repeat suppression period; an absent llama-server preventing the host sample; the engine resource sample targeting the lock process; close and confirm failing before importing the engine; and a narrow history pull marking an entire date complete.
- A2B-12 is only partly out of tree: its `Service` blocks are in `paper-trading-close.service` and `paper-trading-confirm.service`, which the tree carries.
- **A2B-45 is the one to read twice**: it is in the script that writes the store, so a five-year run can be built from a store the pull marked complete when it was not.

### 15.3 Monitors that disagree
- The shell watchdog `pt-outer-watchdog` calls 120 seconds without a heartbeat a fault (`ALERT_MAX_SILENCE_SECONDS`, default 120). The Python verdict reads `heartbeat_stale_sec`, which `monday/config.json` sets to 180. The same silence is a fault in one program and healthy in the other for thirty seconds (A2B-08, `v166`).
- The numbers are not changed from the repository side; they are reconciled on the box.

### 15.4 Counters and records with no reader
- A counter written into a result object that nothing reads is a fix that looks like it reports something and does not. `res.unresolved_exits` was written at two sites on 13 December with no reader in the tree, and the sweep for others is the standing remedy (§11.6).
- A record that says a fix happened must name what a reader can check. Where a claim cannot be traced to a file, a line, a register row or a ruling, it is not made.

### 15.5 Fixtures that model a day that never traded
- `tests/test_replay_tape_coverage.py` and `tests/test_replay_gr18_page_cap.py` use `DAY = "2025-02-02"`, which is a Sunday, and a day list that includes weekends. The tape-coverage gate reads `days.json` directly and never consults a session calendar, so the fixture does not assert anything false about a real session — but it is a session that never happened, it is recorded as such, and correcting it belongs to the replay's owner rather than to a merge.

### 15.6 Known divergences left open on purpose
- **`realized` means two different numbers in two files written in the same cycle.** `state.json` writes the strategy-only figure (the readiness check's own P&L excluded, with `realized_readiness_check` beside it); `equity.jsonl` writes the broker-inclusive figure. The portal builds from `equity.jsonl`. Recorded, not fixed: no reported number changes the night before a session.
- **`_stop_for` defaults to a multiplier of 1.0** when `atr_mult` is absent. Unreachable through the entry path, reachable by any other caller (§8.4).
- **`split_qty` still exists** in the account's order path and is reachable only on the two-or-more path. A future one-share caller would reintroduce the defect silently (§7.3).

## 16. Box state that is not in the repository

A reader who has only the repository will otherwise assume the tree describes the machine.

- **The nine scripts live at `/usr/local/bin`** on the box. The tree carries their sources at `monday/deploy/bin/`, and the units call the installed paths, not the tree's.
- **`monday/deploy/` reached the tree after the branch the fixes were made on.** A gate-candidate bundle carries no `monday/deploy/` at all: no unit, no script, no README. A deploy of that bundle installs no unit and cannot disturb one, and the box keeps the units it has.
- **The units the box runs were installed by hand**, not by a deploy. The deploy installs no unit files.
- **`paper-trading-close.service` and `paper-trading-confirm.service` set `WorkingDirectory=/opt/paper-trading` in the tree** (matching `paper-trading-check.service`), because `pt-session-run` ends in `exec "$PYTHON" -m monday.engine` with no `cd` and no `PYTHONPATH`, and systemd's default working directory is `/`. The box carries the same key as a drop-in. Neither unit had ever run before Monday 15:50, when the close runs for the first time.
- **`DEPLOYED` carries two hashes and they are not interchangeable:** `tree_hash` is git's `rev-parse HEAD^{tree}`, `content_hash` is the `.py` recipe in `pt-engine-run` line 22 (which calls the same number `tree_sha`). The `.py` recipe is locale-dependent because `sort -z` collates by locale; `tree_hash` is not.
- **The tree that is deployed and the tree the replay runs on must be the same tree**, and the numbers that prove it are `tree_hash` and the full tree, not the `.py` recipe alone.

## 17. Sources

Every rule above traces to one of these:
- `docs/specs/SPEC-v07-2026-12-13.md` — the document this one supersedes once approved, and the text of every section v08 does not change.
- `docs/specs/SPEC-v06-2026-12-12.md` — the document v07 superseded, and the text that stands wherever v07 is silent.
- `docs/CHANGELOG-DECISIONS.md` — the register: every decision with its date, its reason and its evidence, rows v1 onward.
- The audit's findings `A2B-01` to `A2B-55`, and the commits that close them, each named in the register.
- The owner's rulings of 13 December 2026, recorded in the register with his reasoning.
- The code: `monday/`, `monday/replay/`, `monday/deploy/`, and the tests named in §13.
