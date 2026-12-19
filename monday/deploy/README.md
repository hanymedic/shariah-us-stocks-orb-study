# Deploying the Monday engine on the box that runs it

Ubuntu, Python 3.10 in a virtualenv at `/opt/paper-trading/.venv`, a non-root user `papertrade`, paper keys only.

**This file described a different machine until 13 December 2026.** It named `/opt/paper-trading-orb`, `User=trader`, `PT_HOME=/opt/pt-sessions/current` and an install step of `cp monday/deploy/paper-*.service /etc/systemd/system/`. **None of those paths or that user existed on the box, and the install step was never run**, which is why the box sat two generations behind a deploy nobody performed and ran a tree nobody could name. What follows is the machine that exists, written from the unit files installed on it.

## 1. Layout

```
/opt/paper-trading/                 the repository tree, unpacked from a verified bundle
/opt/paper-trading/DEPLOYED         commit, tree hash, bundle sha256, deployed_at (UTC)
/var/lib/paper-trading/current/     PT_HOME: config.json, creds, state.json, log/, heartbeat.json
/var/log/paper-trading/engine/      engine.out.log, engine.err.log, backstop.log
/etc/paper-trading/                 credentials, root 0600, staged into tmpfs at start
/usr/local/bin/pt-preflight         refuses a tree or a PT_HOME that is not ready
/usr/local/bin/pt-stage-creds       copies credentials out of /etc into tmpfs
/usr/local/bin/pt-engine-run        the engine's entry point in the venv
/usr/local/bin/pt-outer-watchdog    the process that reports a dead engine
```

All nine of those scripts are in this tree now, at [`monday/deploy/bin/`](bin/README.md), with a table saying which unit starts which one. Eight are byte-identical to the installed copies; `pt-env-sample` is fixed here and the box keeps the old behaviour until the next deploy.

## 2. The units, and which generation each came from

| Unit | Schedule | Restart | Why |
|---|---|---|---|
| `paper-trading-engine.service` | started by its timer | `on-failure` | one process per session: it exits 0 at the confirmation, and a clean exit is success |
| `paper-trading-engine.timer` | `Mon..Fri 07:00 America/New_York`, `Persistent=false` | - | the timer does not start a missed session by itself: a box that was down at 07:00 does not start the engine at boot; the outer watchdog reports the miss. An engine started by hand recovers under SPEC §2.9 |
| `paper-trading-backstop.service` | started by its timer, then waits for the session's own flatten | `on-failure` | checks the day's close at its own instants, not at a fixed time |
| `paper-trading-backstop.timer` | `Mon..Fri 12:40 America/New_York`, `Persistent=true` | - | fires early and lets the runner wait, so an early close is covered and a normal session is not flattened at noon |

`Restart=on-failure` with `RestartPreventExitStatus=75 78` is deliberate: 75 is another instance holding the lock and 78 is a configuration refusal, and retrying either turns one honest failure into a loop. The installed generation had `Restart=always`, which was right for a process that never ended and is wrong for one that ends every session.

## 2a. Enabling them

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now paper-trading-engine.timer
sudo systemctl enable --now paper-trading-backstop.timer
sudo systemctl enable --now paper-trading-outer-watchdog.timer
```

**Naming a unit is not installing it.** The engine timer is what starts the day's process and the backstop timer is what runs the net; a README that lists them without the enable lines installs a net that never runs. The backstop writes `alert_backstop.json` when the day's flatten or its confirmation is missing, and nothing sends that file anywhere yet, so on a session someone has to read it.

Hardening kept from the installed generation: `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ProtectHome`, `ProtectKernelTunables`, `ProtectControlGroups`, `RestrictSUIDSGID`, `LockPersonality`, `RestrictAddressFamilies`, and `ReadWritePaths` limited to `/opt/paper-trading`, `/var/lib/paper-trading` and `/var/log/paper-trading`.

## 2a-bis. The portal, the day's archive and the running-total series (PS1, PS2)

* **Each day is archived at the confirmation.** `/var/lib/paper-trading/current` (PT_HOME) is one directory every session overwrites. At the end of the session's confirmation the engine copies `portal_live.json` and `close_confirmation.json` from PT_HOME into `/var/lib/paper-trading/sessions/<session_date>/` (`monday/archive.py`): built in a temporary directory and renamed into place, never replacing an existing day's archive with fewer files or an older `asof`, and refusing a payload whose date is not the session's. The root is `$PT_SESSIONS`, default `/var/lib/paper-trading/sessions`; the outcome is in `log/system.jsonl` (`session_archived`, `session_archive_skipped`, `session_archive_failed`) and in `state.json`'s `session_end.archive`. Days before the first archive are not reconstructed.
* **The performance view reads the archived days and PT_HOME.** The portal unit passes `--sessions /var/lib/paper-trading/sessions` (P2) and `--home /var/lib/paper-trading/current`; the view shows both, and a day held in both once, from the record with the later `asof`. Before the first archive exists it shows the current session, as it did before P2.
* **The portal's running-total series has a directory it can write.** `paper-trading-portal.service` keeps `/var/lib/paper-trading` read-only and sets `PORTAL_SERIES_DIR=/var/lib/paper-trading-portal`, its own `StateDirectory=paper-trading-portal`, which systemd creates for `User=papertrade`.
* **None of this is live until the units are installed by hand.** The repository's copy of `paper-trading-portal.service` changed; the box keeps its own until it is copied over:

```bash
sudo cp /opt/paper-trading/monday/deploy/paper-trading-portal.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart paper-trading-portal.service
```

  The archive itself needs no unit change: it runs inside the confirmation (`pt-session-run confirm`), which already writes under `/var/lib/paper-trading`.

## 2b. The installed generation, and six things a reader will otherwise misread

The units in this directory are the ones installed on the box, dumped from `/etc/systemd/system` with their headers and comments intact. Their state as of 13 December 2026:

| Unit | State | Active |
|---|---|---|
| `paper-trading-engine.service` | enabled | inactive (starts at 07:00) |
| `paper-trading-engine.timer` | enabled | active, next fire Mon 07:00 ET |
| `paper-trading-preopen.service` / `.timer` | static / enabled | inactive / active, 09:20 ET |
| `paper-trading-check.service` / `.timer` | static / enabled | failed / active, next 09:30:30 ET |
| `paper-trading-close.service` / `.timer` | static / static | inactive / active |
| `paper-trading-confirm.service` / `.timer` | static / static | inactive / active |
| `paper-trading-backstop.service` / `.timer` | static / enabled | inactive / active, 12:40 ET |
| `paper-trading-backup.service` / `.timer` | static / enabled | failed / active, every 15 min |
| `paper-trading-outer-watchdog.service` / `.timer` | static / enabled | inactive / active, every 60 s |
| `paper-trading-env-sampler.service` / `.timer` | static / enabled | inactive / active, market hours |
| `paper-trading-watchdog.service` | **disabled** | inactive |
| `paper-trading-portal.service` | enabled | active |
| `paper-trading-pull.service` | static | inactive |

1. **Three units have no timer and that is correct for all three:** the portal (a web service), the watchdog (disabled, see below) and the pull (static, started by hand for a run that takes hours).
2. **There are two watchdogs and they are different things.** `paper-trading-outer-watchdog.timer` is enabled and is the session-window aware one that alerts after two minutes of silence. `paper-trading-watchdog.service` is the older in-engine one and is **disabled**. An instruction to "enable the watchdog" that names the second is wrong.
3. **`paper-trading-check.service` reads `failed` because it was run by hand on a closed market.** The timer is enabled and fires at 09:30:30 ET.
4. **`paper-trading-backup.service` fails every 15 minutes, and it is not a deploy regression:** `head_backup.sh` reads `$PT_HOME/log/head.json`, which the engine writes during a session, and no session has run on this box. It resolves itself after the first session.
5. **`paper-trading-close.timer` and `paper-trading-confirm.timer` are static with no `[Install]` block and are currently active**, which means they were started by hand and **will not come back after a reboot**. That is a real gap and it is not papered over here by inventing an `[Install]` section.
6. **The engine timer's `Persistent=false` is deliberate:** the timer does not start a missed session by itself, so a box that was down at 07:00 does not start the engine at boot hours later, and the outer watchdog reports the miss. It says nothing about an engine started by hand: that one recovers the day's bars and trades inside the entry window under SPEC §2.9.

## 3. The deploy, in three lines

```bash
# 1. the tree is the commit that passed the suite, unpacked from a bundle whose sha256 was checked
# 2. record what is on the box, so a tree that never starts still has a provenance record
git -C /opt/paper-trading rev-parse HEAD        # and the tree hash, into /opt/paper-trading/DEPLOYED
# 3. that commit goes into the session's evidence header, beside the tree hash
```

**The deploy is "check out this commit", not "pull the branch".** Nothing in this repository can tell you what is running on the box; `/opt/paper-trading/DEPLOYED` is the only thing that can, and it is written by the deploy rather than by the engine, so it does not change the content hash the engine records.

## 4. What still needs a human

- **The mail relay.** The watchdog writes `watchdog_alerts.jsonl` and `alert_backstop.json`; neither is sent anywhere until an SMTP relay or API credential is configured. On a session, someone has to read them.
- **SIP entitlement.** `data.feed` is `sip`; without Algo Trader Plus the stream refuses the subscription and the watchdog reports a feed drop.
- **The first fill's flatten.** `cancel_exit_legs` refuses to sell while a leg's read fails, which closes the dangerous path; whether the broker accepts a DELETE on a leg of a filled bracket has not been seen on a real account yet. The 09:30:30 check settles it before the 09:39 entry window.

## 5. Five things the deploy teaches the hard way

Written on the box, after each of these cost someone a cycle. They are here rather than in a note because this is the file the next person writing a unit will read.

1. **The bundle carries branch refs and no `HEAD`**, so a plain `git clone` of it leaves the tree empty and `rev-parse` fails. Check out the verified sha explicitly and confirm the head and the tree hash before deploying anything.
2. **`deploy-merged.sh` takes the source directory from the first seven characters of the commit**, so an eight-character directory name stops it at precondition 0. Name the directory from the commit the way the script expects.
3. **`PrivateTmp=true` hides `/tmp` from anything a unit runs.** A test payload or a staged file has to live inside the unit's own view of the filesystem, not in a `/tmp` that the service cannot see.
4. **`DEPLOYED` carries two hashes and they are not interchangeable:** `tree_hash` is git's `rev-parse HEAD^{tree}`, `content_hash` is the `.py` recipe. Quote the one you mean.
5. **A unit that is meant to be started by its timer must not also be `WantedBy=multi-user.target`.** A unit that is both gets started at boot as well, so a reboot runs it at the wrong time instead of at its scheduled instant - which is exactly what happened to the engine service, and why its `[Install]` block is disabled on the box and its inclusion is a decision for after the first session.
