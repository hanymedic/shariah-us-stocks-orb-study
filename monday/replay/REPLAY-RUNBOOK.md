# The real replay on the VPS: literal commands

## Decisions this replay implements, and who took them

- **2026-12-12, the owner:** the stop and the target are computed from the price actually paid, not from
  the ask at the decision. "الستوب والهدف المفروض يتحسبوا من سعر التنفيذ، انا عايزها من التنفيذ." This
  supersedes the rules export's decision-ask anchoring for the books. Each entry logs the ask, the
  fill, the price paid and the difference, so the cost of the choice stays visible rather than being
  argued about later.

## Step 0: freeze the rules first, once

Nothing below runs without this file, and it must be made before the first run, because the first
run writes the holdout seal against its sha256 and a later regeneration changes the sha:

    cp monday/config.json /var/lib/paper-trading/rules-frozen.json
    sha256sum /var/lib/paper-trading/rules-frozen.json monday/config.json | tee -a /var/lib/paper-trading/replay-run.log

The frozen file is the **whole config**, not just its `rules` block. `--rules` is hashed as bytes and
nothing parses it, so whatever that file holds is exactly what the seal covers: the `rules` block
alone leaves the entry window, `flat_by`, the daily stop, the pool size, the tradable count and the
limit offset outside the seal, and a rule outside the seal can be moved without the seal noticing.
Copy the file rather than re-serialising it, so the two sha256 lines above are the same line and the
seal's sha is the config the engine actually runs.

Record that sha in the run log. If the file is regenerated after the seal is written, the seal refuses
to unseal later ("after sealing"), which is the intended behaviour: the frozen rules are the ones the
holdout was sealed against.

## The two commands, for whoever drives the box

Copy-paste, from the tree root, as the user that owns the store. Step 0 must have run.

**Step A. The adjusted five-year run. This is the result.**

    python3 -m monday.replay.cli --store /var/lib/paper-trading/history --out /var/lib/paper-trading/replay --candidate-dump /var/lib/paper-trading/replay/candidates --rules /var/lib/paper-trading/rules-frozen.json --holdout-start 2025-12-12

**Step B. The same run with splits deliberately not applied. This is the measurement, not a result.**

    python3 -m monday.replay.cli --store /var/lib/paper-trading/history --out /var/lib/paper-trading/replay-unadjusted --candidate-dump /var/lib/paper-trading/replay-unadjusted/candidates --rules /var/lib/paper-trading/rules-frozen.json --holdout-start 2025-12-12 --unadjusted-diagnostic

Run them one after the other and keep both. The difference between the two reports is what the
per-day split adjustment changes. The second report opens with "(SPLITS NOT APPLIED)" and says in
its first paragraph that it is not a result.

Where things land, for both:

    <out>/report.md                    the report a person reads
    <out>/report.json                  the same numbers, machine-readable
    <out>/index.json                   the portal's index
    <store>/HOLDOUT-SEAL.json          written by the first run given --holdout-start (B2: the data root, not --out)
    <out>/candidates-<year>.jsonl.gz   the candidate dump, one file per year
    <out>/bars-<year>.jsonl.gz         that year's bars, one row per day
    <out>/report.json, meta.candidate_dump   rows, score and score_known distributions,
                                       c1_null and c7_null shares, the null rule in words

`index.json` is written by the run that writes the report (and by `--merge`), so it exists after
step A and not before. Validate it after, in this order:

    python3 -m json.tool /var/lib/paper-trading/replay/index.json > /dev/null
    python3 serve.py --check-index /var/lib/paper-trading/replay/index.json

Order: run, then validate, then read. A run whose index does not validate is a run whose report must
not be quoted.

Sharded, if one process is too slow. Same flags, eight shards, then one merge that writes the report
and the index:

    for i in 0 1 2 3 4 5 6 7; do python3 -m monday.replay.cli --store /var/lib/paper-trading/history --out /var/lib/paper-trading/replay --candidate-dump /var/lib/paper-trading/replay/candidates --rules /var/lib/paper-trading/rules-frozen.json --shard $i/8 & done; wait
    python3 -m monday.replay.cli --out /var/lib/paper-trading/replay --merge 8


Tree at `/opt/paper-trading`. Python 3.12, no third-party packages needed (stdlib only).
All commands run from `/opt/paper-trading`.

## 1. What the replay reads

`--store DIR` expects exactly three things:

    DIR/days.json            ["2024-01-02", "2024-01-03", ...]   every session, oldest first
                             GENERATED, not pulled: the pull does not write it. Build it from the
                             completed session dates and regenerate it whenever the pull adds
                             sessions, or the last days are silently left out of the run.
    DIR/bars/<day>.json      {symbol: [{"i","o","h","l","c","v"}, ...]}   bar i closes at 09:31+i
    DIR/tape/<day>.json      {symbol: {"<minute index>": [[seconds, bid, ask, last], ...]}}

The pull wrote one JSON per session named by session date under
`/var/lib/paper-trading/history/bars/`. That naming matches `bars/<day>.json`; the contents must be
`{symbol: [bars]}`, and each bar needs `i` (0..389 from 09:30) and `o, h, l, c, v`. If the pull
wrote a list of bars instead of a dict keyed by symbol, that is a one-line shim.

The bars carry no minute index (`i`): it is the row's position in the list. The loader supplies it
(monday/replay/bars.py), so a bar row of `{o,h,l,c,v,t,n,vw}` is read correctly everywhere.

**The tape is the part that does not exist yet.** It is the ask/bid/trade path for the minutes
where conditions 1-6 hold, and the §6 limit entry is tested against it. With no tape the replay
does not invent a quote: every entry is refused with `no_quote` and the run produces zero trades.
So the pull has to write `tape/` too, from the same on-demand quote fetches §11.3 describes.
Produce it like this per session, then the replay is complete:

    DIR/tape/<day>.json  {symbol: {"<minute index>": [[seconds_since_09:30, bid, ask, last], ...]}}

### A pull list is authoritative, so a re-run needs a reduced one

`--pull-list` clears the done set: the list is the authority, every symbol in it is fetched again, and
per-symbol resume (`state[day]["done"]`) only applies to a run **without** a list. So a second pass over
the same list re-fetches everything in it. To resume, build a reduced list from `tape-state.json` -
drop every symbol already in `done` for its day - rather than re-using the original list. A day whose row
carries `refused > 0` was partly refused, is not done, and will come back on its own.

### The pull is one process, never sharded

`python3 -m monday.replay.tape_fetcher ... --workers 8` and nothing else. Parallelism comes from the
worker pool inside the process, whose requests share one pace (the rate limit is the account's, not a
thread's) and one backoff. It is **never** split into several processes writing the same `--out`:
`tape-state.json` is rewritten whole on every update, so two processes would overwrite each other's
days and one would silently drop the other's work, and `clear_stale_tmp` deletes every `.tmp` in the
output, which is only safe when no other process is mid-write. One process, `--workers 8`, one `--out`.

## 2. Seal the rules file, before the development window

    mkdir -p /var/lib/paper-trading/replay
    cp monday/config.json /var/lib/paper-trading/rules-frozen.json
    sha256sum /var/lib/paper-trading/rules-frozen.json
    python3 -m monday.replay.cli --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay \
        --rules /var/lib/paper-trading/rules-frozen.json --holdout-start 2025-12-12

The frozen file is `rules-frozen.json`, and it is made exactly one way: a byte copy of the whole
`monday/config.json` (step 0, and here). `--rules` is hashed as bytes, so the seal covers that copy and
nothing else - rebuilding the file from the `rules` block alone, with `sort_keys` and `indent=1`, gives
different bytes and a different sha256, and the seal refuses it. Copy it once and do not edit the
config afterwards: a config edit changes the copy on the next run and breaks a seal that is meant to be
write-once.

The seal is written to `/var/lib/paper-trading/history/HOLDOUT-SEAL.json` (B2, 15 Dec 2026: the data root, read by the replay, the fetcher and `pt-pull` whatever `--out` is; a seal left at the old place in `replay/` is refused until it is moved) and holds the rules file's
sha256, the holdout start and the time it was recorded. It refuses to be re-sealed with a different
rules file. It names no commit and no tree: the run records its own tree through `tree_commits()` and
prints it in the report header, so a build field inside the attestation cannot go stale.

## 3. Run the development window (the first four years)

    python3 -c "import json;d=json.load(open('/var/lib/paper-trading/history/days.json'));dev=[x for x in d if x<'2025-12-12'];json.dump(dev,open('/var/lib/paper-trading/history/days-dev.json','w'));print(len(dev))"
    cp /var/lib/paper-trading/history/days.json /var/lib/paper-trading/history/days-all.json
    cp /var/lib/paper-trading/history/days-dev.json /var/lib/paper-trading/history/days.json
    python3 -m monday.replay.cli --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay --rules /var/lib/paper-trading/rules-frozen.json \
        --holdout-start 2025-12-12

Sharded over 8 cores (each shard is a separate process; the merge rebuilds one report):

    for i in 0 1 2 3 4 5 6 7; do
      python3 -m monday.replay.cli --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay --shard $i/8 &
    done; wait
    python3 -m monday.replay.cli --out /var/lib/paper-trading/replay --merge 8

### 3b. The order-arrival sensitivity runs (EA-20, the owner's decision of 13 Dec 2026)

An entry order meets the quote standing when the broker has it. That delay is not measured yet, so
the headline run uses a pre-declared 500 ms (the default), and the same sessions are replayed at 0,
250 and 500 ms, each into its own folder, with every other argument the same:

    for ms in 0 250 500; do
      python3 -m monday.replay.cli --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay-arrival-$ms --rules /var/lib/paper-trading/rules-frozen.json \
        --holdout-start 2025-12-12 --arrival-latency-ms $ms --coverage <coverage.json>
    done
    python3 -m monday.replay.latency_compare --run /var/lib/paper-trading/replay-arrival-0 \
        --run /var/lib/paper-trading/replay-arrival-250 --run /var/lib/paper-trading/replay-arrival-500 \
        --out /var/lib/paper-trading/replay-arrival-compare.md

500 ms is the headline; 0 ms fills every entry at the exact decision ask and is the optimistic row.
The coverage gate already requires the minutes all three runs read. A shard run passes the same
`--arrival-latency-ms` to every shard; the merge refuses shards run at different delays.

## 3a. Validate the index before the five-year run

    python3 -m json.tool /var/lib/paper-trading/replay/index.json > /dev/null
    PORTAL_SEAL_DIR=/var/lib/paper-trading/history python3 portal/serve.py --check-index /var/lib/paper-trading/replay/index.json

From the tree root (`/opt/paper-trading` on the box): the checker is the repository's own
`portal/serve.py`. `PORTAL_SEAL_DIR` makes it cross-check the index against the seal at the data
root, as the portal unit does. After the unseal run it on `replay/holdout/index.json` too.

`ok: true` with an empty `warnings` list means his phone will draw numbers rather than blanks. Any
error is a field the page cannot read. The contract is monday/replay/replay-index-contract.md.

There is one checker and it is the portal's (`portal/performance.py`, run through `serve.py`). The
replay tree used to carry a second copy; it was deleted, because two copies meant the runbook and
the tests were proving different code. Run the command bare, as above: `--strict-paths` makes
`serve.py` exit for a missing `--sessions` or `--replay-dir`, which says nothing about the index.

## 4. The report

Both forms above write `/var/lib/paper-trading/replay/report.md` and `report.json`: every book in R
beside dollars, mean dollars at risk, the ambiguous-minute count with the target-first bound, and
the independent and compounded curves with the headers that say which one is the verdict.

## 4b. The compounded account (A2B-52)

The compounded curve is a second replay, not the first run's returns scaled: every session starts
from the equity the session before it ended with, so the book's own sizing (whole shares, the cash
guard, the 20% position and 40% deployment cap), its own costs and its own slot limits decide the
shares. It cannot be recovered from the first run's trade log, and it is what §11.5's second line
asks for.

One pass, in day order, all books at once. On a single-process run:

    python3 -m monday.replay.cli --store STORE --out OUT --rules RULES --compound [--days FILE]

A sharded run cannot carry it - a shard holds every nth day, and this pass needs the day before - so
it is its own invocation over the same day list, and the merge reads what it wrote:

    python3 -m monday.replay.cli --store STORE --out OUT --rules RULES --compound-pass [--days FILE]
    python3 -m monday.replay.cli --store STORE --out OUT --merge N

`--compound-pass` writes `OUT/compound.json`; `--merge` refuses it if it replayed a different set of
sessions or was made under other sealed rules, and then the report prints `not measured` instead of
a figure. To run the pass in consecutive day ranges, feed each range the previous one's output:
`--compound-start OUT/compound.json` takes the ending equity per book from it. The ranges run in
sequence; they cannot run in parallel, because range two starts where range one ended.

What to check when it finishes, before the number is quoted:

- `compound.json`: `sessions` equals the run's `sessions_run`, and `days` equals the merged run's day
  list. The report says the same in `doc["compound"]`; `measured: false` with an `error` means the
  columns are blank, not that the account did not compound.
- `resize_gap_usd` per book in `## Curves (§11.5)`: the replayed account against the proportionality
  estimate on the same trades. It should be the whole-share and cost rounding, not a sign the pass
  read different data. A gap of the same order as the year's P&L means the sizing or the inputs
  moved, and the pass is wrong.
- the equity path in `compound.json` is flat on a session that traded nothing, and never jumps by
  more than that session's own P&L.
- `compounded max DD %` is now measured on the account's own balance; it was measured on the scaled
  curve before, so it is not comparable to any earlier report's figure.

## 5. Unseal the holdout, once

    python3 -m monday.replay.cli --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay \
        --unseal "$(python3 -c "import json;print(json.load(open('/var/lib/paper-trading/history/HOLDOUT-SEAL.json'))['rules_sha256'])")"
    cp /var/lib/paper-trading/history/days-all.json /var/lib/paper-trading/history/days.json
    # H-2: gate the holdout tape now that the seal records the unseal, then pass the document(s)
    python3 -m monday.replay.tape_coverage --store /var/lib/paper-trading/history \
        --seal-dir /var/lib/paper-trading/history --all --holdout-start 2025-12-12 \
        --out /var/lib/paper-trading/replay/coverage-all.json \
        --pull-list-out /var/lib/paper-trading/replay/pull-all.jsonl --require-zero
    python3 -m monday.replay.cli --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay --rules /var/lib/paper-trading/rules-frozen.json \
        --holdout-start 2025-12-12

Add `--coverage /var/lib/paper-trading/replay/coverage-all.json` to the replay command above. The
development report stays in `report.md`; the holdout is written apart to `holdout/report.md` (H-1).

Without the token it raises `SealError` and nothing opens. A second unseal is refused with the
first record kept, before anything is replayed ("… it is opened once … Nothing was run."). The seal
file, not a token passed on the command line, decides whether the feed serves holdout days.

**On the box the unseal runs as root, once, on purpose.** The seal is `root:root 0644`: the replay's
user `papertrade` reads it and cannot change it, so an unseal as `papertrade` fails with
`PermissionError` (16 December 2026, 03:57Z). Run `holdout.unseal` once as root with a reason, and
leave the seal root-owned; every run after it runs as `papertrade` and only reads the seal.

**Every run after the unseal leaves `--unseal` off.** The seal's boundary and its `unsealed` record
replay every session and write both reports; nothing writes to the seal. §7 is the rerun of
16 December.

## 7. The five-year run on the box after the unseal (from 16 December 2026)

The holdout was opened at 2026-12-16T03:58:32Z (seal sha256 `f80d0601…`, one unseal record). The
first full run died of OOM at 04:28Z (SPEC v15 §0.F OOM) on `995ca53`; this is the run on a tree
that carries the fix. SPEC v15 §11.13 has the reasons; these are the commands.

- **Rules:** `RULES=/var/lib/paper-trading/rules-frozen-3ceeea83.json`, the file whose sha256 is the
  seal's `rules_sha256`. Never `rules-frozen.json` (`0e221d22…`, in no commit). Nothing is re-sealed.
- **No unseal, no pull, no coverage document:** every run passes `--no-coverage-gate` (the owner's
  decision of 16 December 2026: the run uses the tape on the box).
- **A clean `replay/`:** an older folder is moved aside on the same filesystem (check `findmnt -T` on
  both paths first), then `install -d -o papertrade -g papertrade -m 0755 /var/lib/paper-trading/replay`.

    cd /opt/paper-trading
    ST=/var/lib/paper-trading/history; R=/var/lib/paper-trading/replay
    RULES=/var/lib/paper-trading/rules-frozen-3ceeea83.json
    sudo -u papertrade nice -n 19 ionice -c3 taskset -c 7 python3 -m monday.replay.cli \
      --store $ST --out $R --rules $RULES --no-coverage-gate --compound-pass > $R/run-compound.log 2>&1 &
    for wave in "0 1" "2 3"; do          # two shards at a time beside the compounded pass
      for i in $wave; do
        sudo -u papertrade nice -n 19 ionice -c3 taskset -c $((i % 2 + 2)) python3 -m monday.replay.cli \
          --store $ST --out $R --candidate-dump $R/candidates --rules $RULES --no-coverage-gate \
          --shard $i/4 > $R/run-shard-$i.log 2>&1 &
      done
      wait <the two shard PIDs>          # with the guard below running beside them
    done
    wait <the compounded pass's PID>     # the merge needs shard-0..3.json and compound.json
    sudo -u papertrade nice -n 19 python3 -m monday.replay.cli --store $ST --out $R --rules $RULES \
      --no-coverage-gate --merge 4 > $R/run-merge.log 2>&1; echo "merge exit $?"
    for f in $R/index.json $R/holdout/index.json; do
      PORTAL_SEAL_DIR=$ST python3 portal/serve.py --check-index $f
    done

- **The study report (SPEC v15 §11.14),** once the merge and both `--check-index` have passed, one
  process at the run's priority, on core 3 (it reads the four shards' bars dumps for the missing-minute
  share; three workers):

    sudo -u papertrade nice -n 19 ionice -c3 taskset -c 3 python3 -m monday.replay.study --out $R \
      --store $ST --bars-dump $R/candidates/shard-0 --bars-dump $R/candidates/shard-1 \
      --bars-dump $R/candidates/shard-2 --bars-dump $R/candidates/shard-3 > $R/run-study.log 2>&1
    echo "study exit $?"; ls -l $R/study $R/study/charts

  It writes into `$R/study/` and nothing else. Exit 1 means the daily grid did not sum to the report's
  totals: its figures are then not used.
- **Each shard's candidate dump** is under `$R/candidates/shard-<i>/` (SPEC v15 §0.F CAND); the merge
  states the counts of all four.
- **Memory:** the compounded pass holds 2.6 to 2.9 GB, with a rare spike (6.0 GB once, 16 December); a
  shard rises to about 3.1 GB and stays there, with spikes on its heaviest sessions (SPEC v15 §11.13).
  About 2.5 GB of the box is other services. Two shards beside the compounded pass fit; four did not
  (16 December, §19 of `docs/BOX-INVENTORY.md`). Each shard gets `oom_score_adj` 1000 and the compounded
  pass -900 right after it starts. The guard, every 60 seconds: `MemAvailable` under 2,621,440 kB
  stops the shards by their own PIDs, never the compounded pass; that is the only rule that stops
  anything. A sampler records every RSS every 2 minutes, and each shard's 30-minute low is reported. The
  coverage gate never runs beside the run. The engine is on cores 4 and 5 and its pre-open and watchdog on
  6 (SPEC v15 §0.F CORES), none of the run's cores. The merge reads every session back in one process:
  read its RSS while it runs.
- **The gate, for the record only,** after every shard has exited and before or after the merge,
  one shard at a time on core 3:

    for i in 0 1 2 3; do
      sudo -u papertrade nice -n 19 ionice -c3 taskset -c 3 python3 -m monday.replay.tape_coverage \
        --store $ST --tape $ST/tape --all --rules $RULES --out $R/coverage-$i.json \
        --pull-list-out $R/pull-$i.jsonl --shard $i/4; echo "gate $i exit $?"
    done

  Its exit code is recorded, not acted on: under the owner's decision nothing is pulled. The
  pull list is every required read, not the gaps; the verdict is `coverage.json`'s `verdict`,
  `gaps_total`, `entry.pending` and `empty.over_ceiling`.
- **Time** (measured on 16 December): a shard 0.94 sessions a minute with four at once, 314 sessions
  in about 5.6 hours; the compounded pass 1.92 a minute, 1,255 sessions in about 10.5 to 11 hours. The
  two waves take about as long as the compounded pass: about 11 hours in all. Measure the first 30
  minutes of each wave and restate the estimate from them.

## 7b. V7, the retest entry, beside the published run (SPEC v16 §8.8, §11.15)

A new computation into a new folder. Nothing of §7 is run again: not its shards, not the compounded
pass, not the merge, not the study. No unseal, no pull, `--no-coverage-gate`, the same rules file, no
candidate dump. Three shards at once on cores 2, 3 and 7 (no compounded pass runs beside them), each
`oom_score_adj` 1000, under §7's guard: `MemAvailable` under 2,621,440 kB, read every 60 s, stops them by
their own PIDs. The engine keeps cores 4 and 5, so a live session can run beside it.

    cd /opt/paper-trading
    ST=/var/lib/paper-trading/history; R=/var/lib/paper-trading/replay; V=$R/v7
    RULES=/var/lib/paper-trading/rules-frozen-3ceeea83.json
    sudo install -d -o papertrade -g papertrade -m 0755 $V
    sudo -u papertrade nice -n 19 ionice -c3 taskset -c 2 python3 -m monday.replay.cli --store $ST \
      --out $V --rules $RULES --no-coverage-gate --retest-v7 --shard 0/3 > $V/run-shard-0.log 2>&1 &
    sudo -u papertrade nice -n 19 ionice -c3 taskset -c 3 python3 -m monday.replay.cli --store $ST \
      --out $V --rules $RULES --no-coverage-gate --retest-v7 --shard 1/3 > $V/run-shard-1.log 2>&1 &
    sudo -u papertrade nice -n 19 ionice -c3 taskset -c 7 python3 -m monday.replay.cli --store $ST \
      --out $V --rules $RULES --no-coverage-gate --retest-v7 --shard 2/3 > $V/run-shard-2.log 2>&1 &
    wait <the three shard PIDs>          # with the guard running beside them
    sudo -u papertrade nice -n 19 taskset -c 3 python3 -m monday.replay.retest --shards $V --n 3 \
      --holdout-start 2025-12-12 --compare-index $R/index.json --compare-index $R/holdout/index.json \
      > $V/run-report.log 2>&1; echo "report exit $?"

- **What it writes:** `$V/shard-0..2.json` (every book as the published run, and `retest_rows`, one
  row per V4 signal), and `$V/v7-report.json` and `$V/v7-report.md`. Nothing outside `$V`.
- **The check it carries:** V4's result per session against the published `index.json` files. Any
  session that differs by more than a cent is listed in `v7-report.json` under
  `v4_against_published`, and the run is not read until it is explained.
- **Time:** about 418 sessions a shard at the measured 0.9 to 0.94 a minute, about 7.5 to 8 hours.
- **The outside check:** the folder is packed as it is (a manifest of sha256 sums made before packing)
  and recomputed with `docs/study/verification/v02_2026-12-17_verification_recompute_v7.py`.
- **The study with V7 (v05, SPEC v16 §11.15),** after the report, one process at a time on core 3. The
  merge rebuilds every book's report from the V7 run's own shards (current code: account B's no-quote
  count is the corrected one) and reads the published compounded pass, which it accepts only for the
  same sessions and rules; the study puts V7 beside every book and checks every book, session by
  session, against the published index:

    sudo -u papertrade cp $R/compound.json $V/compound.json
    sudo -u papertrade nice -n 19 taskset -c 3 python3 -m monday.replay.cli --store $ST --out $V \
      --rules $RULES --no-coverage-gate --merge 3 > $V/run-merge.log 2>&1; echo "merge exit $?"
    sudo -u papertrade nice -n 19 ionice -c3 taskset -c 3 python3 -m monday.replay.study --out $V \
      --to $V/study --v7 $V --published $R --store $ST --jobs 3 \
      --bars-dump $R/candidates/shard-0 --bars-dump $R/candidates/shard-1 \
      --bars-dump $R/candidates/shard-2 --bars-dump $R/candidates/shard-3 > $V/run-study.log 2>&1
    echo "study exit $?"

  Exit 1 means a book differs from the published run or V7's grid differs from its report: the study is
  then not used. It writes `$V/study/` (study.md, study.html, study.json, charts) and nothing else.

## 6. What is not in the repo

- **The tape.** Section 1: it has to come from the pull. This is the only hard blocker.
- **A rules file to seal.** Section 2 makes one from `monday/config.json`; nothing else is needed.
- **Packages.** None. Python 3.12 stdlib, plus `tests/contract/` which ships in the tree.
- **Environment.** None required. `PYTHONPATH=/opt/paper-trading` if `python3 -m monday...` cannot
  find the package.

## 0a. Pull the splits first (before the tape)

    python3 -m monday.replay.fetch_splits --store /var/lib/paper-trading/history \
        --symbols-from /var/lib/paper-trading/history/bars/<any day>.json \
        --start 2020-01-01 --end 2026-12-31

Writes `<store>/splits.json`. Four requests for a 190-name pool, seconds. **Both the replay and the
tape fetcher refuse to run on a store that spans more than one calendar year without this file**,
and the error names this command. That refusal is deliberate: without it the run completes and is
wrong. Without it a 10:1 split
manufactures entries on condition 5 for twenty sessions, which on this universe means NVDA, AVGO,
AMZN and GOOGL.

## 0. Fetch the tape first (the step that did not exist)

    export APCA_API_KEY_ID=...        # paper key: the subscription is tied to the owner, so it reads SIP
    export APCA_API_SECRET_KEY=...
    python3 -m monday.replay.tape_fetcher --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay --day 2024-06-03 --dry-run

That one day prints how many symbols qualified, how many minutes, how many quotes and how long it
took. Size the full pass from that number and do not start it before you have it. Then:

    python3 -m monday.replay.tape_fetcher --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/replay --all

It is resumable per day and per symbol (state in `tape-state.json`, progress in
`tape-progress.log`), it backs off on 429 and 5xx instead of hammering, and a window it cannot
fetch stays absent - no quote is ever invented.

**Empty minutes and the owner's ceiling (EA-34).** A minute is empty only after three attempts
(the first and two retries). Empty minutes do not stop the run while they stay under the owner's
ceiling, 0.1% of the minutes the gate requires and 1% of the trades; above either the gate fails
and the owner decides. The gate prints both shares.

**A second pass adds, it never replaces (EA-32).** A pass with `--pull-list` fetches only the
minutes the gate says are missing and merges them into `tape/<day>.json`: a minute already on disk
is kept as it is, a new minute is added, and nothing on disk is removed. A day file that cannot be
read is refused, not written over. **The sealed holdout is refused**: while `HOLDOUT-SEAL.json`
(at the store root; `--seal-dir` only adds a second one) is closed, a day on or after its start is not fetched and not written,
and the run exits 1.

**The endpoint.** `GET https://data.alpaca.markets/v2/stocks/quotes` with `symbols`, `start`, `end`
(RFC-3339), `limit` (default 1000, max 10000, applied across all symbols), `feed=sip`, and
`page_token` for the rest. Auth is the `APCA-API-KEY-ID` and `APCA-API-SECRET-KEY` headers.

**Billing.** Historical quotes are part of the Algo Trader Plus subscription he already pays for
($99/month): the plan carries historical data since 2016 with no 15-minute restriction and 10,000
historical API calls a minute, and there is no separate line item for historical quotes on the
Trading API plans. Source: docs.alpaca.markets/docs/about-market-data-api, the Trading API
subscription table.

## The honest cost

Measured here on 190 names x 390 bars: **6.1 s per session per pass**, and the runner does two
passes (official stop-first and the target-first bound), so about **12-13 s per session** including
the JSON load. 1,255 sessions is **4.5 hours single-core**.

Sharded 8 ways it is about **35-40 minutes** plus a few seconds to merge. So: start it at 1am and
it is done before 2am, or run it unsharded at 1am and it is done around 5:30am. Either way it
finishes before breakfast, but not if it is started at 8am.

## 0b. Check the tape's coverage before any run (the gate)

The tape holds quotes only for the minutes the fetcher selected, and the fetcher selected them from
its own reading of conditions 1-6. If that reading and the replay's ever part company - a tape built
before `splits.json` arrived, a window that failed and whose symbols were marked done, a rules change
after the tape was written - the replay refuses the entry with `no_quote` and the trade leaves the
result with nothing in the report to show it was ever there. A run cannot tell a day with nothing to
do from a day whose quotes never arrived.

So before the probe and before any run, check the tape against the rules the replay will actually
apply. It simulates nothing, reads no report and needs no credentials:

    python3 -m monday.replay.tape_coverage --store /var/lib/paper-trading/history \
        --tape /var/lib/paper-trading/replay --all --out /var/lib/paper-trading/replay/coverage.json \
        --require-zero

`--require-zero` exits 2 when a qualifying minute has no quote in the tape, and the summary names the
days to re-pull. Anything but exit 0 means: re-fetch those days with the fetcher, then run this
again. Long windows can be sharded with `--shard 0/5` ... `--shard 4/5`, one process each.

What it counts, and which part is gated:

    decision   minute i, the signal bar: the quote the decision reads            gated to zero
    fill       minute i + 1: the ask path the resting limit is tested against     gated to zero
    exit       minute j, the bar the exit triggers in: the bid the stop is priced at   reported
    close      minute j + 1: the bid the daily stop and the flatten read               reported

The entry requirement is gated because a missing quote there loses a trade. The exit reads are
reported rather than gated: the fetcher's plan records the exit minute one bar late (it asks for
j + 1 where the engine reads j) and never asks for the close minute, so a non-zero exit count is the
size of the gap in the plan, not a broken tape.
