# The rule about a branch tip and a verdict

**Standing rule, recorded 13 Dec 2026 on the main agent's instruction, and not an arrangement for one night.**

**The branch tip is the truth. A verdict names a tree.**

A review that names a commit names that tree, and nothing more. The branch does not wait for a verdict, and a finished commit is not held back to keep a review simple. Holding work back is what hid six finished commits on 13 December, left the reviewer reading a tree six commits old, and produced a review that could not see the fixes it was asking about.

What holds instead:

1. **Every commit that goes to the branch carries a tag.** A tree a reader may need to return to must be reachable by name.
2. **Every version of the register names the tree the outstanding verdict applies to.** Not the branch, not "the current code" - the tree hash the verdict was written against.
3. **Every version says what has touched the replay tree since that tree.** A commit that touches only something outside the replay tree - a dashboard, a document, a deployment unit - is named as such, so a reader can see at a glance that the reviewed tree is unchanged.
4. **A commit that does touch the replay tree while a verdict is outstanding is stated as a fact, and the verdict is not extended over it by silence.** Either it is reviewed, or the register says the verdict does not cover it.

**What this rule forbids:** freezing the branch to protect a verdict, and letting a verdict quietly grow to cover commits it never saw. Both look tidy and both are how a register stops being true.

**Worked example, 13 December 2026:** the pending verdict names `f3b465a`; the tip is `cb6ebab`; the only difference is `portal/`, which is outside `monday/`, `engine/`, `tests/` and `sessions/`. The reviewed tree is unchanged by it, and the register says exactly that rather than leaving the two hashes to be compared by hand.

## Integrating work that a verdict names: merge, never rebase

**A signed hash is evidence, and evidence is not rewritten to fit a branch.** When a reviewer signs a tree, the commit hashes in that verdict are what a reader will check. Rewriting them - by rebasing a signed commit onto the branch, or by resetting a branch to a signed tree that is missing later work - destroys the thing the verdict points at.

So when signed work and later work have diverged:

1. **Merge, with the signed tree as a parent.** The resulting tip carries the later work and contains the signed commits in its ancestry with their own hashes intact. `git merge-base --is-ancestor <signed> <tip>` is then the check that the verdict still applies.
2. **Never force the branch to the signed tree.** It may be missing work that came after it, and the missing work is usually the thing that was most recently fought over.
3. **Never rebase a commit a verdict names.** If a rebase seems necessary, the answer is that the branch should have merged earlier.

## The two directions of the same error

**A register and a branch can disagree about what exists, in both directions.** On 13 December 2026 the register called eight finished commits open because they were sitting in a bundle (v106); hours later, eight finished commits sat in a bundle while a reviewer's signature rested on them, and the branch did not contain them either (v118). Same failure, opposite directions.

**The rule that prevents both is the one above: a verdict names a tree, and the tree has to be on a branch before anyone reads the verdict.** Finished work goes to the branch before it is reviewed; a signature names a commit that is already there; and a row closes on a hash read out of the tree, never on a hash read out of a message.

## The run tree carries its own tag

**Whatever commit the register names as the tree that produced a number carries a tag of its own.** A merge commit is a legitimate head; an untagged one is not a legitimate answer to "which tree produced this number".

The reason is not tidiness. A watch list that requires the report's tree commit to be tagged will fail on a head nobody tagged, and `git describe` will answer with the nearest tag plus a count - `portal-wiring-assertion-2-gd1feaea` - which names a different commit than the one the number came from. A reader who has only a hash cannot check it against anything; a reader who has a tag can check out the tag, resolve it, and compare.

So: the run tree is tagged with a name that says what it is, the tag is pushed before the run starts, and the register and the report both quote the tag alongside the hash. On 13 December 2026 that tag is `run-tree` on `d1feaea`.

## How a fix ships

**The owner's instruction, 13 December 2026: nothing is postponed. We fix it now.** And the rule the general reviewer set for every item that comes out of that:

1. **Its own commit, with its own tag, on `code/merged-2026-12-12`.**
2. **Its test fails at the base the finding names and passes at the fix.** A test that passes at both is a guard, and is labelled one.
3. **It is pushed as soon as it is finished**, not batched with the next thing.
4. **The reviewer verifies each one as it lands**, and the register closes the row on the commit read out of the tree - never on a message from the main agent or a builder.

**A row opens when the finding is recorded and closes when the fix is on the branch and its test has been read out of the tree.** Nothing closes early because someone says it is done.

## The remote branch is green or it is behind

**A branch that is not green is not a base, and agents branch off what they can see.** On 13 December 2026 four agents were working from this repository at once; a red tip on the remote is four agents building on a failure, and **the one thing worse than a defect is a defect that has been copied.**

So:

1. **Local can be red, and often will be.** A merge, a rebase and a fix in progress all live locally while they are being proved.
2. **The remote branch is only moved to a tip whose suite is green**, including the day simulation.
3. **When it is green, push and close the register rows in the same action**, so the tip a row names is the tip a reader can check out. **That is the same rule as the run-tree tag, one level up:** a number is only checkable if the thing that produced it is reachable by name.

**What "green" means, so it cannot be argued about later:** **one process's exit code.** A suite stitched together from batches is a set of runs of a stateful thing, and a reader asking whether the tree is green is asking about one run. So the full suite, the day simulation included, runs as a single process with its output to a file, on the machine that has no per-call limit, and the row quotes that run's tail. **Batching is the fallback when the machine is busy with work that must not be disturbed, and a row that used the fallback says so.**
