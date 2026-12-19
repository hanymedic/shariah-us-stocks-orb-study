# Auto Trading Agent — Red Team Strategy Challenge Book
**Date:** 11 Dec 2026 | **Audit mode:** offline | **Scope:** decision rules, edge hypothesis, portfolio construction, exits, execution realism, experimental design.

## Scope and critical evidence boundary

This is an adversarial examination of the **decision logic**, not simply a code scan. The approved next-stage strategy is described in `06-Specification/v01-spec-2026-12-11.pdf` and `02-Rules/04-rules-export-v1.14.pdf`. The ZIP says the new one-minute SIP two-account engine is **not implemented**; the observed Friday engine is the older IEX/5-minute/10-stock experiment. The archive does not contain point-in-time SIP minute bars and NBBO data spanning multiple sessions. **No finding below proves any changed strategy improves future profits; real comparison requires full-market replay, costs and holdout validation.**

The daily profit aspiration is **excluded** from this review. Intratrade profit target +1.30% is discussed because it is part of the exit logic, not a daily objective.

## What the archived Friday experiment actually demonstrates

- 4 unique entry decisions: `NFLX` 09:44 ET, `MSFT` 10:49, `META` 11:30, `AVGO` 13:18.
- Entry ask distance above opening-range high: NFLX **+1.0413%**, MSFT **+0.2429%**, META **+1.1251%**, AVGO **+3.8953%**. All four met 7/7 as evaluated by the old engine. This alone neither proves chasing is harmful nor that a cutoff helps.
- 842 records in `log/rejections.jsonl` (repeat symbol/minute checks, **not** 842 independent trades). Failure c1 (breakout) occurred 373 times; failure c6 (outperformance vs QQQ) 282 times; joint failure 279 times; binary Phi **0.7807**. Their failures were strongly associated in this single IEX session; this is NOT a predictive importance estimate.
- `MSFT` accepted `spread_pct=0.215`, within the approved 0.30% limit. This is substantial relative to the 0.65% stop *width*, though a quoted spread is **not equivalent** to actual paid transaction cost.
- Friday exits: one authentic target, two classified `invalid-quote`, one time exit. Four trades and two unusable quote-based exits cannot validate the return distribution, hit rate or edge.
- The Friday session was not a one-minute SIP backtest, and no fully functioning Monday engine is present in this archive.

## P0 challenges — try to disprove the central edge before optimizing anything

| ID | Challenge | The failure story | Pre-registered experiment | Outcome that would invalidate the present assumption |
|---|---|---|---|---|
| C01 | Breakout freshness | Agent buys a continuation several percent above ORH because strong relative return outranks closeness to entry level. | Baseline 7/7 vs max distance over ORH normalized by current 1-min/5-min ATR or OR range; test entry delay and target MFE/MAE at +5/+15/+30 min. | Baseline late extensions have consistently worse **after-cost** expectancy, but reject-rule must not sacrifice more profitable breakouts than losses it avoids. |
| C02 | Threshold redundancy | C1/C2/C3/C4/C6 can all pass on one temporary momentum burst. | Ablate each filter (all other rules fixed), then add a modest independent candle-close/upper-wick/hold-above-ORH test. Include all rejects as counterfactuals. | Removing a filter is harmless or adding an independent filter consistently improves unseen trade quality. 7/7 alone is not proof of quality. |
| C03 | Volume as buying pressure | 1.5x normal volume can be a distribution candle, not aggressive buying. | Same-minute 20-day RVOL baseline + candle close location, wick size, two-minute follow-through. Evaluate winner capture and false-break rate. | Volume-only threshold repeatedly accepts reversal candles, and a simple quality measure improves net expectancy out-of-sample. |
| C04 | QQQ strength vs actual regime | A stock at +0.10% passes RS when QQQ -2.0%, with no strong-market gate; +2.01% vs QQQ +2.00% passes on a tiny edge. Other conditions remain necessary. | Same rule with QQQ VWAP, slope, market breadth, semiconductor sector RS (for tech names) as **logged analysis first**, not unapproved filters. | Broad weak-market entries or insignificant RS margins have worse net distribution. |
| C05 | Timing/fading setup | 09:39-15:30 still calls a 13:18 setup an *opening* breakout, and a 15:29 signal has 21 minutes until mandatory flattening. | Bucket 09:39-10:30, 10:30-11:30, 11:30-14:00, 14:00-15:30; control for ticker, trend and remaining time. | Late buckets show negative expectancy net of costs, even after accounting for lost opportunities. |
| C06 | Stop geometry | 0.65% across volatile/quiet stocks results in inconsistent probability of a noise stop. | Fixed 0.65% vs ATR-based vs structural support/ORH or VWAP stop, **equal dollar risk per trade**, target evaluated as actual available R and MFE/MAE. | Many stops occur inside normal noise, or wide stops with fixed shares create unjustified dollar exposure. |
| C07 | Risk/reward fiction on market fill | Stop and limit are anchored to quote ask before a market fill; adverse fills shrink achievable R. | Replay decision ask → market fill → true bracket levels → exit fill, then report realized gross/net R per fill. | Effective R is systematically below nominal 2R; a nominal 7/7 signal is not a positive-expectancy trade. |
| C08 | Quoted spread tolerance | 0.30% max spread is 46.15% of the nominal 0.65% stop width. | Hold entries identical, compare (i) <=0.30%, (ii) <=0.15%, (iii) <=0.08%; include trade count, missed winners and **real NBBO-to-fill slippage**. | A looser limit has negative incremental net expectancy or excessive slippage dispersion. |
| C09 | Selection among >2 signals | Strongest stock-minus-QQQ return may pick most stretched ticker and consume one of two slots. | Rank identical eligible signals by: RS; normalized ORH distance; volume/price quality; predefined composite. Simulate full portfolio with shadow candidates and identical available cash. | Current RS-first portfolio gives lower out-of-sample P&L/risk-adjusted return than a simpler allocation rule. |
| C10 | Correlated exposures | NVDA + AMD or AVGO may be the same semiconductor directional bet even though counted as two positions. | Compute rolling correlated simultaneous exposure and joint loss in event stress; test two slots vs <=1 per industry (plus opportunity cost). | Drawdown tail improves materially while lost returns remain smaller. |
| C11 | Universe construction vs active trading | 100 names ranked by 20-day daily traded value emphasizes perennial megacaps, not necessarily stocks in play; 190 pool based on workbook intersection plus official names is not literally the specified union of the two official indices. | Fix Sharia eligibility point-in-time, then compare top 100 liquid vs eligible stocks meeting morning gap/premarket volume/earnings criteria. Record all eligible but excluded. | More-relevant stocks-in-play selection shows consistently better after-cost signal quality without violating Sharia constraints. |
| C12 | Cooldown/stop embargo | A stopped name is banned all day, while best breakouts sometimes fail once then trend; or 30-min cooldown prevents revenge churn. | For each stopped name, construct hypothetical reentry after 15/30/60 min or renewed ORH breakout; measure new positions and incremental loss. | Blanket ban discards winners more valuable than avoided repeated losses (or vice versa). |
| C13 | News, gaps, regime shifts | Earnings/news are logged only; gap-risk and halts can create unfillable stops; model may buy after post-news exhaustion. | Stratify by overnight gap size, earnings, news in prior hour, halts, overnight market gap, QQQ VWAP regime; report net expectancy & tail loss. | A subgroup with structurally negative expectancy should not be traded merely because it is 7/7. |
| C14 | A/B confounding | B's runner occupies a slot while A can trade a new signal; aggregate account return mixes exit logic with different subsequent entries. | **Paired entry-level** A-vs-B replay using same signal and fill timestamps; separately run an actual slot-constrained portfolio comparison and report divergence. | No causal claim about B's exit quality is supportable from whole-account A/B alone. |
| C15 | Runner economics | After first +1.30% target, B realizes half and trails half; exit at entry means B makes only half what A makes, even ignoring opportunity cost. | Conditional runner exit distribution: EV of second half, max giveback, percentage runner exits >= +1.30%, median hold time, slots blocked. | Runner expected benefit fails to exceed A's immediate realization plus opportunity cost/extra friction. |
| C16 | Authentic edge vs paper illusion | 7/7 historical rules may be tuned to quirks of Friday's IEX feed and a few outcomes; IEX quote artifacts make Friday exits unsuitable. | SIP event-driven point-in-time replay, then frozen calendar holdout and forward paper trading; log every rejected candidate, execution and quote age. | Backtest fails out-of-sample after realistic spread/commission/latency; then no parameter tuning should be called a fix. |

## Mathematical demonstrations (HYPOTHETICAL, not observed market results)

**A. Break-even with friction** on $20k gross, stop −0.65% vs profit +1.30%:

| Round-trip friction | Net winning outcome | Net losing outcome | Required win rate if all wins/losses hit barriers |
|---:|---:|---:|---:|
| 0 bps | +$260 | −$130 | 33.33% |
| 5 bps | +$250 | −$140 | 35.90% |
| 20 bps | +$220 | −$170 | 43.59% |
| 35 bps | +$190 | −$200 | 51.28% |

This is a **two-outcome simplification**. Actual stop/limit fills, B half-exits, time exits and gap losses create a broader distribution. Do not add a full spread to a friction model that already includes actual bid/ask fills (avoid double counting).

**B. Pre-fill level geometry.** Ask at decision $100.00, stop $99.35, profit $101.30 (2R nominal). Hypothetical market fill $100.35: net per share to target only $0.95, risk to stop $1.00, so **effective gross R 0.95**, not 2.0. Stops can fill worse than their trigger; they are NOT a hard loss bound.

**C. B's runner.** On same 20k entry after +1.30% touched, A realizes +$260. B sells $10k at +1.30%=+$130 and keeps $10k runner. If runner exits at its entry: B +$130 (**−$130 relative to A**). Runner has to exit **above +1.30%** to outperform A, before extra costs, on a paired identical entry. This is why trailing runner needs positive post-target tail edge, not merely a stop moved to break-even.

**D. Relative QQQ** is not equivalent to healthy-market momentum. Stock +0.10%, QQQ −2.00% → passes RS gate, assuming other 6 conditions independently pass. Stock +2.01%, QQQ +2.00% → passes on only 0.01 percentage-point excess return.

**E. Correlation.** Two $20k positions stopped at −0.65% each imply −$260 nominal joint loss (−0.26% of a $100k account) **before slippage**; a market gap can exceed the planned stops. That is not two independent diversification bets if both track the same sector.

## Experimental protocol: do not accidentally manufacture a winning strategy

1. **Freeze baseline**: exact approved rules, SIP universe eligibility, one-minute bars, quote validity, timestamps, trade costs. Label every experiment `research-only` until written approval.
2. **Reconstruct candidate tape** for *every* minute/stock, even when a candidate is rejected. Capture close, ORH, distance to ORH, spread, quote age, RVOL baseline, candle body/wicks, QQQ and sector return, contemporaneous ATR, time remaining, MFE/MAE at multiple horizons, and point-in-time event flags.
3. **One hypothesis at a time**. Pre-register candidate thresholds and number of tries. No retuning after looking at the held-out period; report all attempted variants, not just the winner.
4. **Realistic replay**: fill from post-decision quote or next possible event, not the candle's own close; stops may slip, limits may not fill, brackets may activate only after entry execution, and executions can be partial. Compare 2, 5, 10+ bps incremental friction beyond measured base *without double counting*.
5. **Multiple market regimes**: trending up, selloff, sideways, high-volatility news, gap and halt days. Evaluate net expectancy per entry, paired incremental return, tail loss, drawdown, signal coverage and turnover with uncertainty intervals.
6. **Data separation**: older exploration sample, later unseen holdout, then live paper forward observations. Twenty paper days are an operational acceptance window, not statistical proof of positive expectancy. If independent days are too few for reliable intervals, conclude **insufficient evidence**, not pass.
7. **Acceptance gate**: no exploitation of future bars or subsequently revised data; safe operations must still pass, improved *after-cost* out-of-sample performance must exceed the lost-opportunity/complexity cost, and there must be no material deterioration in worst-case losses.

## Live discussion dilemmas to challenge the strategy owner

1. **AVGO at +3.90% above ORH, 7/7**: buy automatically, refuse a stretched breakout, or buy only if ATR-normalized distance is acceptable? What concrete *ex ante* metric should decide?
2. **Two slots, two eligible signals**: X has RS+4pp but weakly sustained candle/30bp spread; Y has RS+1pp, 2bp spread, cleaner retest. Should RS alone dominate ranking?
3. **Breakout at 15:29**: should 21-minute runway be sufficient for the unchanged 1.30% target, with forced close at 15:50?
4. **After target in B**: would you keep a runner if its conditional post-target exit distribution did not beat +1.30% on average and it blocked more profitable entries?
5. **Out-of-sample disappointment**: if the strategy fails after realistic slippage, would you prefer fewer higher-quality trades, a volatility-normalized stop, or abandoning ORB for another family? This choice should follow data, not narrative.

## Reproducible files

`red_team_logic_tests.py` runs **17/17 deterministic assertions** based on 4 Friday entries, 842 archived rejection records, and explicit hypothetical stress cases. This is a consistency/counterexample check, **not** a statistical backtest. Its outputs are `red_team_logic_test_results.json`, `friday_entry_geometry.csv`. `strategy_sensitivity.py` separately runs 18/18 payoff-model arithmetic checks and writes two CSVs; also **not** a market backtest.

**External execution references:** Alpaca Orders documentation https://docs.alpaca.markets/us/docs/orders-at-alpaca ; Alpaca Minute Bars and trade conditions https://docs.alpaca.markets/us/docs/market-data-faq ; on avoiding in-sample overfitting, see Arian et al. 2024 https://doi.org/10.1016/j.knosys.2024.112477 .
