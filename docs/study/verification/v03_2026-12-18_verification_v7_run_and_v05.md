# Outside check of the V7 run and the v05 study, 18 December 2026

What was checked, how, and what was found, for the V7 run on `a1bb651` and the run agent's v05 study.
The checked documents are `../v05_2026-12-18_five_year_replay_study.pdf` (25 pages) and
`../v06_2026-12-18_five_year_replay_study.pdf` (v05 with section 13, the VIX filter; 28 pages).

## The package

- One tar.gz from the box, 20,301,537 bytes, sha256 `0522f3204845a42b141a84dac5a82e2160a711ae719d9f0d0dfd12c0dba886f9`,
  downloaded into an empty folder and extracted there. Its `MANIFEST.txt` lists 62 files with their sizes and
  sha256 sums, written before packing; all 62 matched. The PDF the agent delivered is byte for byte the copy in
  the package.
- Contents: the V7 run's four shard files, `v7-report`, `v7-rows`, the merged `report`, `index` and
  `holdout/` files, `compound.json` (the published run's, copied in), the study with its charts, the run's logs,
  the one-day check, the published run's index files and the frozen rules file.

## How the figures were recomputed

- V7 and V4, per window and over five years, from the shards' `retest_rows` and V4's trades only, with the
  method of `v02_2026-12-17_verification_recompute_v7.py` (in this folder; it uses none of the repository's
  code and re-checks the retest rule from each row's stored candles): totals after costs, each year, the
  dollar drawdown of the fresh-$100,000 curve, Sharpe (daily mean / daily standard deviation x sqrt 252,
  risk-free 0, from the first tradable day), the session t, V7's fill rate, the paired V7 - V4 mean per
  signal and its t, profit factor, win rate, commission and slippage.
- Every book against the published run: the V7 run's `index.json` and `holdout/index.json` were compared,
  session by session, with the published run's. They differ only in `generated_at`; every book's P&L is
  equal on all 1,254 sessions to the cent. The A vs B paired test (t 0.56 in the holdout) matches.
- The missing minutes were recounted from the published run's bars dumps: 8,233,601 of 92,116,020
  name-minute cells, 8.938%, exactly the agent's figure. On the 100 names the run could trade each session the
  share is 3.88% (development 4.58%, holdout 1.14%); QQQ has none.
- The scripts of this pass ran in a working session whose disk is not kept; the figures they produced are
  in the v05 document, and the V7 and book figures can be reproduced with the script named above and the
  method of `v01_2026-12-17_external_verification_5y_replay.md`.

## What was found

Every P&L, Sharpe, t, fill rate, paired mean and dollar drawdown in the agent's v05 study matches. V7 fails
parts 1 and 2 of its success test (five-year total -$21,939; development paired mean +$10.76 a signal,
t 1.83) and passes part 3 per signal only (+$3.82, t 0.32, while V7's holdout total is -$8,149). V7 loses
-$15,269 before costs; 145 of its 152 holdout trades were priced without a quote.

Six errors of label or sign in the agent's v05 PDF, none in a result, all fixed in `monday/replay/study.py`
(SPEC v17 §11.14):

1. independent drawdowns as a share of $100,000 (-158%, -241%); now dollars;
2. V7's maximum drawdown printed as a gain (+17.17%, +9.13%); it is -$17,172 and -$9,127;
3. V7's ambiguous trades printed "None"; they are 0 in development and 1 in the holdout;
4. "positive holdout paired mean: yes" with no total; now the mean, its t and the holdout total;
5. the missing-minute cells described as the names each session traded, with a claim that a minute with no
   trade is rare; they are every name in the bars file, and the claim is not supported;
6. program values ("replay tree None", "seal unsealed True", "sha256 absent") and an axis value "-$9288".

The year labels on eleven charts overlapped (the first, two-session year over the next); fixed the same way.
No personal detail was found in the agent's PDF.
