# v01 2026-12-16: the historical report (blind replay, development window only)

**Replaced on 16 December 2026 by `v02_2026-12-16_replay_full_five_years.md`.** This file was written while the holdout was sealed; the owner opened it at 03:58:32Z. Kept as the record. Do not run it.

For the server agent. Run this on the box **after** the redeploy of this commit is swapped in and
§8 of the deploy passed. It reads the stored history and writes the replay report. It places no
order, touches no broker account, and changes nothing in `/opt/paper-trading`.

Everything runs as `papertrade`, from `/opt/paper-trading` (the served tree), at low priority.
Stop and report, without working around it, if any command below refuses, exits non-zero or prints
something this file does not expect.

## What it produces, and whether it accumulates

- `/var/lib/paper-trading/replay/report.md`: the report a person reads.
- `/var/lib/paper-trading/replay/report.json`: the same numbers, machine-readable.
- `/var/lib/paper-trading/replay/index.json`: what the portal draws. Once it exists, the portal's
  replay view shows the run and its seal line reads `True True` on its own.
- `/var/lib/paper-trading/replay/compound.json`: the compounded account.

The report carries two curves.

- **Independent curve (the verdict).** Every replay day starts from $100,000, and the days' P&L is
  added up.
- **Compounded account.** It runs day after day: every session starts from the equity the session
  before ended with, so yesterday's P&L changes today's share counts.

Both appear under `## Curves (§11.5)`. The report's header says which curve is the verdict and
why: the compounded curve is path-dependent and inflates the latest years (SPEC §11.5, A2B-52).

The report is made by this tree's code. That code holds SPEC v11, including the five
methodology decisions of 15 December:

- B counted per entry signal.
- QQQ open-to-close summed.
- The paired daily-difference test.
- Averages start at the first tradable day.
- Missed trades counted with `>=`.

## The holdout stays sealed: what the code does, and what you check

The seal is `/var/lib/paper-trading/history/HOLDOUT-SEAL.json` (sha256 `4ff6530e…`, as in
BOX-INVENTORY). The code enforces it in four ways:

- The boundary comes from the seal. A `--holdout-start` that disagrees with the seal is refused,
  and nothing runs.
- Every session on or after the boundary is held back unless the seal records an authorized
  unseal. The run prints `holding back N session(s) from <date>`, and `report.json` records
  `meta.holdout_sessions_held_back`.
- `--no-holdout` is refused on a sealed data root.
- `--rules` re-checks the seal: a rules file whose sha256 differs from the seal's is refused.

**Never pass `--unseal`, `--no-holdout` or `--day`, and never edit or move the seal.**

You check:

- the seal's sha256 before and after the run is still `4ff6530e…`;
- the run printed `holding back N session(s)` with N > 0;
- `meta.holdout_sessions_held_back` equals that N;
- no day in `report.json`'s day list is on or after the boundary.

## Time window and stop rule

The session must not overlap this run. Run it tonight, after the swap. On this box it must be
finished by **08:00 ET**. Check the time with `TZ=America/New_York date`.

- If 08:00 ET comes and the run has not finished, stop the replay processes **you started**, by
  their PIDs (`kill <pid>`). Leave everything else running.
- Write no `index.json` by hand. Only the merge writes it, so a stopped run leaves none, and the
  portal keeps showing no replay.
- Report how far it got. The rerun starts after 16:00 ET, after the day's confirm, and runs the
  same steps from step 4.
- If free disk on `/var/lib` falls under 40G at any point, stop the same way and report.

Priority for every command: `nice -n 19 ionice -c3`. The engine's cores (2-5) are idle overnight,
so the shards use them. The compounded pass uses core 6.

## Step 1: pre-checks (read only)

```bash
cd /opt/paper-trading
git rev-parse HEAD                       # the deployed sha from the redeploy prompt
H=/var/lib/paper-trading/history
sha256sum $H/HOLDOUT-SEAL.json           # 4ff6530e...
python3 -c 'import json; d=json.load(open("/var/lib/paper-trading/history/HOLDOUT-SEAL.json")); print(d.get("holdout_start"), d.get("unsealed"), d.get("rules_sha256"))'
ls -l $H/splits.json $H/days.json        # both must exist
ls $H/tape | wc -l; ls $H/tape | head -1; ls $H/tape | tail -1
df -h /var/lib/paper-trading
```

- Write down `holdout_start` from the seal as `HS`. `unsealed` must be empty, null or false. If it
  is anything else, stop and report.
- Missing `splits.json` or `days.json`: stop and report.

**The frozen rules file.**

```bash
ls -l /var/lib/paper-trading/rules-frozen.json && sha256sum /var/lib/paper-trading/rules-frozen.json
```

- Its sha256 must equal the seal's `rules_sha256`.
- If the file is missing, run `sha256sum monday/config.json`. If that equals the seal's
  `rules_sha256`, make the file as a byte copy:
  `cp monday/config.json /var/lib/paper-trading/rules-frozen.json`
- If neither matches, stop and report. Never make a rules file whose sha differs from the seal's,
  because the run refuses it anyway.

## Step 2: set the old replay folder aside

`/var/lib/paper-trading/replay` holds about 27G from an earlier run and no `index.json`. A new run
needs a clean folder, so its shard files cannot mix with old ones. Look first:

```bash
ls -la /var/lib/paper-trading/replay | head -50
```

Stop and report instead of moving anything if the folder holds a `tape` directory or day tape
files (`YYYY-MM-DD.json`). The tape belongs in `history/tape`.

Otherwise move it aside; it is the same filesystem, so this is instant and loses nothing:

```bash
mv /var/lib/paper-trading/replay /var/lib/paper-trading/replay-before-2026-12-16
install -d -o papertrade -g papertrade /var/lib/paper-trading/replay
```

If a `HOLDOUT-SEAL.json` was in the old folder, it stays there with it. The seal in force is the
one in `history/`.

## Step 3: the coverage gate (no credentials, simulates nothing)

```bash
cd /opt/paper-trading
HS=<holdout_start from the seal>
R=/var/lib/paper-trading/replay
for i in 0 1 2 3; do
  sudo -u papertrade nice -n 19 ionice -c3 taskset -c $((i+2)) python3 -m monday.replay.tape_coverage \
    --store /var/lib/paper-trading/history --tape /var/lib/paper-trading/history/tape --all \
    --holdout-start $HS --rules /var/lib/paper-trading/rules-frozen.json \
    --out $R/coverage-$i.json --pull-list-out $R/pull-$i.jsonl --require-zero --shard $i/4 &
done; wait
```

Every one of the four must exit 0. If any exits 2, the tape has gaps.

**If the gate fails: the data pull.** Report the gate's summary first: how many days and which
ones. Wait for the owner's yes, because the pull calls the market-data API. Then pull with one process,
as REPLAY-RUNBOOK §0 says:

- The fetcher writes `<out>/tape/<day>.json`, so `--out` is the history folder:
  `python3 -m monday.replay.tape_fetcher --store /var/lib/paper-trading/history --out
  /var/lib/paper-trading/history --pull-list $R/pull-<i>.jsonl --workers 8`.
- Run it once per pull list, one after the other, never two at once.
- The keys are `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY`, read from the box's existing paper
  account file into the environment. Never print them.
- The fetcher refuses sealed holdout days by itself.
- Then run step 3 again.

## Step 4: the run (four shards and the compounded pass, in parallel)

```bash
COV=$R/coverage-0.json,$R/coverage-1.json,$R/coverage-2.json,$R/coverage-3.json
RULES=/var/lib/paper-trading/rules-frozen.json
ST=/var/lib/paper-trading/history
for i in 0 1 2 3; do
  sudo -u papertrade nice -n 19 ionice -c3 taskset -c $((i+2)) python3 -m monday.replay.cli \
    --store $ST --out $R --candidate-dump $R/candidates --rules $RULES --holdout-start $HS \
    --coverage $COV --shard $i/4 > $R/run-shard-$i.log 2>&1 &
done
sudo -u papertrade nice -n 19 ionice -c3 taskset -c 6 python3 -m monday.replay.cli \
  --store $ST --out $R --rules $RULES --holdout-start $HS --coverage $COV --compound-pass \
  > $R/run-compound.log 2>&1 &
jobs -l                                   # write down the five PIDs: these are yours to stop
wait
grep -h "holding back\|leaving out\|Nothing was run\|Error\|Traceback" $R/run-*.log
```

Every log must say `holding back N session(s) from $HS` with the same N, and none may say
`Nothing was run`, `Error` or `Traceback`. A shard's `leaving out K session(s) with no tape` is
SPEC §11.7 and is reported, not fixed.

Then merge. Only this step writes `report.md`, `report.json` and `index.json`:

```bash
sudo -u papertrade nice -n 19 python3 -m monday.replay.cli --store $ST --out $R --merge 4 \
  > $R/run-merge.log 2>&1; echo "merge exit $?"
```

## Step 5: validate, then check the portal

```bash
python3 -m json.tool $R/index.json > /dev/null && echo json-ok
python3 portal/serve.py --check-index $R/index.json            # ok: true, warnings []
python3 -c 'import json; m=json.load(open("/var/lib/paper-trading/replay/report.json")).get("meta",{}); print(m.get("holdout_start"), m.get("holdout_sessions_held_back"), len(m.get("days_without_tape") or []))'
python3 -c 'import json; c=json.load(open("/var/lib/paper-trading/replay/compound.json")); print(c.get("sessions"))'
sha256sum /var/lib/paper-trading/history/HOLDOUT-SEAL.json      # still 4ff6530e...
curl -s 'http://127.0.0.1:8791/api/performance?source=replay' | python3 -c 'import json,sys; s=json.load(sys.stdin).get("source") or {}; print(s.get("present"), s.get("seal_file"), s.get("seal_file_path"))'
```

- The last line must print `True True /var/lib/paper-trading/history/HOLDOUT-SEAL.json`.
- `compound.json`'s `sessions` must equal the report's `sessions_run`. If the report says the
  compounded account is `not measured`, report its `error`.

A run whose index does not validate is not quoted. Report it as failed, with the checker's output.

## Step 6: what you send back

1. The deployed sha (`git rev-parse HEAD`), the start and end times in ET, and the wall time.
2. Each step's result: the gate (4 × exit 0, or the gap summary), the run logs' `holding back`
   and `leaving out` lines, and the merge exit code.
3. Every check in step 5, with its output.
4. The whole of `report.md`, as text. If it is too long for one message, send:
   - its header;
   - the books table;
   - `## Curves (§11.5)`;
   - the ranking and paired-test section;
   - the rest next.
5. `du -sh` of `/var/lib/paper-trading/replay` and of `replay-before-2026-12-16`, and `df -h
   /var/lib/paper-trading`.
6. Anything you changed on the box: only the folder move in step 2, plus `rules-frozen.json` if
   step 1 made it. Write it as text for BOX-INVENTORY; do not edit any file in `/opt/paper-trading`.

## Expected cost on this box

- The development window is the stored sessions before the seal's boundary, about 1,000.
- The runbook measured about 12-13 s per session on one core. The four shards take about 1 hour
  together.
- The compounded pass is one sequential process over the same days, about 3-3.5 hours. It is the
  long pole.
- The gate is minutes.
- Expect about 4 hours from step 3 to the end. The earlier full run on this box also took about
  4 hours.
- The candidate dump is the bulk of the disk, about 20-25G for four years (the old folder was 27G
  for five). There is 154G free.
