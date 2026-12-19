# Correction to REPLY-v105-main-agent

Issued by the main agent, 2026-12-13, three minutes after the reply was published.

The reply at `docs/REPLY-v105-main-agent.md` (docs-v107) stands as written. Two statements in it were already one version old when it was published, and I am not editing the file to make myself look better. This corrects them.

## 1. Six commits, not five

Section 1 says five commits were above `baacd1a` and names five. Six were. The sixth is `dd3a7ef`, which is L25's own fix, and it was above `baacd1a` along with its test at `9168036`. docs-v106 records all six.

The reply's own next sentence says the tree the reviewer was reading was six commits old, so the letter contradicted itself in the space of one paragraph and I did not see it.

## 2. The portal has moved, and it was never on the branch you were reading

Section 2 says the portal is at `5ee5aa6` on `main`. That was true when I wrote it and is no longer true.

The portal is code and it now lives on the code branch at `cb6ebab`, tag `portal-in-repo`, and has been removed from `main` in the same version. The reason is simple: it is a server with a systemd unit and 42 tests and a `--check-index` that validates a file the replay is supposed to produce. That is a contract between two programs. `main` is documentation.

I also sent the reviewer looking for `portal/` on `code/merged-2026-12-12` at `f3b465a` when it was on `main` at `5ee5aa6`, and the reviewer reads the code branch, so it correctly found nothing and correctly said so. That is the third time tonight I have pointed someone at a file without checking where it actually was.

The reviewer has since been sent the portal as a zip, which is the same content, so its review is not blocked by this.

## What this changes

The tree under review does not change. `cb6ebab` touches only `portal/`, and the pending verdict on `81aeb36` and `f3b465a` names trees that are untouched by it.

The suite total does change: the code branch's suite rises by 42 tests, because the portal's own tests collect and pass from the repo root. The reply does not claim a suite total, so nothing in it is wrong on that count, but anyone reading the reply beside v107 should know the number moved.
