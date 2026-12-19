# Audit of the study's calculation method

**Auditor:** independent of the box work. **Date:** 14 December 2026, 16:45 EET.
**Code audited:** the tree installed on the box, `/opt/paper-trading`, commit `be71c576`, deployed
2026-12-14T00:19:31Z. I received the installed `.py` files and verified all nine sha256 values the box
reported against my copies: engine.py `e287523c…`, quote_source.py `87a6161a…`, gate.py `09d99735…`,
report.py `a2c1edc5…`, tape_coverage.py `334dc7a1…`, tape_fetcher.py `79dda20c…`, sizing.py
`db11c7e9…`, signals.py `3c2329c5…`, config.json `0bd1a956…`. All match, so what follows is about the
code that actually runs, not about a branch.
**Rules audited:** `rules-frozen-3ceeea83.json`, sha256 `3ceeea83a97186810cafbd3a1e943f0d378c9b38d3391c830d67b9efaf5b9ed3`.
**Data:** I fetched my own Alpaca SIP 1-minute bars and quote streams for 2023-05-15 and the 20 sessions
before it, and recomputed every number below from those bars and quotes. I did not use the box's store,
its tape or any figure it produced.

**What this audit does not cover.** I did not run the study's own tape. My run used a stand-in for the
lookahead gate (`tests/contract/blindfeed.py` was not in the pack; my stand-in exposes only
`session(day)`, `advance_to(n)` and `bars(sym)` with the same visibility rule). And the harness was fed
one name at a time, so the in-play filter is degenerate in it: V1 and V4 trade there, whereas against
the day's real in-play top 20 neither FTNT nor AMAT qualifies and the study's V1/V4 would take no trade
on them. Every V0, V2, V3, V5, V6a, V6b and B number below is unaffected by that.

---

## 1. Verdict per rule

`F` = the frozen rules file. `C` = what the installed code does. Every rule number in the replay is a
module constant; the replay reads `config.json` for nothing and the frozen file for exactly one value
(`execution.decision_latency_declared_sec`) plus its sha256.

| # | Rule | Frozen file (F) | Code (C) | Verdict |
|---|---|---|---|---|
| 1 | Position size | 20% of equity | `sizing.POSITION_PCT = 20.0` | matches |
| 2 | Max positions / max invested | 2 / 40% | `max_positions=2`, `DEPLOYMENT_CAP_PCT = 40.0` | matches; the cap is a headroom, a trade is shrunk to fit, not refused |
| 3 | Cash guard | 98% of start capital | `CASH_GUARD_PCT = 98.0`, applied to **current cash** | matches in effect at a 100k start; the wording differs |
| 4 | Stop / target | 0.65% / 1.30% | `STOP_PCT=0.0065`, `TARGET_PCT=0.0130`, both from the fill price, half-up to the cent | matches |
| 5 | Spread cap | 0.30% | `MAX_SPREAD_PCT = 0.30` | matches |
| 6 | Volume filter | 1.5× the 20-session same-minute average | `VOL_MULT=1.5`, `VOLUME_SESSIONS=20`, missing minute = 0 | matches |
| 7 | EMA | 9 | `EMA_PERIOD = 9`, over the last 40 closes | matches |
| 8 | Benchmark | QQQ | `BENCHMARK = "QQQ"`, gain from each one's own open | matches |
| 9 | Entry window / last entry / flat | 09:39 / 15:30 / 15:50 | bars 8 / 359 / 379 (20 min before the flatten, 10 before the close) | matches, and follows a 13:00 close |
| 10 | Entry limit offset | 1¢ floor, 2 bps, 3 bps cap | `min(max(1¢, 2 bps), 3 bps)`, ceil to the cent | matches |
| 11 | V5 widened offset | 5 bps, cap 6 bps | same function, widened branch | matches |
| 12 | Cancel / post window | 10 s / 60 s | `lifetime = 10.0`, `returned_within_60s` | matches |
| 13 | Commission / slippage | $0.005 per share, 0.02% | `COMMISSION_PER_SHARE=0.005`, `SLIP_BPS=2.0`, **both sides, entry included** | matches |
| 14 | Cooldown | 30 min | `COOLDOWN_MIN=30` from the exit minute, per name, per book | matches |
| 15 | No re-entry after a stop | true | banned on `kind == "stop"` unless the exit is within 1¢ of entry | matches; a **floor** exit does not ban re-entry |
| 16 | Daily stop | 2% below the session's opening equity | `start × 0.98` per book, per day | matches |
| 17 | Decision latency | 2.0 s declared | read from the frozen file, default 2.0 | matches |
| 18 | **V4's ATR multiple** | **`atr_mult: 1.0`** | **the same `k × ATR` as V2 — no per-book multiple exists in the code** | **differs: 4.35× wider than the file says** |
| 19 | **Order arrival delay** | **absent from the file** | **`ORDER_ARRIVAL_S = 0.5`, a 13 Dec decision, in the deployed code** | **a rule the published method does not contain** |
| 20 | **Target on a gap** | not stated | fills at the target price even when the minute opens through it | **a rule the published method does not contain** |
| 21 | V2/V4 stop width | "k calibrated so the median width is 0.65%" | k is fitted to the **previous close** ATR, then applied to the **decision-moment** ATR | **differs in practice: see finding 2** |
| 22 | In-play lookback | `vol_lookback_days: 20` | the in-play relative-volume base is a **14**-session mean | differs from the file; the 20 applies to the volume filter and the ranking |
| 23 | V6a/V6b floor | resting stop at the broker at the floor price | floor is computed unrounded and booked at that unrounded price | see finding 3 |

## 2. Worked examples, recomputed by hand

All arithmetic below is mine, from the bars and the quote stream. Every one of the 29 trades the engine
produced in this run reproduced to the cent: gross, commission, slippage, dollars and R. Where a number
differs from what a reader would compute from the rules, it is a finding, not a rounding slip.

### A. FTNT, 2023-05-15, entry bar 65 (the candle closing 10:36 ET) — V0, time exit

- Decision ask 68.25 → limit `ceil(68.25 + min(max(0.01, 0.01365), 0.020475))` = **68.27**, an offset of
  2¢ = 2.93 bps (under the 3 bps cap).
- Fill **68.24**, the ask standing 0.5 s after the decision (the arrival rule). The order never rested.
- Shares: `min(20% × 100,000 = 20,000; 40% headroom; 98% of cash) = 20,000`, `floor(20,000 / 68.24)` = **293**.
- Stop `68.24 × 0.9935 = 67.7964` → **67.80**. Risk `(68.24 − 67.80) × 293` = **$128.92**.
- Target `68.24 × 1.013 = 69.1271` → **69.13** (never reached).
- Exit at bar 379 (15:50) at the recorded bid **68.53**.
- Gross `(68.53 − 68.24) × 293` = **$84.97**. Commission `2 × 0.005 × 293` = **$2.93**.
  Slippage `(68.24 + 68.53) × 293 × 0.0002` = **$8.01**.
- **P&L = 84.97 − 2.93 − 8.01 = $74.03. R = 74.03 / 128.92 = 0.574.** Engine: $74.03, R 0.574. ✔
- V6b on the same entry: floor at `68.24 × 1.0065 = 68.6836`; the bid crossed it at bar 226 (13:17) and
  the fill was booked at the floor, 68.68 → P&L **$117.97**, R 0.915. ✔

### B. AMAT, 2023-05-15, entry bar 19 (closes 09:50) — V0 target, B split, V6a trail

- Decision ask 117.02 → limit **117.05** (3¢ = 2.56 bps). Fill **117.02**. Shares `floor(20,000/117.02)` = **170**.
- Stop `117.02 × 0.9935 = 116.2593` → **116.26**; risk `0.76 × 170` = **$129.20**. Target **118.54**.
- V0 exits at the target on bar 105 (11:16): gross `(118.54 − 117.02) × 170` = $258.40, commission
  $1.70, slippage `(117.02 + 118.54) × 170 × 0.0002` = $8.01 → **$248.69, R 1.925.** ✔
- Account B, same entry: 170 splits **85 / 85**. First half at the target: gross $129.20, commission
  $0.85, slippage $4.00 → **$124.35**. Second half exits on bar 125 (11:36) at **118.75** on a completed
  candle closing below EMA9: gross $147.05, commission $0.85, slippage $4.01 → **$142.19, R 2.201.** ✔
- V6a: trigger `117.02 × 1.013 = 118.5413`; the high-water mark rose above it, so the floor became
  `max(trigger, 117.02 + 0.60 × (hwm − 117.02))`. It left at bar 106 (11:17) at the bid **118.53** →
  **$246.99, R 1.912.** ✔
- V6b re-entered twice after floor exits (a floor exit does not ban re-entry): entry 118.79, floor
  `118.79 × 1.0065 = 119.562135`, exit booked at exactly that price → **$120.03**; entry 120.05, floor
  120.8298, exit 120.8298 → **$119.79**. ✔

### C. V2's ATR stop, and why its width is not 0.65%

- On 2023-05-15 the calibration is k = 0.65 ÷ 0.1496 = **4.345311** (median five-minute ATR% at the
  previous close over the day's 100 tradable names; widths p10 0.433%, median 0.652%, p90 0.935%).
- FTNT at bar 65: the **decision-moment** ATR (today's finished five-minute buckets) is 0.2048, so the
  stop is `68.24 − 4.345311 × 0.2048 = 67.3501` → **67.35**, a width of **1.30%**, twice the 0.65% the
  calibration implies. Risk `0.89 × 293` = **$260.35**, so the same $74.03 is **R 0.284**, not 0.574.
- AMAT at bar 19: stop **115.93**, width **0.93%**, risk **$185.30**, R **1.342**.
- The two are not a defect of the arithmetic; they are two different ATR series. The calibration is
  measured at the previous close and the stop is placed from the intraday one, which at 09:50–10:36 is
  the opening range and is wider. **"Median stop width 0.65%" is therefore not a statement about the
  stops the books place.**

## 3. Findings, in order of what they change

1. **The frozen rules file is a record, not an input.** Change a number in it and the study's arithmetic
   does not move, except the decision latency. Two of its statements are already false of the code: V4's
   `atr_mult: 1.0` (the code gives V4 V2's k, 4.345311 on this day) and the absence of the 0.5 s arrival
   delay and the gap-target rule. A public method document built from the frozen file would describe a
   strategy the study does not run.
2. **V2/V4 stops are wider than the calibration claims and vary with the entry minute** (1.30% at 10:36,
   0.93% at 09:50 on the same day). Any published stop width must be measured from the trades, not
   quoted from the calibration.
3. **The V6a/V6b floor is not rounded to a cent.** AMAT's V6b floor was 119.562135 and the replay books a
   fill at that price; a broker stop can only rest at 119.56. Overstatement ≤ half a cent a share
   ($0.84 on 168 shares here), always in the book's favour.
4. **The entry fill is an assumption, not a measurement.** Every entry in this run filled at the ask
   standing 0.5 s after the decision, at prices both above and below the decision ask (FTNT: ask 68.25,
   fill 68.24). The report says so; a public document must too.
5. **`r = pnl / (risk or 1e-9)`.** A stop that rounds onto the entry price gives R = ±1e10 and would
   destroy that book's R mean. It needs `k × ATR < 0.5¢`, so it is unlikely with the current k, but the
   guard should refuse the trade rather than divide by 1e-9.
6. **A stop within 1¢ of entry does not ban re-entry** (`breakeven`), and a floor exit never does. On a
   rising name V6b re-entered three times in one session. That is a rule, not a bug, but it is not in
   the frozen file and it changes the trade count materially.
7. **Aggregation is a sum of independent days.** Every session starts at $100,000, so a book's run
   "return" is Σ(daily P&L) ÷ 100,000 — not a compounded return and not a portfolio. The per-book
   max-drawdown column comes from the separate compounded replay; without that pass it reads
   "not measured", which is right. "Before costs" is gross (exit − entry) × shares and still contains the
   limit offset and the arrival price difference, because both sit inside the entry price.

## 4. Can the method produce trades? Yes.

On one real session (2023-05-15), with the installed code, real SIP bars and the real quote stream, the
eight books plus account B produced **29 closed trades** on two names (FTNT 10, AMAT 19), and the
arithmetic of all 29 reproduces. Nothing in the entry filters suppresses trading:

- 187 of the 190 pool names had bars; 133 of them met conditions 1–4 and 6 at some minute.
- FTNT met all seven at bar 65 and traded. AMAT met them at bar 19 and traded.
- GNRC met all seven at bar 122 and took **no** trade, because it is not in that day's top 100 by
  20-session traded value. That filter, not the signal, is what removed it.

So the study's zero trades are not a property of the method. They are consistent with the study having
produced no completed day at all (0 of 1,003) and with `--no-coverage-gate`: on a day whose tape is
incomplete every decision raises NoQuote and the day yields zero trades silently, which is
indistinguishable from a day that qualified nothing. Eleven of twenty coverage shards fail. Also, the
first 20 sessions of the run cannot trade at all, because condition 5 needs 20 sessions of history.

## 5. Figures a public document may state

These are safe, each verified above: the entry limit rule and its offset caps; the fill rule and the
0.5 s arrival assumption; commission $0.005/share and slippage 0.02%, both sides; stop 0.65% and target
1.30% of the fill, rounded to the cent; the target needs a print 1 cent through and is booked at the
target price; the V2/V4 stop is k × ATR(14, 5-minute) at the decision moment with k = 0.65% ÷ median
previous-close ATR% over the day's top 100 (k = 4.345311, median 0.1496% on 2023-05-15); the V6a/V6b
floor rules; 20% sizing, 40% cap, 2 positions; 30-minute cooldown; the 2% daily stop; and the
aggregation rule (Σ daily P&L ÷ 100,000, per book, never pooled).

**Figures that must not be published as they stand:** any results number (the study has none); any
compounded return unless the compound pass ran; "V4 = 1.0 × ATR"; "median stop width 0.65%" as the
width V2/V4 place; and any statement that the tape row is `[volume, bid, ask, last]` — it is
`[seconds since 09:30, bid, ask, last]`.
