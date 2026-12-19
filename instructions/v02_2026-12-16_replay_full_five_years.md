# v02 2026-12-16: the five-year replay after the unseal (the rerun)

For the server agent. Run this on the box after the deploy of the commit the owner names has passed its gate
and its suites. It replaces `v01_2026-12-16_replay_dev_window.md`, which was written for a run with the
holdout sealed. It reads the stored history and writes the two replay reports. It places no order,
touches no broker account and changes nothing in `/opt/paper-trading`.

The rules behind every step are in `docs/specs/SPEC-v15-2026-12-17.md` §11.5 and §11.13, and the
commands in `monday/replay/REPLAY-RUNBOOK.md` §7. Stop and report, without working around it, if any
command below refuses, exits non-zero where this file does not expect it, or prints something this file
does not expect.

## Where things stand (16 December 2026)

- The holdout was opened once, at 2026-12-16T03:58:32Z, as root. The seal,
  `/var/lib/paper-trading/history/HOLDOUT-SEAL.json`, is `root:root 0644`, sha256 `f80d0601…`, with one
  unseal record. **It is never opened again: never pass `--unseal`, never run `holdout.unseal`, never
  edit, copy over or move the seal.** A second `--unseal` is refused by the code anyway ("Nothing was
  run").
- The first full run died of OOM at 04:28Z on `995ca53` (SPEC v15 §0.F OOM). Its output is in
  `/var/lib/paper-trading/replay-failed-oom-2026-12-16/` (139M); `replay/` is new and empty,
  `papertrade:papertrade 0755`. The 27G run from before the deploys is in `replay-before-2026-12-16/`.
  Neither is touched.
- The owner's decisions of 16 December: no data pulls (run on the tape the box has, `--no-coverage-gate`,
  the gate for the record only); the rules are final; development and holdout are two reports, never
  combined.

## What it produces

- `/var/lib/paper-trading/replay/report.md`, `report.json`, `index.json`: the development window.
- `/var/lib/paper-trading/replay/holdout/report.md`, `report.json`, `index.json`: the holdout.
- `/var/lib/paper-trading/replay/compound.json`: the compounded account, read by the merge.
- Each report carries the independent curve ($100,000 a day, the verdict) and the compounded curve.

## The rules file

`RULES=/var/lib/paper-trading/rules-frozen-3ceeea83.json`. Its sha256 must equal the seal's
`rules_sha256` (`3ceeea83…`). Never `rules-frozen.json` (`0e221d22…`, in no commit). Nothing is
re-sealed.

## Cores, memory and the session

- Every replay process runs as `papertrade`, `nice -n 19 ionice -c3`, pinned with `taskset`: the
  compounded pass on 7, the two shards of a wave on 2 and 3, the gate later on 3, after the shards. The
  engine is on 4 and 5 and its pre-open and watchdog on 6 (SPEC v15 §0.F CORES), so no replay process
  shares a core with a session. The engine runs beside a replay only on the owner's word.
- The second full run, on `a9f709d`, lost a shard for memory with four shards at once (SPEC v15 §0.F
  SHARDMEM; `docs/BOX-INVENTORY.md` §19). The owner's rule since 17:57 UTC on 16 December: **two shards
  at a time beside the compounded pass**, shards 0 and 1, then 2 and 3, each from the start with the same
  flags. The compounded pass (about 2.5 GB, flat) is never stopped.
- Each shard is started with `oom_score_adj` 1000 and the compounded pass with -900
  (`echo 1000 > /proc/<pid>/oom_score_adj`, as root, right after the start), so the kernel takes a shard
  before the long pass if memory runs out.
- The guard (the owner's rule since 21:28 UTC on 16 December), a loop every 60 seconds while shards run:
  when `MemAvailable` in `/proc/meminfo` is under 2,621,440 kB, SIGTERM the shards **you started**, by
  their PIDs, never the compounded pass, and report. That is the only rule that stops anything. A sampler
  every 2 minutes records each shard's and the compounded pass's RSS (`ps -o pid,rss,etime,cmd -p <pids>`)
  and `MemAvailable`; each shard's lowest RSS in each 30-minute window is reported, and stops nothing. A
  shard's RSS rises to a plateau near 3.1 GB and then stays (SPEC v15 §11.13). Never stop anything you
  did not start. The gate never runs beside the shards.
- If free disk on `/var/lib` falls under 40G, stop the shards the same way and report.

## Expected time

Measured on 16 December: a shard 0.94 sessions a minute (four at once), 314 sessions in about 5.6 hours;
the compounded pass 1.92 a minute, 1,255 sessions in about 10.5 to 11 hours. Two waves of two shards take
about as long as the compounded pass, about 11 hours in all. Report each shard's RSS and sessions at 30
and 60 minutes of each wave, and your estimate from them.

## Step 1: pre-checks (read only)

```bash
cd /opt/paper-trading
git rev-parse HEAD; git status --porcelain                  # the deployed sha; nothing
ST=/var/lib/paper-trading/history; R=/var/lib/paper-trading/replay
RULES=/var/lib/paper-trading/rules-frozen-3ceeea83.json
stat -c '%U:%G %a %y' $ST/HOLDOUT-SEAL.json; sha256sum $ST/HOLDOUT-SEAL.json $RULES
python3 -c 'import json; d=json.load(open("/var/lib/paper-trading/history/HOLDOUT-SEAL.json")); print(d.get("holdout_start"), d.get("holdout_end"), d.get("unsealed"), d.get("rules_sha256"))'
ls -la $R; findmnt -T $R; df -h /var/lib/paper-trading; grep -E 'MemTotal|MemAvailable' /proc/meminfo
pgrep -af 'monday.replay' || echo "no replay running"
```

- The seal: `root:root 644`, sha256 `f80d0601…`, `unsealed` set, `rules_sha256` = the sha256 of `$RULES`.
- `replay/` exists, is empty and is `papertrade:papertrade`. No replay is running.
- Anything else: stop and report.

## Step 2: the run (the compounded pass, and two shards at a time)

```bash
sudo -u papertrade nice -n 19 ionice -c3 taskset -c 7 python3 -u -m monday.replay.cli \
  --store $ST --out $R --rules $RULES --no-coverage-gate --compound-pass > $R/run-compound.log 2>&1 &
for wave in "0 1" "2 3"; do          # one wave at a time; write down each wave's two PIDs
  for i in $wave; do
    sudo -u papertrade nice -n 19 ionice -c3 taskset -c $((i % 2 + 2)) python3 -u -m monday.replay.cli \
      --store $ST --out $R --candidate-dump $R/candidates --rules $RULES --no-coverage-gate \
      --shard $i/4 > $R/run-shard-$i.log 2>&1 &
  done
  # wait for this wave's two PIDs, with the guard running; then the next wave
done
```

No `--unseal`, no `--holdout-start`, no `--coverage`. Each log prints one line per session as it goes
(`<day>  trades …` for a shard, `<day>  compounded equity …` for the compounded pass), so
`wc -l $R/run-*.log` is the progress. A shard's `leaving out K session(s) with no tape` is SPEC §11.7 and
is reported, not fixed.

The guard above runs every 60 seconds while shards run. The compounded pass holds 2.6 to 2.9 GB with a
rare spike (6.0 GB once on 16 December); a shard rises to about 3.1 GB and stays there (SPEC v15 §11.13).
Report the sampler's readings every 30 minutes.

## Step 3: the merge, when all four shards and the compounded pass have exited 0

```bash
sudo -u papertrade nice -n 19 python3 -m monday.replay.cli --store $ST --out $R --rules $RULES \
  --no-coverage-gate --merge 4 > $R/run-merge.log 2>&1; echo "merge exit $?"
```

Only the merge writes the reports and the indexes.

## Step 4: the coverage gate, for the record only, after the shards

One shard at a time on core 3, after the run's shards have exited:

```bash
for i in 0 1 2 3; do
  sudo -u papertrade nice -n 19 ionice -c3 taskset -c 3 python3 -m monday.replay.tape_coverage \
    --store $ST --tape $ST/tape --all --rules $RULES --out $R/coverage-$i.json \
    --pull-list-out $R/pull-$i.jsonl --shard $i/4; echo "gate $i exit $?"
done
```

Record each `verdict`, `gaps_total`, `entry.pending` and `empty.over_ceiling`. Nothing is pulled,
whatever it says. The pull list is every required read, not the gaps.

## Step 5: validate

```bash
for f in $R/index.json $R/holdout/index.json; do
  python3 -m json.tool $f > /dev/null && echo "$f json-ok"
  PORTAL_SEAL_DIR=$ST python3 portal/serve.py --check-index $f       # ok: true, warnings []
done
python3 -c 'import json; c=json.load(open("/var/lib/paper-trading/replay/compound.json")); print(c.get("sessions"))'
sha256sum $ST/HOLDOUT-SEAL.json                                     # still f80d0601…
curl -s 'http://127.0.0.1:8791/api/performance?source=replay' | python3 -c 'import json,sys; s=json.load(sys.stdin).get("source") or {}; print(s.get("present"), s.get("seal_file"), s.get("seal_file_path"))'
```

`compound.json`'s `sessions` must equal the two reports' sessions together. A report whose index does
not pass is not quoted: report it as failed, with the checker's output.

## Step 6: what you send back

1. The deployed sha, start and end times in ET, wall time; the five PIDs; the peak RSS of each process.
2. The 30-minute progress report and estimate; every log's last lines; the merge exit; the gate's four
   results.
3. Every check in step 5, with its output.
4. Both reports, whole, as text (`report.md` and `holdout/report.md`); if too long, the header, the
   books table, `## Curves`, the ranking and paired tests, then the rest.
5. `du -sh` of `replay/`, and `df -h /var/lib/paper-trading`.
6. Anything you changed on the box, as text for BOX-INVENTORY. Nothing is edited in `/opt/paper-trading`.
