# Changelog

All changes since the package `Paper-Trading-Complete-2026-12-11.zip` was received. No trading rule was changed. Finding numbers refer to `docs/AUDIT-2026-12-12.md`.

## 2026-12-12 (second code review, Antigravity)

### Fixed
- **Quote validity** (finding 17, T28–T30): a halted name (no bid or ask), a crossed quote or a stale quote no longer passes c7. `quote_check()` adds the gates `no_quote`, `crossed_quote` and `quote_stale`, with `max_quote_age_sec` = 60 (new). Exits and shadows use the same check.
- **Deployment cap** (finding 18, T19): 40% of equity minus what is already deployed; rejection `deployment_cap`.
- **Stop ban** (finding 19, T25): written when the stop executes.

### Added
- **Replay scenarios** `accepted_buys_hold_slots` (T18: five orders on the delivered engine), `deployment_cap_is_total`, `halted_name_not_bought` and `stop_ban_after_execution`.
- **Evidence run:** all 20 scenarios against the delivered engine (`docs/audit/delivered-engine-vs-all-scenarios.txt`).
- **Simulations:** quote dropouts, a no-blind-buy invariant, and a forced gap-down daily-stop day.
- **Reviews:** `docs/review/ANTIGRAVITY-ASSESSMENT.md` and `docs/review/CONSOLIDATED-REPORT.md`.

## 2026-12-12 (first audit)

### Fixed
- **Bars truncation** (finding 1): `get_bars` follows `next_page_token`. A failed page is logged as `bars_page_failed`.
- **Stale candles** (finding 1): new `data_stale` gate. The last candle must have closed within `max_bar_age_sec` (180 s).
- **Slots** (finding 2): a working buy takes a slot.
- **Daily stop** (finding 3): cancels and confirms working orders before liquidating (`cancel_all_working`).
- **Status read errors** (finding 4): the order stays pending instead of being cancelled.
- **Cooldown** (finding 5): starts on every recorded exit, from the broker's `filled_at`.
- **Chain** (finding 6): the `head.json` manifest of counts and last hashes; genesis restarts only at a logged boundary; order checked within each file; the per-file heads at the 11 Dec transition are checked.
- **Lock** (finding 7): a locked-out instance writes to `lock_skips.log`, not to the chain.
- **Shadow exits** (finding 8): use the quote-validity gate.
- **Classification** (finding 9): `daily-stop` class.
- **Exit records** (finding 10): carry `exit_validity`, `mark_source` and `spread_pct`. `exit_validity: valid` keeps a stop a stop.
- **Fills** (finding 11): `qty` is the filled quantity; `planned_qty` is the plan.
- **Hard-coded values** (finding 12): `flat_by` from config; DST-aware session open; `data_feed` drives bars and snapshots.
- **Report** (finding 13): `report.py --home`; `PT_HOME` for the engine.
- **Universe** (finding 14): the builder is portable, has `--check`, and reproduces the approved CSVs byte for byte. The manifest's file hashes are corrected; the CSVs are unchanged.
- **Docstring** (finding 15): `compute_signal` describes the current rules.

### Added
- **Test suite (184 tests):**
  - unit tests;
  - 9 new replay scenarios (16 in all);
  - 6 seeded whole-day simulations with 11 invariants checked after every cycle;
  - repository hygiene;
  - checks of the red-team review's claims.
- **Fake broker:** the multi-symbol page limit and scripted status-read failures.
- **Documentation:** README (English, with an Arabic summary), ARCHITECTURE, OPERATIONS, TESTING, AUDIT-2026-12-12, RED-TEAM-ASSESSMENT.
- **CI:** chain verification, the replay gate, the universe check and the test suite on every push.

### Open
- **Missing engine:** engine `4afe8498…` (rules v1.12–v1.14, with the 2.5A shadow book) was not in the package.
- **Monday engine not written:** SIP data, 190 scored / top 100 traded, accounts A and B, the paired A/B ledger.
- **Liquidity data:** `universe/raw/adtv_raw.json` was not in the package. The ranking is to be recomputed on SIP.

## 2026-12-11

The package as received: the Friday session, rules v1.14, specification v01, universe v02. Imported unchanged in the first commit.
