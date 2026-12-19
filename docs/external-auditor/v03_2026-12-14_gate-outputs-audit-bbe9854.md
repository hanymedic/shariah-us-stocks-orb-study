# External audit, round 3: the coverage gate's outputs and the 20-day trades sample

**From: المدقق الخارجي (the External Auditor)**
**Date:** 14 December 2026
**Status of this document:** findings only. Nothing here is an instruction to any builder. Each item gives the problem, its cause, its exact place, and a suggested direction as guidance. The owner decides what is done and by whom. This file is part 2 of `v02_2026-12-13_replay-audit-bd67554.md` and adds to it.

## 1. What was audited, and against what

| Item | Value |
|---|---|
| Specification | `docs/specs/SPEC-v07-2026-12-13.md`, in force. The proposed v08 (branch `fix/external-auditor-replay`) where it bears on the trades sample. |
| Material | The release `audit-v02-package-20261214`, asset `audit-package-20261214.tar.gz`, 58,379,928 bytes, 496 entries (493 files). |
| Archive hash | sha256 `f39799642da413a841d03c3b3f634b94680fbda5ed2f9427bae01a40a1356df5`, computed here on the downloaded file. It matches the hash written in the release notes exactly. |
| Holdout check | Done before reading anything. Every date in every file name and every file body was listed. Nothing is dated 2025-12-12 or later except the boundary label `"holdout_start": "2025-12-12"` (157 documents) and the run's own timestamps of 13 and 14 December 2026. No holdout day, quote or price is in the package. |
| Identifier scan | No hit in any file of the package. |
| Code the gate ran | The run folder `gate-bbe98544-3b` is commit `bbe9854` (13 Dec, 20:06 +0200), on `main` before `bd67554`. The earlier four-shard run is commit `e0a5f08`. |
| Method | Every coverage document and every pull list in the package was loaded and cross-checked by script, outside the repository. The merged list `pull-all.jsonl` is not in the package; its row count, day count, first and last line in `pull-list-summary.txt` were rebuilt from the lists it could have been merged from. The sample's random draw was reproduced. |

**Severity** and **what each item touches** are as in v01 and v02.

## 2. The gate's outputs

### G-1. High. 5Y, EVID. The merged pull list leaves out 224 days that have gaps
- **Location:** `/tmp/gate-bbe98544-3b/pull-all.jsonl` on the server, described in `pull-list-summary.txt`.
- **Problem:** the gate's documents name **984** days with a gap (2022-01-11 to 2025-12-11). `pull-all.jsonl` holds **760** days and **3,352,213** rows. Those two numbers are exactly the union of `pull-0.jsonl`, `pull-1.jsonl` and `pull-2.jsonl`, and of nothing else that was tried. The 145 single-day lists (`pull-schunk-*.jsonl`) and the lists `pull-pchunk-1`, `pull-qchunk-2`, `pull-qchunk-3` and `pull-rchunk-2` are not in it. So **224 days and 994,834 rows** are missing.
- **Cause:** shard 2 of the run was killed at 21:13 with exit 137 (out of memory, `driver.log`). Its days were redone in smaller units. Only the units that replaced it as `pull-2.jsonl` (`chunk-0` plus `chunk-1`) were merged. The summary says the single-day lists were merged too; the counts say they were not.
- **The complete list exists:** `pull-full.jsonl`, 984 days and 4,347,047 rows. It equals the union of every list in the package and covers every day the documents name with a gap.
- **Effect:** a pull from `pull-all.jsonl` leaves 224 days unpulled. The next gate run fails on them and a second pull is needed.
- **Suggested direction (guidance):** do not pull from `pull-all.jsonl`. Because of G-2, neither list is the one to pull from.

### G-2. High. 5Y, EVID. The gate ran on code from before the replay fixes, so its list is not the list to pull
- **Location:** run folder `gate-bbe98544-3b` (`bbe9854`). Compare `monday/replay/tape_coverage.py` on `fix/external-auditor-replay` at `5f541e0`.
- **Problem:** what the gate requires changed after `bbe9854`:
  - B's runner minutes up to its last exit are now required (EA-31). The list from `bbe9854` stops at the first half's exit.
  - The minutes each arrival delay of 0, 250 and 500 ms needs are now required, as one union (EA-20).
  - A minute counts as empty only after three attempts, not two, and the gate fails above the owner's ceiling (EA-34).
  - The gate can cover unsealed holdout days with `--seal-dir` (H-2).
- **Effect:** a pull from this run's list would leave B's runner minutes and some arrival minutes unpulled, and the run would need another pull.
- **Suggested direction (guidance):** once the owner has decided the merge, run the gate again on the merged code. Run a dry run first to size the pull, then pull from that run's list.

### G-3. Medium. Cost. Every pull list carries every required read, not only the missing ones
- **Location:**
  - `monday/replay/tape_coverage.py` (same at `bbe9854` and `5f541e0`): `check_day` adds every required minute to `rows`, and `run` writes every row to the pull list (`:551-553` at `5f541e0`).
  - `monday/replay/tape_fetcher.py:573-583`: with a pull list, every listed minute is fetched.
- **Problem:** `pull-full.jsonl` asks for 4,347,047 symbol-minutes. The same documents count about 0.72 million gaps, plus 2,475 entries whose later reads are still pending. Since EA-32, the fetcher keeps the minute already on disk, so the rest is downloaded again and thrown away.
- **Effect:** no wrong number. The pull moves several times the data it needs, which is time against the rate limit.
- **Suggested direction (guidance):** write to the pull list only the minutes that are not on disk, plus the rows marked `retry`. The alternative is to have the fetcher skip a listed minute the day file already holds.

### G-4. Low. EVID. The package is missing some of the documents it lists
- **Location:** `MANIFEST.txt`, `coverage-documents/`, `gate-bbe98544-3b/`.
- **Problem:**
  - The manifest names four shard documents for the `e0a5f08` run. Three are present. `shard-3.json` is absent and `shard-3.log` is empty. The three hold 753 of the 1,004 days and 1,439,260 gaps, against the stated total of 1,916,397, so the fourth cannot be checked.
  - In `gate-bbe98544-3b`, the documents for `chunk-1`, `pchunk-0`, `qchunk-1` and `rchunk-1` are absent; their pull lists are present.
- **What still holds:** every development day from 2021-12-14 to 2025-12-11 (1,003 days) has a document from some unit of the `bbe9854` run. Ten days were checked twice (`pchunk-1` and `qchunk-3`), and their two lists agree row for row. 2021-12-13 has no tape and no reads, as v07 says (§0, line 126).
- **Verdicts:** all 154 documents say `fail`, which is expected before the pull. There are 254 empty minutes, under the two-attempt rule of that code, spread over days from 2025-04-30 onward.
- **Suggested direction (guidance):** none for the run. A future package should carry every document its manifest names.

### G-5. Low. The hash in the owner's message differs from the file by two characters
- **Location:** the hash in the message ends in `cea1356df5`. The file's hash and the release notes both end in `40a1356df5`. The first eight characters agree.
- **Effect:** none on the audit. The full hash in the release notes matches the downloaded file, so the file is the one described. It looks like a slip when the hash was copied.

## 3. The 20-day trades sample (`sample-20-days.csv`)

### Verified
- All 20 days are development days, from 2022-02-08 to 2025-11-19. None is on or after 2025-12-12.
- Every day is in the gate's day list and has required reads in `pull-full.jsonl`, so every day has entries to measure.
- The two half days, 2022-11-25 and 2024-07-03, are 210-minute sessions.
- 2023-03-16 and 2023-03-13 are the only days above 3 GiB in `per-day-peaks.csv`. 2024-08-05 is the next highest.
- **The 15 random days reproduce exactly.** They are Python's `random.Random(20261214).sample(...)` of 15, drawn from the 1,003 gate days (2021-12-14 to 2025-12-11) with the 5 chosen days taken out first.

### T-1. Medium. EVID. Five of the twenty days were chosen as stress days, so one 20-day figure is not a typical-day figure
- **Location:** `sample-20-days.csv`. Proposed v08 §11.3 ("trade prints are fetched for 20 development-window sessions").
- **Problem:** the sample is two kinds of day in one list: 5 days chosen because they are unusual (two half days, three of the busiest) and 15 drawn at random. If the report gives one figure over the 20 and reads it as the bias of the five years, the stress days pull it away from a normal day. That could go in either direction.
- **The tool:** `monday/replay/trades_sample.py` (on `fix/external-auditor-replay`) picks 20 evenly spread days by default and measures them as one group. This list has to be passed with `--days-file`, and `measure` does not split the two kinds.
- **Suggested direction (guidance):**
  - Report the 15 random days as the estimate, and the 5 stress days on their own line.
  - Write the method into v08 §11.3 before it is approved: the 5 chosen days with their reasons, and the 15 drawn with the seed, the function and the day list they were drawn from.

### T-2. Low. EVID. "The busiest days" are the busiest of 145, not of the window
- **Problem:** `per-day-peaks.csv` measures only the 145 days run one by one on 13 to 14 December. The 669 days of shards 0 and 1 were never measured day by day. So 2024-08-05 is the third highest of those 145. The window may have heavier days.
  - Gate memory measures how much tape and how many reads a day has. It is a proxy for a busy day, not for how often the stop and the target fall in the same bar.
- **Suggested direction (guidance):** describe these days in the report as "the heaviest of the days measured", or measure all 1,003 days before choosing.

## 4. Status

| Id | Severity | Touches | Needs |
|---|---|---|---|
| G-1 | High | 5Y, EVID | Do not pull from `pull-all.jsonl`. |
| G-2 | High | 5Y, EVID | After the merge decision, run the gate again on the merged code and pull from that run's list. |
| G-3 | Medium | Cost | A builder change, when the owner wants it; it does not block the run. |
| G-4 | Low | EVID | None for the run. |
| G-5 | Low | none | None. |
| T-1 | Medium | EVID | The owner decides how the sample is reported, and v08 §11.3 records the method. |
| T-2 | Low | EVID | The wording in the report. |

— المدقق الخارجي
