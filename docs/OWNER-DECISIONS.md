# What is waiting on the owner

**One page, newest first.** Every open decision is here with what it affects, the options and their costs, the main agent's recommendation, and what happens by default and by when. Anything that is not on this page is not waiting on him.

This page is kept current. When a decision opens or closes it is updated in the same version as the change, because a decision that is only in a chat is a decision he cannot see.

**As of 13 December 2026, 01:05 EET:** entries 1 and 2 are decided and closed, each kept below with his answer, its message id and the time, and with what was done and by whom. **Two entries are open: 3 and 4.**

The five-year run is not waiting on him. It is held on seven defects in the replay that the code review found on 13 December, each with a gate and a test owed, in the register's section H. One of them, R7, was the rule in entry 4 above: the reviewer wrote it up, **and he has now ruled on it - option 1, recorded in entry 4 - so the run is no longer held on his answer to anything.**

---

## 6. The replay's tape: quotes only, or trade prints too? Decided: quotes only, with a 20-day trades sample measured.

**Opened and decided 13 December 2026, late evening (ET), in the chat with the external auditor's thread.** Recorded by the external auditor on the fix branch, as finding EA-33.

**The question.** SPEC v07 §11.3 says trade prints are fetched for the fill minute and every minute where a level may have been crossed. The tape fetcher fetches quotes only and has never fetched a print, so the code and the specification disagree.

**Decided: option 1, quotes are the reference.** No full trades pull. The rule change goes into a new numbered specification, not an edit of v07: `docs/specs/SPEC-v08-2026-12-13-proposed.md` closes v07 §11.3 and is in force once he approves it. The report carries one line saying so. Trade prints are pulled for a 20-session development sample only (never a holdout session), and the report gives the difference as a number: stop and target triggers with no print at or through the level, ambiguous minutes the prints settle the other way, and the dollar difference.

**What it does not change.** A stop or a target is still triggered by trades: the replay reads them through the one-minute SIP bar, whose high and low are built from prints. Quotes price the decision, the fill and every exit sold at the bid, as in v07. What quotes-only loses is the order of prints inside one minute, which §11.4 settles stop-first.

## 5. When does a replay entry order meet the market? Decided: on arrival, 500 ms, run at 0, 250 and 500 ms.

**Decided 13 December 2026, evening (ET), in the chat with the external auditor's thread.** Recorded by the external auditor, as finding EA-20.

**Decided.** The order fills on the quote standing when it reaches the broker, capped by its limit. The arrival delay is never zero in the headline: 500 ms, written in the report as an assumption and not a measurement until the live `sent_ts` → `accepted_ts` median replaces it. The run is repeated at 0, 250 and 500 ms and the three are set side by side; 500 ms is the headline and 0 ms is labelled optimistic. The report counts entries filled on arrival, filled after waiting for a new quote, and cancelled at 10 s. Written into SPEC v08 (proposed), §0.0 and §11.3.

---

## 4. On a short session, when is the last entry decided? Decided: option 1, twenty minutes before the sale on every session.

**Opened 13 December 2026, 00:45 EET. Decided 13 December 2026, 02:23 EET: option 1.**

**The question.** On a normal day the last entry is decided at 15:30 and everything is sold at 15:50, so a trade always has twenty minutes to work. On a short day the market closes at 13:00 and everything is sold at 12:50, but the replay still allows an entry to be decided at 12:50 itself. That trade is sold in the same minute it is decided, before its buy can fill: it is an entry that cannot become a trade. Which do you want on short days: the last entry twenty minutes before the sale, at 12:30, or entries allowed up to 12:50 as the code does now?

**What it affects.** The five-year number, on the short sessions only: the day after Thanksgiving, Christmas Eve and 3 July when they fall on a weekday, about ten sessions in five years. It changes nothing on a normal day, because 15:30 is already twenty minutes before 15:50.

**The options.**

1. **The last entry is twenty minutes before the sale on every session, so 12:30 on a short day.** *Cost:* the candidates between 12:30 and 12:50 on those ten sessions are never taken, so a handful of trades disappear from the five-year sample. *Benefit:* the rule is the same every day, and no trade is recorded that could not have happened.
2. **Keep what the code does: entries up to 12:50 on a short day.** *Cost:* those entries are sent, hold a slot for the minute, and are sold before they can fill. They stay in the record as entry attempts and as "returned" in the measurement that decides the one-cent entry offset after ten sessions, so that measurement is polluted on exactly the days the sale comes early. The twenty-minute runway you approved for a normal day does not exist on a short day, and nothing in the record says so.

**Recommendation.** Option 1. A trade that cannot be completed is not a trade, and the measurement that will decide the entry offset should not be fed by orders that were never fillable.

**Decided: option 1, and it is his decision rather than the default.** He answered in his own channel on 13 December 2026: at 02:23:35 EET, choosing 1 and asking what it means for when a trade goes in and comes out; and at 02:24:11 EET, telling the main agent to implement it and to write on GitHub that it is confirmed. **So the last entry is twenty minutes before the sale on every session** - 15:30 with the sale at 15:50 on a normal day, 12:30 with the sale at 12:50 on a short day - and the candidates between 12:30 and 12:50 on those ten sessions are never taken. **The run is no longer held on this entry.** The recommendation was the reviewer's; the decision is his, taken by him and not by silence.

**If nothing had been said.** Option 1 would have stood, and it would have been the default rather than his decision. He answered, so nothing here defaults.

---

## 1. Does the seal get re-cut before the run? Decided: yes, option 1.

**Opened 12 December 2026, 23:20 EET. Decided 12 December 2026, 23:28 EET: option 1, the re-cut on the box before the run.**

**The question.** The seal was cut at `2026-12-12T12:00:24Z` with `rules_sha256` `0e221d22…` and `holdout_start` 2025-12-12. After it was cut, the engine gained two things the sealed rules file does not carry, and a third change follows from his own rule:

- `execution.decision_latency_declared_sec` 2.0, which prices every decision;
- `data_gap.jsonl` in `log_files`, which the chain verifies;
- the alert address is out of the rules file, because his name must not appear in the repository.

`seal()` refuses to re-cut by design, and that refusal is tested by execution rather than by reading the code. So the seal cannot be brought up to date without a decision.

**What it affects, and what is held.** The five-year run does not start until this is answered. The coverage gate and the box checks continue either way, and no holdout data has been read and no result exists.

**The options.**

1. **Delete and re-cut the seal on the box before the run**, boundary unchanged at 2025-12-12, with an audit line recording the old hash, the new hash and the reason. *Cost:* the seal's history now has two entries instead of one, and the report has to say so. Nothing else changes, and nothing has been read from the holdout.
2. **Keep the old seal**, let 2.0 come from the engine default, and have the report say that number is not in the sealed document. *Cost:* stronger discipline and a weaker claim: the report would state a number the seal does not cover, which is exactly what the seal exists to prevent.
3. **Add a deliberate re-seal operation to the code** that appends rather than replaces. *Cost:* a change to what the seal means, written and tested under time pressure the night before the run. Not a job for tonight.

**Recommendation.** Option 1. It is the only one where the document the seal certifies is the document the engine runs, and the boundary does not move, so nothing about the holdout changes.

**Decided: option 1.** He answered from this page on 12 December 2026 at 23:28 EET, in his own channel: his words are that he agrees with 1 and 2 as recommended. Reading that as option 1 rather than option 2 or 3 is the main agent's reading of his words, stated back to him in chat and not contradicted. So the seal is deleted and re-cut on the box before the run, the boundary stays 2025-12-12, and the audit line records the old hash `0e221d22`, the new hash and the reason.

**What is held, and by whom.** Not by him any more, and it is done: the seal was re-cut on the box at 21:37:09Z, 317 bytes, `rules_sha256` `3ceeea83…`, boundary unchanged at `2025-12-12`, `development_days` 1004, with the old seal moved aside and still checkable and the reviewer's three conditions met. **Closed, and it took two re-cuts in one night.** The first put `tree_commit` `ba40d05` in the seal; twelve files then came out of the tree to take his name out, so the field was re-cut to `40af4e2`, the tree that runs, at 21:42:33Z rather than redefined to mean the merge. Both superseded seals are moved aside and not deleted, so the chain is three documents and all three are readable, and the audit has a second section saying why. Nothing here is waiting on him any more.

**Where the reviewer stands, recorded so the decision is made with it in view.** It agrees a re-cut is legitimate and needs no caveat on the report, on three conditions: the holdout gate's own log quoted with its path and hash, showing refusals only and zero holdout reads, because the proof is not "we did not look"; the new seal covering the one merged config and naming the one merged tree's commit; and the old and new hashes side by side with the reason. So option 1 has technical agreement behind it. That is not the decision: re-cutting a seal is yours, the run stays held, and nothing has been re-cut.

**If nothing had been said.** The run would have stayed held and option 1 would not have been taken on his behalf, because re-cutting a seal is his to authorise and not the main agent's. He answered, so nothing here defaults.

---

## 2. Does his first name in a decision attribution count under his own rule? Decided: yes, it goes.

**Opened 12 December 2026, 23:20 EET. Decided 12 December 2026, 23:28 EET: the strict reading, option 1.**

**The question.** The rule is that his name does not appear in the repository. The code, the docs and one workbook column attribute decisions to him by first name, in code comments and docstrings, and a column headed "Only in <his first name>'s file".

**What it affects.** Seventeen files at HEAD of the code branch and eleven of its seventy-five commits. Applied strictly tonight: the attributions became "the owner's decision" and the column became "Only in the owner's file".

**The options.**

1. **Strict: no name anywhere**, attributions read "the owner's decision". *Cost:* the record loses the attribution's directness, and a reader has to know who "the owner" is.
2. **The name in attributions only**, on the reasoning that a decision's owner is part of the record and the rule is about exposure, not credit. *Cost:* the rule then has an exception, and exceptions are how rules stop holding.

**Recommendation.** Option 1, until he says otherwise. It costs one word per attribution and needs no exception.

**Decided: the strict reading, option 1.** The same answer to the same question: 12 December 2026 at 23:28 EET, his words that he agrees with 1 and 2 as recommended, and this was the recommendation on this entry. So the attributions go in the code, in the docs and in the workbook column, they read "the owner's decision" and "Only in the owner's file", and the alert address is already out.

**What is held, and by whom.** Done in the source and not done in the files that mattered. The attributions read "the owner's decision" and the column reads "Only in the owner's file" in the source; the branch that first went up still carried his name and address inside nine PDFs and one workbook, came down four minutes later, and the cleaned tree is published and scanned clean. **What is still open is not the tree but the history:** GitHub keeps the deleted branch's blobs reachable by hash, so the exposure ends when the repository itself is dealt with, and that is his to time. It is recorded in the register and not raised as urgent tonight.

**Where the reviewer stands.** It reads the rule the same way and goes further: no name and no email anywhere on GitHub, in content or in metadata, and decision attributions count. It adds a consequence that is not about the code at all: pushing the code branch as it stands would publish the name through its history even with a clean file tree, so the history has to be rewritten before any push, with a table mapping the old commit ids to the new ones published beside the register so every id cited tonight still resolves. That is the reviewer's reading and not your decision.

**If nothing had been said.** It would have stayed strict, because that is what is in the tree tonight. He answered, so it is his decision and not a default.

---

## 3. The alert path, gate 15: the two channels the specification requires are not built.

**The only entry still open on this page.** Opened 12 December 2026, 22:50 EET. He chose the monitor for the first session; the channels are owed after it.**

**The question.** The specification requires two alert channels, email and the chat. Neither exists: the alerter hook is unwritten, the `alert_email` key was read by no code, and the outer watchdog finds both of its channel variables empty.

**What it affects.** The first live session runs with the main agent watching the box and telling him the moment an alert file changes. A monitor is not a channel: it depends on the box being reachable and on a check happening, so if the box dies the alert does not go anywhere, it simply stops being written.

**The options.**

1. **Build both channels after the session**, as decided, with the monitor covering the first session. *Cost:* the first session's alerting depends on a person watching.
2. **Build the email channel before the session**, which needs the hook written, a credential in the vault and an end-to-end test with a person confirming receipt. *Cost:* code and a credential under time pressure, and the owner has already declined it once for that reason.

**Recommendation.** Option 1, which is what he chose. The monitor is recorded as a gap rather than as a channel, so nothing in the record implies the session is covered the way the specification means.

**If nothing is said.** Option 1 stands. It matters on the first live session, and the gap is gate 15.
