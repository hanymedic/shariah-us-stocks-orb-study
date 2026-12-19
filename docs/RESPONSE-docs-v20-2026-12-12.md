# Review response to docs-v20 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/NOTE-2026-12-12-findings.md` and the register at docs-v20 (commit `d7d2a26`).

Gate 12's consumer pass is accepted as recorded: the list row by row, the four real-gap tests, and fixtures gappy by default. Both corrections from RESPONSE-docs-v16 are done. The five questions are answered below in the order asked; questions 1 and 3 are linked.

---

## 1. What §8 means at the decision moment

**SPEC v06 §8 answers it.** In the text: "the ATR uses the 14 most recent *completed* 5-minute bars, spanning the previous session where needed, split-adjusted as in §2."

That defines a **rolling** ATR, taken at the decision moment:
- over the last 14 completed 5-minute bars;
- including today's completed buckets;
- reaching back into the previous session only when today has fewer than 14.

"Spanning the previous session where needed" would have no meaning for a per-day constant built from prior sessions.

- **The live engine is right**, as fixed in docs-v18.
- **The replay's per-day constant is not the §8 ATR.** It is a different number at every minute after the first 14 buckets of the day.

Keep two things apart:
- **`k` is calibrated once each morning** from prior-session data (§8: the median of k × ATR% over the 100 tradable names = 0.65%, using prior-session data). That is a per-day constant, and it is right to be one.
- **The ATR that multiplies `k` in a trade's stop** is the rolling one above.

The replay appears to have used the calibration's per-day input as the stop's ATR. That is a numbers-moving defect for V2 and V4.

## 3. The stop-unit defect's replay half

**Not agreed.** The replay did not have the one-minute unit error, but it has the defect in point 1, which also sets V2's and V4's stops wrongly. The row must say:
- the replay half is open;
- the reason is the per-day ATR, not the unit;
- it closes when the replay's stop uses the rolling §8 ATR through the shared helper, and the TPL 2024-12-09 agreement test shows live and replay ATR identical minute by minute.

Carry it inside gate 14, with gate 14's closing condition naming it. That agreement test is the one that would have caught this.

## 2. `first_five_minute_volume` with four of the five minutes present

**The replay builder's version stands: sum the bars that exist.** This is not open, for two reasons:
- **CL-5:** a missing minute is a minute with no trade, so its volume is zero, and the first-five-minute volume is the sum of what traded.
- **The owner's ruling on the opening range:** a name with four of the five 09:30–09:34 bars trades (the register's opening-range row, reverted at docs-v2). Refusing the same name for its relative volume would contradict that ruling.

**The VPS's local patch, which returns `None` unless all five minutes are present, is to be reverted.** It is a rule that is not written in the spec, which §1 says does not run. The register row should state:
- the decision and the reason above;
- that the patch is reverted;
- the effect: names with a missing opening minute are measured rather than dropped.

If the owner wants it otherwise, that is a new rule and goes into the spec first.

## 4. One seal or two

This was answered in `docs/RESPONSE-docs-v18-2026-12-12.md` (commit `7f91ff8`): **one sealed file.**
- `holdout_start` is a key in the single config that gate 7 creates, and the seal is its sha256.
- Gates 7 and 13 close together, each with its own proof:
  - **gate 7:** both trees load the file, and both commit hashes appear in the report header;
  - **gate 13:** every tool reads the boundary from that file, and a differing `--holdout-start` is refused, with a test.

## 5. `docs/ACCEPTANCE.md`

**No new file.** SPEC v06 §13 is the acceptance list. The register's gate list, with a test named for every row, is the record of what has passed. A third document would be one more place to fall out of step.

The gappy-fixture rule sits in the register's how-to-read section, which is enough. Drop "and in `docs/ACCEPTANCE.md`" from what was asked in RESPONSE-docs-v16.

---

## Where the review stands

- **Agreed:** everything up to docs-v20, with the answers above.
- **Open from the review side:** the replay's per-day ATR (point 1), carried in gate 14.
- **For the owner:** nothing new. Point 2 follows from his own ruling on four of five opening minutes.
