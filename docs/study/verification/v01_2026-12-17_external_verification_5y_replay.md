# External verification of the five-year replay package

Version v01, 17 Dec 2026 (ET). Independent check of `paper-trading-5y-run-20261217.tar.gz`, done with my own scripts. I used none of the repo's report, merge or compound code. Times are US market time (ET).

## Verdict

The don't-go-live conclusion holds. I rebuilt every figure from the raw trade records and got the same answer. All 8 books and account B lose money in both windows. None beats QQQ buy-and-hold in the holdout. Every book is negative before any slippage, so every breakeven slippage multiple is below zero. Net P&L, gross, commission, slippage, max drawdown, Sharpe, worst day, worst month, breakeven multiple and the compounded equity all match the report to the cent, or to the printed decimals. The exit pricing re-derived from bars matches on 1,598 of 1,599 sampled trades that could be re-derived.

Four things in the PDF are wrong or misleading. None of them changes the verdict, and all four can be fixed without a new run (items 1 to 4 under Discrepancies).

## Package integrity

- Tarball: 6,460,362,599 bytes, sha256 c1d2d4fb17364451b7aa00833685aa1311b30c5f61998246eedb647d1fd0b837. Matches the figures in the owner's message of 14:11Z.
- No absolute or `..` paths, and nothing but regular files and directories.
- All 81 files listed in MANIFEST.txt match on sha256 and size. The package holds 83 files: those 81, plus README.txt and MANIFEST.txt. The message said 93 files; that count is wrong, but nothing is missing.
- The MANIFEST inside the tarball is byte-identical to the one the owner attached.

## Method

- Trades: `run/shard-0..3.json`, using `results` only (the official stop-first run), 1,254 sessions with no duplicates. Development is 1,003 sessions (14 Dec 2021 to 11 Dec 2025). Holdout is 251 sessions (12 Dec 2025 to 11 Dec 2026), split at `holdout_start` 2025-12-12.
- Independent curve: each session's net P&L is the sum of its trade records' `pnl`, on $100,000 a session. I checked that every record satisfies pnl = gross − commission − slippage; the largest error was 5e-13.
- Sharpe: daily mean / sd × √252, risk-free rate 0. Development uses the 984 sessions from the first tradable day, 11 Jan 2022, the same population the report uses. Over all 1,003 sessions, V0 comes out at −4.85 instead of −4.90.
- Breakeven slippage multiple = (gross − commission) / slippage. Net at 2× slippage = gross − commission − 2 × slippage.
- Compounded: read straight from `compound.json`. I rebuilt each path from `pnl_by_day`, and it matches the stored equity exactly (largest error 0.00).
- Exit check: 1,800 trades, 100 per book per window, random seed 20261217. Each was re-derived from the dumped one-minute bars (`candidates/shard-k/bars-YYYY.jsonl.gz`) using the frozen-rule logic as I wrote it: stop 0.65%, target 1.30% with a print 1c through it, and stop-first on a bar that crosses both levels unless the open settles it. The target is not available on the fill bar, and an exit there is flagged ambiguous. The checks also covered V6 floors at 60% of the gain and the flatten at the session's own `flat_i`.

## My numbers against theirs

### Holdout, 12 Dec 2025 to 11 Dec 2026 (251 sessions)

| Book | Net P&L mine | Net P&L theirs | Diff | Gross mine | Commission mine | Slippage mine | Gross/comm/slip diff vs report.json | Max DD mine | Max DD theirs | Sharpe mine | Worst day mine | Worst month mine | Breakeven multiple mine | Net at 2x slippage mine |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V0 | -53,350.88 | -53,350.88 | +0.00 | -31,589.11 | 2,716.64 | 19,045.13 | 0.00 | -53,672.85 | -53,672.85 | -5.83 | -2,017.63 (2026-10-30) | -8,986 (2026-10) | -1.801 | -72,396 |
| V1 | -30,455.54 | -30,455.54 | +0.00 | -17,259.98 | 1,706.46 | 11,489.10 | 0.00 | -30,714.50 | -30,714.50 | -4.78 | -1,156.45 (2026-12-03) | -5,221 (2026-01) | -1.651 | -41,945 |
| V2 | -26,500.78 | -26,500.78 | -0.00 | -12,482.06 | 1,725.90 | 12,292.83 | 0.00 | -26,968.17 | -26,968.17 | -2.41 | -2,015.56 (2026-11-05) | -5,081 (2026-01) | -1.156 | -38,794 |
| V3 | -31,281.91 | -31,281.91 | -0.00 | -18,472.46 | 1,619.72 | 11,189.73 | 0.00 | -31,918.57 | -31,918.57 | -3.01 | -1,769.76 (2026-06-17) | -7,899 (2026-10) | -1.796 | -42,472 |
| V4 | -10,894.16 | -10,894.16 | +0.00 | -4,722.32 | 810.66 | 5,361.18 | 0.00 | -12,039.10 | -12,039.10 | -1.02 | -1,925.85 (2026-07-20) | -4,008 (2026-01) | -1.032 | -16,255 |
| V5 | -51,264.38 | -51,264.38 | +0.00 | -29,502.71 | 2,721.92 | 19,039.75 | 0.00 | -51,866.83 | -51,866.83 | -5.60 | -2,017.63 (2026-10-30) | -8,180 (2026-10) | -1.692 | -70,304 |
| V6a | -49,213.60 | -49,213.60 | -0.00 | -28,370.59 | 2,653.02 | 18,189.99 | 0.00 | -49,381.71 | -49,381.71 | -5.24 | -2,019.85 (2026-10-30) | -7,955 (2026-11) | -1.706 | -67,404 |
| V6b | -73,706.69 | -73,706.69 | +0.00 | -41,638.59 | 4,057.38 | 28,010.72 | 0.00 | -73,706.69 | -73,706.69 | -8.44 | -2,145.43 (2026-10-29) | -10,238 (2026-06) | -1.631 | -101,717 |
| B | -49,763.04 | -49,763.04 | +0.00 | -30,060.25 | 2,541.22 | 17,161.57 | 0.00 | -49,876.65 | -49,876.65 | -5.53 | -2,019.24 (2026-10-30) | -8,948 (2026-10) | -1.900 | -66,925 |

| Book | Entries | Records | Win % all entries (mine) | Win % excl. quote-defect (report/PDF) | PF all entries (mine) | PF excl. quote-defect (PDF) | Quote-defect exits | Ambiguous records mine | Ambiguous (report) | No-quote flag mine | No-quote (report) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| V0 | 2,407 | 2,407 | 33.5 | 26.9 | 0.743 | 0.66 | 420 | 73 | 73 | 1796 | 1376 |
| V1 | 1,449 | 1,449 | 32.9 | 28.3 | 0.762 | 0.70 | 199 | 59 | 59 | 1026 | 827 |
| V2 | 1,551 | 1,551 | 48.5 | 47.1 | 0.850 | 0.86 | 437 | 0 | 0 | 1093 | 656 |
| V3 | 1,418 | 1,418 | 26.6 | 0.3 | 0.770 | 0.01 | 464 | 52 | 52 | 1274 | 810 |
| V4 | 678 | 678 | 45.1 | 1.6 | 0.895 | 0.02 | 433 | 0 | 0 | 651 | 218 |
| V5 | 2,406 | 2,406 | 33.6 | 27.3 | 0.753 | 0.67 | 415 | 77 | 77 | 1793 | 1378 |
| V6a | 2,299 | 2,299 | 34.1 | 26.8 | 0.749 | 0.63 | 423 | 69 | 69 | 1706 | 1283 |
| V6b | 3,540 | 3,540 | 45.2 | 45.5 | 0.705 | 0.70 | 383 | 93 | 93 | 2204 | 1821 |
| B | 2,191 | 2,960 | 34.1 | 15.9 | 0.731 | 0.32 | 654 | 107 | 59 | 428 | 0 |

### Development, 14 Dec 2021 to 11 Dec 2025 (1,003 sessions)

| Book | Net P&L mine | Net P&L theirs | Diff | Gross mine | Commission mine | Slippage mine | Gross/comm/slip diff vs report.json | Max DD mine | Max DD theirs | Sharpe mine | Worst day mine | Worst month mine | Breakeven multiple mine | Net at 2x slippage mine |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V0 | -157,157.31 | -157,157.31 | +0.00 | -82,846.28 | 12,799.82 | 61,511.20 | 0.00 | -158,293.40 | -158,293.40 | -4.90 | -1,867.63 (2025-04-10) | -8,467 (2022-05) | -1.555 | -218,669 |
| V1 | -101,349.34 | -101,349.34 | +0.00 | -52,079.85 | 8,297.35 | 40,972.14 | 0.00 | -103,002.30 | -103,002.30 | -4.03 | -1,462.09 (2022-01-24) | -5,341 (2022-03) | -1.474 | -142,321 |
| V2 | -105,028.94 | -105,028.94 | -0.00 | -54,125.46 | 8,918.55 | 41,984.94 | 0.00 | -107,188.10 | -107,188.10 | -2.81 | -2,042.86 (2025-04-10) | -9,026 (2022-06) | -1.502 | -147,014 |
| V3 | -103,610.03 | -103,610.03 | -0.00 | -55,688.03 | 8,315.10 | 39,606.90 | 0.00 | -108,419.87 | -108,419.87 | -2.69 | -1,686.67 (2022-07-18) | -8,336 (2022-12) | -1.616 | -143,217 |
| V4 | -41,895.70 | -41,895.70 | -0.00 | -17,339.81 | 4,147.21 | 20,408.69 | 0.00 | -46,978.93 | -46,978.93 | -1.07 | -2,069.78 (2022-11-01) | -7,153 (2025-08) | -1.053 | -62,304 |
| V5 | -158,752.76 | -158,752.76 | -0.00 | -84,526.52 | 12,755.46 | 61,470.78 | 0.00 | -159,992.13 | -159,992.13 | -4.94 | -1,867.63 (2025-04-10) | -8,308 (2024-07) | -1.583 | -220,224 |
| V6a | -155,336.07 | -155,336.07 | +0.00 | -82,888.08 | 12,457.09 | 59,990.89 | 0.00 | -157,356.08 | -157,356.08 | -4.83 | -1,891.75 (2025-04-10) | -9,229 (2022-05) | -1.589 | -215,327 |
| V6b | -240,999.18 | -240,999.18 | +0.00 | -132,599.97 | 18,469.83 | 89,929.38 | 0.00 | -241,324.51 | -241,324.51 | -7.53 | -2,097.50 (2025-04-09) | -11,236 (2025-04) | -1.680 | -330,929 |
| B | -158,361.04 | -158,361.04 | -0.00 | -87,930.01 | 11,981.82 | 58,449.21 | 0.00 | -161,229.23 | -161,229.23 | -4.84 | -2,060.34 (2025-04-10) | -8,377 (2022-05) | -1.709 | -216,810 |

| Book | Entries | Records | Win % all entries (mine) | Win % excl. quote-defect (report/PDF) | PF all entries (mine) | PF excl. quote-defect (PDF) | Quote-defect exits | Ambiguous records mine | Ambiguous (report) | No-quote flag mine | No-quote (report) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| V0 | 7,750 | 7,750 | 35.3 | 35.1 | 0.759 | 0.76 | 52 | 160 | 160 | 297 | 245 |
| V1 | 5,160 | 5,160 | 34.6 | 34.4 | 0.771 | 0.77 | 36 | 120 | 120 | 224 | 188 |
| V2 | 5,285 | 5,285 | 45.3 | 46.5 | 0.812 | 0.85 | 181 | 9 | 9 | 1249 | 1068 |
| V3 | 5,001 | 5,001 | 28.8 | 28.4 | 0.778 | 0.77 | 46 | 122 | 122 | 78 | 32 |
| V4 | 2,574 | 2,574 | 41.7 | 44.8 | 0.880 | 1.02 | 275 | 1 | 1 | 869 | 594 |
| V5 | 7,745 | 7,745 | 35.2 | 35.0 | 0.757 | 0.75 | 50 | 162 | 162 | 295 | 245 |
| V6a | 7,560 | 7,560 | 35.0 | 34.8 | 0.757 | 0.75 | 64 | 156 | 156 | 110 | 46 |
| V6b | 11,335 | 11,335 | 44.9 | 44.9 | 0.699 | 0.70 | 58 | 189 | 189 | 134 | 76 |
| B | 7,401 | 9,909 | 35.1 | 34.7 | 0.744 | 0.73 | 81 | 292 | 156 | 55 | 0 |

### Compounded pass (compound.json, one account through all 1,254 sessions)

| Book | Equity at the holdout line (end of dev) | Final equity 11 Dec 2026 | Final vs 100,000 | Dev return | Holdout return |
|---|---|---|---|---|---|
| V0 | 21,061.58 | 12,323.50 | -87.7% | -78.9% | -41.5% |
| V1 | 36,033.65 | 26,737.82 | -73.3% | -64.0% | -25.8% |
| V2 | 34,482.50 | 26,354.21 | -73.6% | -65.5% | -23.6% |
| V3 | 34,980.19 | 25,471.99 | -74.5% | -65.0% | -27.2% |
| V4 | 64,428.24 | 57,537.24 | -42.5% | -35.6% | -10.7% |
| V5 | 20,777.91 | 12,427.36 | -87.6% | -79.2% | -40.2% |
| V6a | 21,231.33 | 12,849.82 | -87.2% | -78.8% | -39.5% |
| V6b | 9,259.49 | 4,763.46 | -95.2% | -90.7% | -48.6% |
| B | 20,360.65 | 12,412.62 | -87.6% | -79.6% | -39.0% |

All Sharpe, worst-day, worst-month, breakeven-multiple and 2×-slippage figures above match PDF sections 3.1, 3.2, 7.1 and 7.2 to the printed decimals, for all 9 rows in both windows. The year-by-year table (3.3) matches report.json. The paired tests in section 9 also match: B − V0 is −1,203.74 (t −0.13) in development and +3,587.84 (t 0.56) in the holdout; V5 − V0 is −1,595.45 (t −0.75) in development.

## Exit pricing sample (1,800 trades)

- **Exact matches: 1,598.** Exit kind, exit minute and price rule all agree: target at its level, gap at the bar open, a stop no higher than its level, and the flatten at `flat_i`. So do the ambiguous flags.
- **Account B, 200 records:** checked for range and target price only. B's runner exits depend on EMA9/VWAP and on the other half, so I didn't re-derive them. No issues found.
- **1 daily-stop exit:** account-level, so it can't be re-derived trade by trade.
- **1 mismatch:** a rounding edge case at an exact half cent. V0 PEP on 2024-11-14 was entered at 165.00, and 165.00 × 1.013 = 167.145. The engine set the target at 167.14 because of floating point; half-up rounding gives 167.15. The trade exited at the flatten and never reached either level, so the P&L is unaffected.
- **What I couldn't check:** the quote tape isn't in the package, so stops filled at the bid can only be checked as at or below their level. All of them passed.
- **Entry fills:** 384 of 1,791 sampled entries filled above the high of their fill minute (median 4.2 bps above). Those are fills at a quoted ask above any trade print, which is conservative, not flattering. 2 filled below the low.

## QQQ buy-and-hold over the holdout

Source: the run's own QQQ prices (`meta.qqq_opens` and `meta.qqq_closes` in the shard files). I cross-checked them against the dumped QQQ bars for 11 Dec 2025, 12 Dec 2025, 15 Jun 2026 and 11 Dec 2026. No public source was needed.

- First open 12 Dec 2025: 622.08. Last close 11 Dec 2026: 640.39. **+2.94%.**
- From the previous close, 625.62 on 11 Dec 2025: **+2.36%.**
- The best book, V4, ends the holdout at −10.9%. **0 of 8 books, and neither account, beat QQQ buy-and-hold.** The "QQQ on its deployment" figures in PDF 5.1 match `holdout/report.json`.

## Discrepancies and their causes

1. **The win % and profit factor in the PDF leave out quote-defect exits, and in the holdout that removes most of the winners.** In the holdout, 17% to 68% of each book's exits are quote-defect, and nearly all of them are the 15:50 flatten (no usable quote, so they are priced at the bar's close). So V3 shows 0.3% wins and PF 0.01, V4 1.6% and 0.02, and B 15.9% and 0.32. On all entries the figures are V3 26.6% / 0.770, V4 45.1% / 0.895 and B 34.1% / 0.731. In development, V4's PF prints as 1.02, which reads as profitable trades. On all entries it is 0.880, and the book lost $41,896. P&L is unaffected. Fix: report win % and PF on all entries, or label the exclusion next to the figure.
2. **PDF 7.3's column "Exits priced from an earlier minute" holds a different count.** Its figures (for example V0: 245 in development, 1,376 in the holdout) are the report's `no_quote_priced`: stops and targets priced at their level because no quote was found. The run's own `priced_from_earlier_minute` is 0 in both windows. The column is mislabeled.
3. **Account B's no-quote count reads 0 in report.json and in the PDF, but it isn't zero.** B has 69 development and 1,357 holdout exits priced at the level (`fill_source` "level": stops and breakeven runners). B's exit path never sets the `priced_without_quote` flag, so the report counts none.
4. **Most holdout exits were priced without a quote, and PDF section 8 doesn't say so.** V0 shows the pattern: 1,248 of 1,451 holdout stops (86%) were priced at the level, against 36 of 4,360 (0.8%) in development. 420 of its 423 holdout flatten exits were quote-defect. Across all books, day-level no-bid exits are 3,602 in the holdout against 817 in development. Section 8 counts only name-day evaluation gaps (7 in the holdout, which I confirmed from data_gap.jsonl), so the missing-data section misses this. For a sell, pricing at the level or at the close is the best case (no bid below the level, no spread), so the holdout losses are, if anything, understated. The verdict stands, but section 8 should say it. The package can't show why the quotes are missing, because the tape isn't in it.
5. **Compound figures in section 9: resolved.** The first PDF gave V0 21,061.58 and V4 64,428.24 as the end of the compounded pass. Those are the equity at the holdout line: `report.json` `curves.*.compounded_final` is the development segment's end. The true end on 11 Dec 2026 is 12,323.50 for V0 (−87.7%) and 57,537.24 for V4 (−42.5%), the same as the last line of run-compound.log. The corrected PDF (544faf3e) gives both correctly, and I confirmed both. The compounded drawdowns also match: V0 −79.2% in development and −41.6% in the holdout; V4 −38.6% and −11.7%.
6. **File count:** the message said 93 files; there are 83 (above).
7. **Target rounding at an exact half cent:** 1 of 1,800 sampled (above). Immaterial.

## Not verified

- **Random-entry test:** not run, so there is nothing to check (PDF 6.2).
- **Bid prices on stops and the flatten:** need the quote tape, which isn't in the package.
- **Sizing, slot limits, cooldown and the daily stop:** these are account-level, so I didn't re-simulate whole sessions. They are checked indirectly by every P&L identity and total matching.

## Files beside this one

- `v01_2026-12-17_verification_recompute.json`: my per-book, per-window figures.
- `v01_2026-12-17_verification_exit_sample.json`: the 1,800 sampled trades with predicted and recorded exits.
- `v01_2026-12-17_verification_recompute.py`, `v01_2026-12-17_verification_exit_sample.py`, `v01_2026-12-17_verification_check_manifest.py`: the scripts. Run each with `python3 -I <script> <extracted-root> <out>`.
