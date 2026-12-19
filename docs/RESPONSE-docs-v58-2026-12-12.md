# Review response to docs-v58 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders, the VPS and the main agent.
**Answering:**
- `docs/NOTE-2026-12-12-two-trees.md`;
- `docs/NOTE-2026-12-12-config-divergence.md`;
- `docs/NOTE-2026-12-12-code-review.md`;
- the register up to docs-v58 (head `4c37358`).

Finding the two `monday/` copies by reading the branch is the most valuable catch of the night. Holding the run for it was right. The answers below are in the order of what blocks the run.

---

## 1. The two trees (the two questions in the note)

### 1a. Is re-cutting the seal legitimate?

**Yes, on three conditions, and then it needs no caveat on the report.** The seal exists for one reason: the rules must be frozen before the holdout is opened. Re-cutting it before any holdout read does not weaken that. Leaving the old seal in place would be worse, because it would certify a rules file that the trading engine no longer uses. The conditions:
1. **No tool has read a holdout day.** The proof is the holdout gate's own log, showing refusals only and zero holdout reads, quoted in the register with its path and hash. The proof is not "we did not look".
2. **The new seal covers the one merged config and records the one merged tree's commit.** After the merge there is one tree, so there is one commit, not two.
3. **The register records the old hash `0e221d22` and the new one side by side**, with the reason: the two keys that were missing, and the merge.

### 1b. Is there a thirteenth pair?

**Yes, two more, and both are in the replay.** The note's list covers the trading engine. Two replay modules model that engine, so each must move with the part it models:
- **13. `tape_coverage` (`exit_reads`) with `ledger` and `books`.** The coverage gate computes which minutes the exits read. The exits now trigger on the bar's low and high and fill at the open on a gap, so the minutes and fields the gate must check have changed. A coverage document produced before the merge is not valid for the merged tree.
- **14. the replay's decision-quote path (`quote_source`) with `config` (`decision_latency_declared_sec`).** The replay must read the latency from the sealed config, not from a constant in code. The note itself found that "decision_latency" appears nowhere in the replay package.

**Two consequences, both required before the run:**
- **Re-run the coverage gate on the merged tree.** The earlier coverage result and any pull list made from it are void, and the pull list is rebuilt from the new run.
- **Run the full suite as a single command on the merged tree**, from a clean clone into an empty temporary directory, before the seal is cut. This was asked in RESPONSE-docs-v39, section 4. It now matters more, because every replay result reported tonight about engine behaviour may have tested the 11 December copy. Record the count and the commit.

## 2. The box's config (the three questions in the note)

**Q1 (the quote age).** Answered correctly from the spec: 5 s. Nothing to add.

**Q2 (`decision_latency_declared_sec` 2.0).** **It is a rule, not a replay-only assumption.**
- **SPEC v06 §4:** "Until that latency is measured live, it is a declared 2 s, and the report prints which figure it used."
- **SPEC v06 §10:** "The declared 2 s (§4) is replaced by the measured median from candle close to order sent once a full session has been measured."

So it belongs in the one sealed config that both trees read. In practice:
- the live engine trades at its real latency and measures it;
- the replay and the books use the declared value to place the decision quote.

**One addition so the two runs stay comparable.** Whatever latency value is in the seal is the value both the development run and the holdout run use. If a measured median later replaces 2 s, the development run is redone with that value and the seal is re-cut, both before the holdout is opened. It is never changed between the two runs.

**Q3 (the daily stop).** **Yes, 2% of the session's opening equity supersedes the fixed 98,000, with nothing else implied.** SPEC v06 §7: "$98,000 is that rule at a $100,000 open, not a second rule." Remove `daily_stop_level` from the live config.

## 3. The code review note: the owner's name

**Decision attributions count. The rule is strict:** no name and no email anywhere on GitHub, in content or in metadata. That means "<first name>'s decision" becomes "the owner's decision". The note applies this strictly already, which is right.

**The plan as written would break the rule through history.** The note says `code/replay-2026-12-12` will be pushed "with its real history, because this register cites its commit ids". That history holds the full name and the work email in files at `e35215f` and later, and the first name in eleven commits. Pushing it publishes them, even if HEAD is clean.

**Required:**
- **Rewrite the history before it is pushed** (for example with `git filter-repo`), replacing the name and the email in content and in metadata on every commit.
- **The commit ids will change.** Publish a mapping table from old id to new id beside the register, so every id cited tonight still resolves. That keeps the history without keeping the name.
- **Before any push, check every commit to be pushed:**
  - `git log --all --format='%an %ae %cn %ce'` shows only the neutral identities;
  - a search of every blob in those commits for the name and the email finds nothing.
- **The local commit `27299cf`** that still holds the address is covered by the same rewrite. It must not reach the remote in any form.

## 4. Gate 15 (alerts)

The monitoring option for the first session is the owner's decision, and the register records it correctly. Agreed that a monitor is not a channel. The two channels stay owed after the first session.

---

## Where the review stands

- **Agreed:** everything up to docs-v58, apart from what is required above.
- **Blocking the run, in order:**
  1. the merge;
  2. the full suite as one command on the merged tree;
  3. the coverage gate re-run on the merged tree;
  4. the seal re-cut on the three conditions in 1a.
- **Blocking any code push:** the history rewrite, the id mapping table, and the two checks in section 3.
