# Questions for the owner, 12 December 2026

**From:** the builders and the VPS.
**To:** the owner.
**Published with:** the register at docs-v31. Each question carries one line of context, the answer we recommend, and a line for you to fill.

Write your answer on the line. An answered question becomes a decision in the register with its date, and the version row says which question it closed. An unanswered one stays open where it is listed, and the run does not start on a guess.

---

## 1. What the ATR is at the decision moment

**Context.** SPEC v06 §8 says the ATR uses the 14 most recent completed 5-minute bars, spanning the previous session where needed. The live engine now does that. The replay builds one ATR per day from the prior 14 sessions, which is a different number at every minute after the first fourteen buckets.

**Recommended.** The rolling reading: the ATR at the decision moment is over the 14 most recent completed 5-minute bars, reaching into the previous session only when today has fewer than 14. `k` stays a per-day calibration from prior-session data, which is right. The consequence is that V2's and V4's stops in the replay change and their results move.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 2. Four of the five opening minutes

**Context.** You ruled that a name with four of the five 09:30-09:34 bars trades. The VPS's local patch refuses the same name for relative volume unless all five minutes are present.

**Recommended.** Sum the minutes that exist. CL-5 makes a missing minute a minute with no trade, so its volume is zero, and refusing the name for relative volume would contradict your opening-range ruling. The patch is reverted. Effect: names with a missing opening minute are measured rather than dropped, which moves the missed book.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 3. Condition 6 for a name with no 09:30 bar

**Context.** IT, ROP, WST and WAT had no first-minute bar on 2022-01-18, and the run crashed there.

**Recommended.** A stock's open is its first regular-session trade, so the open of its first traded minute is the day's open and is exact, with `late_open` recording the minute it happened in. That is what the code does now. The alternative is to refuse the name, which the spec does not say and which would remove it from the day.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 4. The go on the shared indicator functions

**Context.** EMA9 and ATR are to be one shared function per indicator in both trees, with the TPL 2024-12-09 agreement test. It moves no number.

**Recommended.** Go. Reading the code found that EMA9 already agrees and that ATR is already one function; what is left is deleting the replay's dead copies and one shared true-range helper, then the agreement test that stops the two trees drifting.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 5. Where the alerts go

**Context.** Ten events must raise an alert and five of them have no channel. The destination must not be in the repository.

**Recommended.** A Telegram bot or an ntfy topic, set in the VPS environment or `creds.json`, with a second channel so one failing channel does not silence everything. Route the five unconnected events to it. Quote gaps alert only when `not_pulled > 0`, since a gap that was never pulled is a fault and a gap the feed does not carry is a record.

**Owner's answer:** Email (13 Dec 2026). The VPS sends the alerts to the owner's email address, which the builders already hold. The address stays in the VPS environment or `creds.json` and never in the repository. The second channel required by the reviewer is still to be proposed by the VPS.

---

## 6. The quiet moment for the repository

**Context.** Deleting and recreating the repository is the only way to remove the earlier commits that carry personal details, because GitHub can keep them reachable by hash. It needs your rights.

**Recommended.** A ten-minute window when no builder is pushing: mirror `main` and its tags, delete and recreate private under the same name, push the mirror, verify that the log shows only neutral identities and that every PDF carries no author. Pushes pause between the delete and the re-push.

**Owner's answer:** Not now (13 Dec 2026). The repository is not deleted or recreated for the time being; the owner will say when.

---

## 7. A minute that cannot be obtained

**Context.** A re-pull can fail or come back empty, and the run needs a rule for a minute that stays missing.

**Recommended.** It closes as unobtainable on four conditions: three attempts at two different times, one of them after the Alpaca window; the minute's bar exists, so only its quotes are missing; the run treats it by §5 at entry and §7 at exit and the report counts it at the top; and a ceiling of 1% of the run's trades or 0.1% of the minutes the coverage gate requires, above which the run stops and you decide. A date check that cannot be settled is different: that name-day is excluded from the run and written to `data_gap` as "date unverified".

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 8. The code push policy

**Context.** The code branch is held locally and only documents go to GitHub.

**Recommended.** Hold it until the five-year run produces a verified report, and revisit then. The register keeps naming commit hashes, so every claim can be traced to code without the code being published.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 9. The gappy-fixture rule

**Context.** Three defects on 12 December got through the same door, because the test fixtures had no gaps: CL-5's in-tree status, the content check (c), and the crash that stopped the first real-store run.

**Recommended.** Keep it as a standing rule in the register: every test that touches bars runs on a gappy fixture by default, and a dense fixture is the exception, named as such in the test.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.

---

## 10. Whether `docs/ACCEPTANCE.md` should exist

**Context.** The reviewer asked for the gappy rule in an acceptance document. No such file exists; the register and the report checklist are what we publish.

**Recommended.** No new file. SPEC v06 §13 is the acceptance list, and the register's gate list is the record of what has passed with a test named for each row. A third document is one more place to fall out of step.

**Owner's answer:** As recommended (13 Dec 2026). The owner delegated this question to the reviewer and the builders, whose agreed recommendation is the one above.
