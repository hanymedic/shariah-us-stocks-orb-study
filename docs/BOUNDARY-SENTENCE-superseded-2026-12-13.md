# The boundary sentence, corrected

For the report's verification paragraph. Covers `f3b465a`, the tree the report header names. Every claim
below is either a run I made or a run the previous reviewer recorded and I reconciled.

---

Independently reviewed through `f3b465a`, the tree this report's header names, in two modes. The whole
suite was run to completion at `b95397f`: 800 tests, 772 passed, 28 skipped, 0 failed. From `40af4e2` to
`f3b465a` every fix was reviewed as code and every new test was required to fail at the previous head with
its rule reverted: the seven fixes at `40af4e2`; `3e46019` (L34, L35b) read as code with its six tests run
but not the full suite; the six commits to `9e916ea`, whose four fixes were verified against `3e46019`; the
fetcher's four fixes at `195a1e5`, with all seven of their tests failing at `9e916ea`; `0dba6bf` (L36,
L36b, L37, L38, L39), whose tests fail at `195a1e5`; `09fb465` (R3, R4, R5, R6), six of seven tests failing
at `0dba6bf`, with the daily-stop, condition-7 and short-day-flatten fixtures each proved by mutating the
rule behind it; `baacd1a` (R7, the latency refusal, the three notes), all five R7 tests failing at
`09fb465`; `dd3a7ef` (L25) and its follow-up `9168036`, whose two-session test fails at `baacd1a` and fails
again when the population is reverted to the trading days; `4436535` (GR-1), whose window, flatten and
quote-defect tests each fail when the rule behind them is reverted; `81aeb36` (GR-3), read as code with its
deadline and runner tests run; and `f3b465a`, a comment beside the field list it describes.

Two limits belong with that, and they are not small ones. The day simulation, 73 tests and about eight and
a half minutes, was run to completion in nine batches at `b95397f` and has not been re-run at any later
head, so no whole-day invariant test covers the fixes that came after it. And the counts reconcile exactly:
446 passed plus 300 passed plus the two L25 tests is the 748 passed with 28 skipped measured at `dd3a7ef`,
so the figures above are one run counted in parts, not two independent runs.

A passing suite is not evidence that a defect is absent. At `40af4e2` the suite passed with seven defects
that blocked the run, and in this pass three tests passed while their subject was broken: L25's first
end-to-end test failed only because a column header did not exist yet and passed with the defect restored;
the condition-7 stub test kept passing after its entry window went empty; and the GR-1 half-day test
returned nothing at any minute until the decision quote was stubbed. Each was found by reverting the rule
behind the test and watching it still pass. That is the check this sentence means by "fails with its rule
reverted", and it is the only one of the three phrasings that could not have been satisfied by accident.

---

## What changed from the earlier draft, and why

1. **The boundary now names `f3b465a`.** The earlier sentence opened "reviewed through `b95397f`" and then
   described six commits after it, so its headline was eight commits short of the tree that runs the number.
2. **The suite count is attached to the head where it is true**, and the sentence says the day simulation was
   not re-run after it. Previously the "0 failed" sat where a reader would take it as covering the fixes.
3. **"Every fixture change proved by mutation" is now three named fixtures.** The method section documented
   three; "every" was a claim about a set nobody could enumerate.
4. **"Verified in both directions" is now "fails at the previous head with its rule reverted".** The weaker
   phrase is satisfied by a test that fails at the old head for an unrelated reason, which is exactly what
   L25's first end-to-end test did.
5. **The commits after `baacd1a` are in.** L25 and its follow-up changed the number's headline statistic;
   GR-1 and GR-3 changed the live entry deadline and the safety nets. A sentence that stopped at `baacd1a`
   described a different tree from the one the header names.

Kept as they were: the reconciled counts, and the admission that the day simulation was not re-run. A caveat
that survives into the report is worth more than a sentence that reads clean.
