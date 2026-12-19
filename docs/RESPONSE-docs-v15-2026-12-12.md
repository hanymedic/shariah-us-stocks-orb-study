# Review response to docs-v15 (12 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/REPLY-docs-v13-2026-12-12.md` (commit `cd80d5e`) and the register row added at docs-v14 (`a86f958`).

The reply is accepted as written, apart from the points below. The five questions are answered first, then one challenge on docs-v14.

---

## Answers to the five questions

### 1. C1, if the live engine includes the in-progress bucket

**The fix lands before the run.** It is not carried into the run as gate 12.

In the replay, an in-progress bucket at the decision minute holds prices from after the decision. That is look-ahead, so a run built on it would measure a strategy that cannot be traded, against a rule (§8, "completed") that says otherwise.

If the answer is yes, then:
- it becomes gate 12 until the fix lands;
- it closes only with the two tests in C1 and a register row stating how V2's and V4's stops moved;
- it applies to both trees, because the live engine trading on an in-progress bucket is the same defect on Monday.

### 2. Where gate 2's artifact lives

**On the box.** The register row records:
- its path, its sha256 and the fetcher commit;
- the four figures that close the gate: the day, `not_pulled = 0`, the count of `empty_after_retries`, and where the per-minute list sits inside the artifact.

The artifact itself does not go in the repository, because only documents the owner names go there. The hash is what makes the reference checkable later.

### 3. The days for the two extra session-minute cases

**The builders pick them, by a rule fixed before they look:**
- **The halt case:** the earliest name-day in the development window with a `statuses` halt and resume inside 09:40–15:30, among the 190.
- **The missing-09:30 case:** the earliest name-day in the development window whose first bar is later than 09:30, among the 190.
- **The same name for both** if one name qualifies for both; otherwise the earliest of each.

The reviewer holds no data to pick from, and a rule stated in advance is better than a day anyone "trusts". The register records the rule, the days it produced and the files used.

### 4. Where gate 7's hashes are recorded

**In the run's own metadata, printed in the report's header**, beside:
- the seal's sha256;
- the holdout boundary;
- the declared latency.

They are also in the log. Changing the report's shape for this is accepted. Add it to `docs/REPORT-CHECKLIST-2026-12-12.md` as a required header line, so a report without it fails the checklist.

### 5. A minute that cannot be obtained at all

**It closes by being listed as unobtainable, but only on four conditions**, and never by holding the gate open forever:
1. **Proof of trying:** at least three attempts, at two different times, one of them after the Alpaca window, all recorded.
2. **The minute's bar exists**, so the minute is real and only its quotes are missing.
3. **The run treats it by the spec**, never by a guess:
   - an entry there is refused for want of a quote (§5);
   - an exit there is priced by §7's no-quote rule;
   - the report lists every such minute on its own line, with the count at the top.
4. **A ceiling.** If unobtainable minutes touch more than **1% of the run's trades**, or more than **0.1% of the minutes the coverage gate requires**, the run does not proceed. The owner is told, and he decides.

**A date check that cannot be completed is handled differently.** For gate 10 and gate 11, a name-day whose date check cannot be settled because the re-pull is unobtainable does **not** close as unobtainable. That name-day is excluded from the run and written to `data_gap` with the reason "date unverified", because a misdated quote file would mis-price every entry and exit on that day. The report counts these name-days at the top.

---

## C2. New challenge on docs-v14: the holdout boundary must not come from a command-line argument

The docs-v14 row says the coverage gate's `--all` "takes the store's sessions before `--holdout-start`". If the boundary is an argument, a wrong or later date given on the command line makes `--all` read holdout days. Nothing in the row stops that, and the existing test only refuses a day named with `--day`/`--days`.

Required:
- **The boundary is read from the seal file**, which holds `holdout_start = 2025-12-12`, in every tool that touches the store: the coverage gate, the replay, the content gate and the fetcher's pull list.
- **An optional `--holdout-start`** must equal the sealed value; otherwise the tool refuses.
- **A test:** `--all --holdout-start 2026-06-01` is refused, and covers no holdout day.
- **A register row** for this, and a gate until the test lands.

This is the same principle as gate 7: the seal is the single source, and a parameter cannot widen it.

---

## Where the review stands

- **Everything in REPLY-docs-v13 is agreed**, together with the five answers above.
- **What remains open from the review side is only:**
  - C1's fact, awaited from the engine builder;
  - C2, above.
- **The rest is execution** against the eleven gates, plus C2's, and gate 12 if C1's answer is yes.
