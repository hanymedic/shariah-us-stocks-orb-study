# The nine entry-point scripts the units call

These are the programs the systemd units in `monday/deploy/` run. Until 13 December 2026 they existed only on the box, in `/usr/local/bin`, and the tree could not answer what the sampler cost or where it wrote: the unit file was there and the program was not.

Copied off the box on 13 December 2026. Every file's sha256 was checked against the value the box reported before it was committed. **Four of the nine are still byte-identical to the installed copies** (`pt-stage-creds`, `pt-preflight`, `pt-pull`, `pt-status`). The other five are fixed here and the installed copies keep the old behaviour until the next deploy: `pt-env-sample` (13 Dec, the failed write), and `pt_pull_history.py`, `pt-engine-run`, `pt-session-run`, `pt-outer-watchdog` (13 Dec, A2B-45, A2B-11, A2B-12, A2B-07 and the watchdog half of A2B-06). Each row names both hashes where they differ, installed first, and the last one is the tree's.

| Script | sha256 | What starts it | What it does |
|---|---|---|---|
| `pt-stage-creds` | `2548bf02e7e3f4fe` | `ExecStartPre` of six units - engine, backstop, check, preopen, pull, watchdog - with the `+` prefix, so it runs as root | copies `/etc/paper-trading/*.json` into `/run/pt-creds` owned by `papertrade`, and symlinks them into `PT_HOME`. The durable credentials stay root-only and are never written to disk a second time. |
| `pt-preflight` | `54a977289ac5210e` | `ExecStartPre` of the same six, after `pt-stage-creds` | refuses a tree or a `PT_HOME` that is not ready: no venv, python below 3.10, missing or unreadable `config.json`, a credential that is too wide, a placeholder, or not usable JSON. **Exit 78 means configuration, which systemd does not retry.** |
| `pt-engine-run` | installed `6bc9950c4acb5f35`, **this tree `3494783a902de86f`** | `ExecStart` of `paper-trading-engine.service` | writes what the process actually got (cpus allowed, python version, llama-server state, load, memory, tree hash) to `startup.log`, then takes the single-instance lock on a file descriptor and execs `monday.engine run`, so the unit's main process IS the engine (A2B-11). **Exit 75 means another instance holds the lock.** |
| `pt-session-run` | installed `2b13e339f90ba151`, **this tree `5d1d7eac77b795d6`** | `ExecStart` of `paper-trading-close.service` (`close`) and `paper-trading-confirm.service` (`confirm`) | enters the tree, reads `flat_by` / `confirm_by` from the day's `state.json` and runs that engine step when the time has come (A2B-12: the units carry `WorkingDirectory`, and the script no longer depends on it). It refuses to guess a time: an empty, null or `00:00` value is an uninitialised close, not midnight. It refuses a state whose `session_date` is not today's in America/New_York (F10, exit 65): a state left by an earlier day is not closed or confirmed. |
| `pt-pull` | `5f447e3d21c3ad96` | `ExecStart` of `paper-trading-pull.service` (static; started by hand for a run that takes hours) | takes one lock so two pulls cannot overlap, then execs `pt_pull_history.py`. |
| `pt_pull_history.py` | installed `8d6ce9d4e86859c4`, **this tree `13c7c48865ef41eb`** | started by `pt-pull`, not by a unit | fetches one-minute SIP bars session by session into `/var/lib/paper-trading/history`, one file per session, resumable. A session counts as done only when a record says the same universe was pulled for it, at that width or wider (A2B-45). It refuses every session on or after the `holdout_start` in the data root's `HOLDOUT-SEAL.json` (`/var/lib/paper-trading/history`, B2; the old place in the replay directory is read only when the data root has none) while the seal records `unsealed=false`, writes nothing for those dates and exits non-zero; with an open or absent seal it behaves as before. It computes no signal, no baseline and no ranking. |
| `pt-env-sample` | installed `716e473fc839d2a8`, **this tree `d90b07b352e7cddc`** | `ExecStart` of `paper-trading-env-sampler.service` (timer) | appends one JSON line per run: load, runnable, memory available, busy and steal percent, llama-server state, and the engine's pid, affinity, cpu ticks, rss and thread count. `engine_pid` is the process running `monday.engine`; `engine_unit_pid` is the unit's `MainPID` (A2B-11), and one malformed field no longer costs the row (A2B-10). |
| `pt-outer-watchdog` | installed `c3f384760bfe325a`, **this tree `05645e31a9f4c027`** | `ExecStart` of `paper-trading-outer-watchdog.service` (timer) | alerts when the engine unit is not active inside the day's session window, or when `heartbeat.json` has not moved for two minutes. A read it cannot make is an alarm, not a pass (A2B-07), and a pre-open refusal turns the session off only when it is dated today in ET (A2B-06). |
| `pt-status` | `fd6f6d79fa91292d` | nothing - an operator runs it | one screen: units, timers, lock, heartbeat, engine affinity, credentials, pull progress, watchdog logs, the last environment sample, disk and memory. |

## The five scripts fixed here, and the deploy rule that follows

The installed copies keep their old behaviour until the next deploy, and this is the file that decides
whether a deploy installs a fixed copy or excludes it (v166): **a file is installed only when main carries
the fixed copy and its hash is confirmed, and otherwise the file is excluded and the exclusion is written
in the deploy record.** An excluded file is recoverable; a reverted fix is not, and a deploy has already
overwritten a fixed watchdog once tonight.

| Finding | File | What was wrong |
|---|---|---|
| A2B-45 | `pt_pull_history.py` | completion was keyed on the date alone, so a narrow run marked the day done for the pool (270 days recorded complete that had not been pulled at that width; 887 days replaced). The state line now records `universe=`, `requested=`, `symbols=` and `bars=`, and a date is complete only for a universe it was pulled for. |
| A2B-10 | `pt-env-sample` | `pgrep -c` prints `0` and exits 1 on no match, so `|| echo 0` produced "0\n0", jq rejected the row and the sampler exited 1 with nothing written. Every numeric field is checked before jq sees it. |
| A2B-11 | `pt-engine-run`, `pt-env-sample` | `flock file command` forks, so the unit's `MainPID` was the lock wrapper and per-PID memory, cpu and threads described it, not the engine. The lock is now held on a file descriptor and the engine exec'd, and the sampler follows `MainPID` to the `monday.engine` process either way. |
| A2B-12 | `pt-session-run` | the close and confirm steps ran in the caller's directory; the units carry `WorkingDirectory`, the script now enters the tree itself and fails if it cannot. |
| F10 | `pt-session-run` | the close and confirm steps acted on whatever `state.json` held, so a state left by an earlier session would have been closed or confirmed with that day's times. A `session_date` that is not today's in America/New_York is now refused with exit 65 and an ALERT line, and no engine step runs. |
| A2B-07 | `pt-outer-watchdog` | an unreadable `state.json`, a missing `jq`, an unparseable timestamp and an unwritable log directory all read as "nothing to report". Each is a named problem now. |
| A2B-06 | `pt-outer-watchdog` | a pre-open refusal turned the session OFF on the bare presence of the key, so Friday's refusal hid a dead engine all Monday. OFF needs the refusal's day to be today in ET. |

`tests/test_deploy_bin_readme_hashes.py` fails when a row's tree hash and the file disagree, so this table
cannot drift from the scripts again.

## `pt-env-sample` is fixed here, and the installed copy is not

The installed script is `set -uo pipefail` with no `-e` and ends with `exit 0`, so a failed write exited 0 and systemd recorded a successful sample that did not exist. Proved on the box: a root-owned file inside a `papertrade` directory made the next run get `Permission denied` on both writes and still exit 0.

This copy is `set -euo pipefail` and checks all three writes - the directory, `prev.json`, and the append to the day's `host-*.jsonl` - each exiting non-zero with a message naming the path it could not write. **Until the next deploy the box still runs the old behaviour**, so an empty sample set on the box is not yet evidence of a quiet box.

The timer beside it fires eight times a day, not every minute (its calendar's minute field is a literal `00`), so the pair is a monitor that samples hourly and reports success when it wrote nothing. The register records both halves at v154 and v158.

## Two things to know before you run any of these from a checkout

- **`pt_pull_history.py` imports `trading_days`, and which copy it gets depends on where it runs.** On the box it is `/usr/local/lib/paper-trading/trading_days.py` - the pull inserts `PT_LIB` at position 0 of `sys.path`, so the box copy wins there. In this tree it is `trading_days.py` at the repository root, which the same import reaches through `APP_DIR` (the tree root, inserted on `sys.path` immediately after `PT_LIB`). It is the same file: sha256 `1ec38c99293dfdf826cd6914e13a4d1c70d3cd2b015c2129533da3cdce80dd0c`, 3,804 bytes, byte-identical to the box's copy. Nothing else in the tree imports it.
- **Every path in these scripts is the box's:** `/opt/paper-trading` for the tree, `/var/lib/paper-trading` for state, `/var/log/paper-trading` for logs. `APP_DIR`, `PT_HOME`, `STATE_DIR`, `LOG_DIR`, `PT_HISTORY` and `PT_STATE` override them.
