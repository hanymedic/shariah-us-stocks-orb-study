# The five-year replay study

**The current version is `v07_2026-12-18_Sharia-compliant_US_stocks_five_year_auto_trade_study.pdf`** (31 pages): the v06 study rewritten as a
stand-alone research report, with an abstract, an introduction (motivation, research question and scope), an
executive summary, every method in full, a limitations section and conclusions. Every figure is the one v06
verified; no number changed. The verdict is unchanged: do not go live, and do not compound.

The earlier versions below are kept for the record.

`v06_2026-12-18_five_year_replay_study.pdf` (28 pages): `v05_2026-12-18_five_year_replay_study.pdf`
(25 pages, the independent recomputation with V7, the retest entry, beside every book) with one section added,
section 13, a VIX regime filter tested on the development window only and not adopted (SPEC v17 §11.16).
Nothing outside section 13 differs from v05. The verdict is unchanged: do not go live, and do not compound.
V7 lost least ($21,939 over five years, $8,149 in the holdout) and fails two of the three parts of its own
success test. How v05 was checked is in `verification/v03_2026-12-18_verification_v7_run_and_v05.md`.

`v04_2026-12-17_five_year_replay_study.pdf` is the study of the five-year blind replay: 1,254 sessions
from 14 December 2021 to 11 December 2026, the first 1,003 the development window and the last 251 the
holdout, opened once after the rules were frozen. All times are US market time (ET).

**Verdict: do not go live, and do not compound.** Every book (V0 to V6b) and account B lost money in
both windows. None beat QQQ on the same deployment in the holdout, and every book lost before any
slippage was charged.

How it was checked: an outside reviewer took the run's raw files as one package, checked every file
against its sha256, and rebuilt every figure from the trade records with its own scripts. It used none
of this repository's report, merge or compound code. Its notes, its scripts and its numbers are in
`verification/`:

- `v01_2026-12-17_external_verification_5y_replay.md`: the method, its figures against the run's, and
  the findings. Findings 1 to 4 are fixed in v04 and in the code (SPEC v15 §0.00 and §11.14).
- `v01_2026-12-17_verification_recompute.py` and `.json`: every per-book, per-window figure.
- `v01_2026-12-17_verification_exit_sample.py` and `.json`: 1,800 sampled exits re-derived from the
  minute bars.
- `v01_2026-12-17_verification_check_manifest.py`: the package's sha256 check.

Each script runs as `python3 -I <script> <extracted-package-root> <out>`. The package itself (about
6.5 GB) is not in the repository.

The study's own generator is `monday/replay/study.py` (SPEC v15 §11.14). The run that this study covers
ranked the 190-name pool in `universe/universe_v02_pool-190.csv`, which the PDF lists in Appendix B.

**V7, the retest entry (SPEC v16 §8.8, §11.15).** After the study the owner asked whether V4 pays too
much at the breakout. V7 is a shadow of V4 that waits for the price to come back to the opening-range high
and hold above it before buying, with V4's shares, stop and exits. Its run is a new computation on the same
tape; its success test was written down before the run. `verification/v02_2026-12-17_verification_recompute_v7.py`
recomputes its figures from the run's shards and re-checks the touch rule on every row, using none of this
repository's code: `python3 -I <script> <shard-dir> <n-shards> <holdout-start> <out.json>`.

**The study with V7 (v05).** `python3 -m monday.replay.study --v7 <v7 folder> --published <replay>` puts V7
beside every book in every table and chart, from the V7 run's `v7-rows.json`, and checks every book's
P&L per session against the published run to the cent (SPEC v16 §11.15). The v05 document is published here
only after the outside check of the V7 run.

**v05 and v06 (18 December 2026).** The V7 run on `a1bb651` (four shards) reproduced every book of the
published run on all 1,254 sessions. Its package was checked file by file and every V7 and V4 figure
recomputed outside this repository's code; they agree to the cent. The agent's own v05 PDF had six errors of
label and sign and overlapping year labels; `study.py` is fixed (SPEC v17 §11.14) and the checked documents
here are the outside reviewer's.
