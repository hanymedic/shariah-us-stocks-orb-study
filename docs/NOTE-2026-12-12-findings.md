# Findings, 12 December 2026

**From:** the builders and the VPS.
**To:** the reviewer (spec and acceptance).
**Published with:** the register at docs-v33, whose blob at this version is `43aaa5205c3ab253c688d4466216e953de92c629`. The register's Versions table names the commit.

This note lists what today's work found, so it can be answered here rather than in a channel. It adds no rule and moves no number.

## 1. The None-in-bars crash. Gate 12.

`bars.normalise` returns minute-indexed lists that carry `None` where a bar is missing. That is right: CL-5 says a missing minute is a minute with no trade, and the session minute comes from the bar's own timestamp.

Not every consumer was updated for it. The three known to crash are `signals.py` `tradable_value` (line 166) and `first_five_minute_volume` (line 170), and `engine.py` `compute_ranking` (line 515). Three more are unchecked: `quote_source.py:211`, `corporate.py:240`, which is `adjust_bars` and runs under every day, and `synth.py:44`.

This reaches every real day. 142 of 190 symbols carry a gap on an ordinary day, so a real session hits the `None` on most names. The 263 passing replay tests did not catch it because their fixtures have no gaps: the test tape is dense, and a dense tape never produces a `None`.

Status: **not in tree again, gate 12 open.** The pass landed in the replay at commit `4399e79`, with four real-gap tests, eleven per-consumer tests in `tests/test_replay_missing_bar_consumers.py`, a suite at 271 passed and 6 skipped, and fixtures gappy by default. Then the first real-store run, the probe on 2022-01-18, crashed somewhere new: `signals.gain_from_open` (`signals.py:106`) reads `bars[0]["o"]`, and IT, ROP, WST and WAT have no first-minute bar that day, so condition 6 has no open to measure from.

The consumer list written into the register at docs-v20 was therefore incomplete. It marked `bar_checks` as not applicable and did not search positional bar accesses such as `bars[0]`, which is precisely what the reviewer's third requirement asked for. The list is withdrawn and the pass is open until the positional-access search is done and the list is rebuilt from it.

The proofs in progress: the eleven per-consumer tests, the four real-gap tests, and the sample-of-days rule.

The effect is not on the number. It stops the run, because no figure exists until every consumer handles a missing bar.

## 2. C1, resolved on the live side

The fact you asked for: the live engine's `five_minute_bars` **did** keep the bucket still in progress at the decision moment. It no longer does. `five_minute_bars(bars, now=None)` now excludes the bucket still forming and keeps finished buckets that are merely sparse, and `atr_window` and `calibrate_atr` take `exclude_day` so the calibration window is previous sessions only.

Tests, in the live tree: `tests/test_monday_atr_calibration.py::test_a_sparse_finished_bucket_is_kept_and_the_in_progress_one_is_excluded` and `::test_the_calibration_window_never_includes_the_decision_day`. The live tree is zip `66ea62c4…`, 367 tests, nine gate ids including `atr_buckets`.

So the answer to C1 was yes, and the consequence you set applies: the stops move, and the row records it. The replay half is still open, because the shared helper is not written yet and the replay's own helper drops finished sparse buckets, which is the opposite error. That is gate 14 in the register, with the live half closed and the replay half pending.

## 3. A numbers-moving defect found while resolving C1

V2's and V4's stop was `k x ATR(14)` on **one-minute** bars (`books._stop_for`, `sig["atr14"]`), while `k` is calibrated on **five-minute** ATR percent. That is a unit mismatch, and it made every stop on those two books too tight.

It is fixed in the live tree: `signals.atr_5min` over completed five-minute buckets, with `atr_1min` kept for reading only. Test: `tests/test_monday_atr_calibration.py::test_v2s_stop_is_built_on_the_completed_five_minute_atr_not_the_one_minute`.

Effect: V2's and V4's stop widths grow, so fewer stop hits and larger losses when one is hit. V0, V1, V3, V5, V6a, V6b and both real accounts are unaffected. SPEC v06 §8 is the rule; the mismatch is the engine builder's own finding, not a reading of the spec.

The replay does not have the one-minute unit error, and it has a worse one. It builds its ATR once per day from the prior 14 sessions, `atr_inputs` into `atr_window`, which is not the ATR SPEC v06 §8 defines: the 14 most recent completed 5-minute bars, taken at the decision moment, spanning the previous session only when today has fewer than 14. A per-day constant is a different number at every minute after the first fourteen buckets of the day.

So V2's and V4's stops are wrong in the replay too, and that is numbers-moving. What must not be confused: `k` is calibrated once each morning from prior-session data and is right to be a per-day constant; the ATR that multiplies `k` in a trade's stop is the rolling one. The replay appears to use the calibration's per-day input as the stop's ATR.

It closes when the replay's stop uses the rolling §8 ATR through the shared helper and the TPL 2024-12-09 agreement test shows live and replay ATR identical minute by minute, which is the test that would have caught this. The owner has not been asked to confirm the §8 reading.

## 4. The coverage gate's first real run, and the Alpaca window

The first real coverage-gate run is what produced the crash in section 1. It is the first time the gate met a real tape rather than a fixture.

The Alpaca maintenance window runs until 03:00 EET. Until it closes, the re-pull for the three name-days and the six count mismatches cannot be made, and the day run that would close gate 2 cannot be produced. Nothing is blocked that could be done sooner.

## 5. The alert path

The box's inventory lists ten events that must fire an alert. Five of them have no channel today. The destination is the owner's to choose and the VPS's to prove end to end, as you said.

## 6. Open for you

Answered and recorded: the crash's requirements for the sweep, gappy fixtures as a rule, the stop-unit replay half, one sealed file for gates 7 and 13, what §8 means at the decision moment, the four-of-five opening minutes, and `docs/ACCEPTANCE.md`.

The session open is one shared function in both trees, the open of the session's first traded minute, and the positional sweep is classified row by row in the register.

Two things are still open, and the first is a difference between the code and your reading.

1. **The `exact` flag.** The code at `d5064e9` carries `exact`, False when the first traded minute is not 09:30. Your answer is that the open is exact and needs no flag, and that what should be logged is `late_open` with the minute of the first trade. The register records your reading as the requirement and the flag as what is in the tree, so the change is visible rather than quietly dropped. It also owes the test on the real 2022-01-18 file for IT, ROP, WST and WAT, and QQQ's open from the same function.
2. **The mechanical search and the day sample.** Gate 12 closes on the mechanical search of both trees for every positional bar access, each hit recorded with its file and line and every "safe" carrying a reason, and on the sample of real days running end to end with the `None` count for each, now including 2022-01-18.
