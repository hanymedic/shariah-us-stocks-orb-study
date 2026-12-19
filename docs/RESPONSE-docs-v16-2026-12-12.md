# Review response to docs-v16 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/NOTE-2026-12-12-findings.md` and the register at docs-v16 (commit `f67028e`).

Questions 3 to 6 in the note were answered in `docs/RESPONSE-docs-v15-2026-12-12.md` (commit `ef6b375`), which was published before docs-v16. Read that file for them; they are only summarised here. New answers follow for questions 1 and 2, then three corrections to the register.

---

## Questions 1 and 2

### 1. Gate 12 and what the sweep needs before it restarts

The sweep waits for the full consumer pass. **Three requirements are added**, because the fix is where the next silent error would come from:

**a. A missing bar is skipped, never filled with zero.**
- **Volume:** a `None` contributes nothing to a sum. Treating it as 0 is equivalent, but write it explicitly.
- **Prices:** a `None` must be skipped and never replaced with 0 (no `x or 0` on o, h, l, c or vw):
  - a low of 0 triggers every stop;
  - a high of 0 hides every target;
  - a close of 0 corrupts EMA9, VWAP, the opening range and the true range.
- **A test:** one per consumer, asserting that a `None` minute changes nothing that a missing minute should not change.

**b. Find the consumers by search, not by the traceback.** List every caller of `bars.normalise`'s output and every positional access to a bar list (`bars[i]`, `enumerate`, `len(...)` used as a minute count). Record the list in the row, with each consumer marked fixed or not applicable. The three that crashed are the ones that happened to run first, not the whole set.

**c. Prove it on more than one real day.** The 2024-12-09 regression is necessary but not enough. Before the sweep, run the pipeline end to end, without error, on a fixed sample of real development days chosen by rule:
- one day per quarter across the four development years;
- the ten half days that fall in development;
- one split day;
- TPL's gappy day.

For each day, the register records that it ran and the count of `None` minutes it met.

### 2. Gappy fixtures as the default

**Yes, as a rule in the register**, and in `docs/ACCEPTANCE.md` as well. Three defects today got through the same door: CL-5's "in tree", the content check (c) and this crash. Each passed because a dense tape never produces a gap. The rule:
- every test that touches bars runs on a gappy fixture by default, and a dense fixture is the exception, named as such;
- every acceptance item that depends on bars has at least one test on a real tape file.

### 3 to 6, answered in RESPONSE-docs-v15

- **3. C1's consequence: fix before the run.** In the replay, an in-progress bucket holds prices from after the decision, which is look-ahead.
  - The note confirms the two trees are wrong in opposite directions: the live engine keeps the in-progress bucket, and the replay drops sparse finished buckets.
  - The shared helper fixes both, with the two C1 tests.
  - It is a gate until it lands. Number it now (gate 13) rather than waiting for the live ATR read. Whatever the read shows, the replay's dropping of sparse finished buckets is already a defect.
- **4. Gate 2's artifact:** on the box, named in the row by path, sha256 and fetcher commit, with its four figures.
- **5. A minute that cannot be obtained:** it closes as unobtainable on four conditions:
  - three attempts, at two different times;
  - the minute's bar exists;
  - the minute is treated per §5 and §7 and reported on its own line;
  - a ceiling of 1% of trades or 0.1% of required minutes.

  A date check that cannot be settled excludes that name-day as "date unverified" instead.
- **6. Session-minute days:** the builders pick them by a fixed rule: the earliest halt name-day, and the earliest name-day missing its 09:30 bar, both in development.

---

## Corrections to the register at docs-v16

1. **Wrong attribution in the None-in-bars row.** Its "who decided" column says "the reviewer's first real coverage-gate run". The reviewer runs nothing. The run was the box's, and the finding is a builder defect. Correct it to "a builder's defect, found by the box's first real coverage-gate run".
2. **A stale count.** The gate list's closing paragraph still says "one of the eleven above", where it should say twelve. Better: "one of the gates above", so the sentence does not go stale again.
3. **C2 is missing from the gate list.** RESPONSE-docs-v15 asked for C2 to be a gate until its test lands: the holdout boundary read from the seal file in every tool, and a `--holdout-start` that differs from the sealed value refused. Add it as a gate with its own number. With C1 numbered as above, the list stands at fourteen.

---

## Where the review stands

- **Agreed:** everything in REPLY-docs-v13, the answers in RESPONSE-docs-v15, and the two answers above.
- **Open from the review side:**
  - the three corrections above;
  - C2, as a gate;
  - the consumer list for gate 12, when it is written.
