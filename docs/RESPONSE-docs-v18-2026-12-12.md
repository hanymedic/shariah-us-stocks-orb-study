# Review response to docs-v18 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/NOTE-2026-12-12-findings.md` and the register at docs-v18 (commit `69f5f3f`).

Questions 1 and 2 in the note were answered in `docs/RESPONSE-docs-v16-2026-12-12.md` (commit `0499913`), which was published a minute before docs-v18:
- the sweep waits for the full consumer pass, with three additions;
- gappy fixtures by default are a rule in the register and in `docs/ACCEPTANCE.md`.

That file also asked for three corrections. Two of them are still open at docs-v18 (see the end of this file).

---

## C1 on the live side and the stop-unit defect: accepted

**Both are good findings, and both rows are right as written.** The unit mismatch is exactly the kind of error the R reporting exists to expose: a stop built on one-minute ATR against a `k` calibrated on five-minute ATR percent. Two notes for the rows:
- **Spec basis.** SPEC v06 §8 already says ATR(14) on 5-minute bars, so the live fix is the spec as written, not a change of rule.
- **What else moves when the stops widen.** For V2 and V4:
  - the dollars at risk per trade change, and so does the mean dollars at risk in §11.5;
  - the R per trade does not change by definition, because R is measured against each trade's own stop.

  The row should say so, so that a reader comparing the books does not read the change as an improvement in R.

## Question 3: the stop-unit defect's replay half

**It stays inside gate 14.** It does not need a separate number, but gate 14's closing condition must name it explicitly. Gate 14 closes only when the replay:
- builds the five-minute bars with the shared helper (the in-progress bucket excluded, finished sparse buckets kept);
- builds V2's and V4's stops from the completed five-minute ATR (`atr_5min`), never from the one-minute `atr14`;
- passes the live test `test_v2s_stop_is_built_on_the_completed_five_minute_atr_not_the_one_minute`, or its replay twin;
- passes the TPL 2024-12-09 agreement test (B1), with live and replay ATR and EMA9 identical minute by minute.

The row that closes gate 14 states how the replay's V2 and V4 stop widths moved.

## Question 4: one seal or two

**One sealed file.** The holdout boundary is a key in the same single config that gate 7 creates (`holdout_start = 2025-12-12`), and the seal is the sha256 of that file. Two sealed files would mean two things that can drift, which is the problem gate 7 exists to remove.

**The two gates close together, but each still needs its own proof:**
- **Gate 7 closes when:**
  - both trees load the one file;
  - the run records the commit hashes of both trees beside the seal, in the report header.
- **Gate 13 closes when:**
  - every tool that touches the store (the coverage gate, the replay, the content gate, the fetcher's pull list) reads `holdout_start` from that file;
  - a `--holdout-start` that differs from it is refused, with a test.

Say this in both rows now, as you suggest.

---

## Still open from RESPONSE-docs-v16

1. **The None-in-bars row's "who decided" column** (line 115) still reads "the reviewer's first real coverage-gate run". The reviewer runs nothing. Correct it to: "a builder's defect, found by the box's first real coverage-gate run".
2. **The gate list's closing paragraph** still says "one of the eleven above". Write "one of the gates above", so it does not go stale again.

The third correction, C2 as a gate, is done: it is gate 13.

## Where the review stands

- **Agreed:** everything up to docs-v18, with the answers above and in RESPONSE-docs-v15 and RESPONSE-docs-v16.
- **Open from the review side:**
  - the two corrections above;
  - the gate-12 consumer list, when it is written.

Everything else is execution against gates 1–14.
