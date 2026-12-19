# shariah-us-stocks-orb-study

**A closed research project.** This is a five-year study of an opening-range breakout day-trading
system on the 100 most-traded Shariah-compliant US stocks (drawn from the S&P 500 and Nasdaq-100
Shariah lists), run on Alpaca paper accounts and replayed over 1,254 sessions from 14 December 2021
to 11 December 2026, with the last 251 sessions sealed as a holdout until the rules were frozen.

**Result: no book supports live trading.** Every book (V0 to V7) and both accounts (A and B) lost
money over the five years, in development and in the holdout, and none beat buying and holding QQQ.
The losses come before slippage, so they are not a cost problem: the entry has no edge. Compounding
makes the loss larger. The full study is `docs/study/v07_2026-12-18_Sharia-compliant_US_stocks_five_year_auto_trade_study.pdf`, its
independent recomputation is in `docs/study/verification/`, and the final rules are
`docs/specs/SPEC-v17-2026-12-18.md`.

**What is in this copy.** The live engine (`monday/`), the replay (`monday/replay/`), the portal
(`portal/`), the universe build (`universe/`), the specifications, the study reports and the review
record, as they stood at the project's last commit. The project is no longer worked on and no live
engine runs.

**What is not.** This is a fresh copy with no git history. The records of the private server that ran
the experiment (`docs/BOX-INVENTORY.md`) and the deploy prompts given to the agent that operated it
(`instructions/`) are left out; each has a short note in its place. The replay run instructions are kept. No keys, account
numbers or credentials were found in the tree or its history; the engine reads them from files outside it.

**Not financial advice.** Paper trading only. Nothing here is a recommendation to buy or sell anything.

---

The rest of this file is the project's own README as it stood at the last commit.


**Revision of 18 December 2026, evening (SPEC v17):** the 15:50 flatten cancels an OCO by its group and
waits for the broker to free the shares before it sells, and the backstop sells what the flatten left,
under the engine's lock (§7.16), after 23 CMI were held overnight in account B on 17 December; a
`HALT_ENTRIES` file stops new entries without stopping the engine (§7.17). V7 failed its own test and does
not go live (§11.15); a VIX regime filter was tested on the development window and not adopted (§11.16).
The checked study is published as `docs/study/v07_2026-12-18_Sharia-compliant_US_stocks_five_year_auto_trade_study.pdf`
(`docs/specs/SPEC-v17-2026-12-18.md`).

**Revision of 18 December 2026 (SPEC v16):** V7, a shadow of V4 that waits for the price to come back to
the opening-range high and hold above it before buying, with V4's shares, stop and exits; measured in the
replay with `--retest-v7` on the tape already on the box, and judged by a test declared before the run
(`docs/specs/SPEC-v16-2026-12-18.md` §8.8, §11.15). The live engine and every published figure are unchanged.

**Revision of 17 December 2026 (SPEC v15):** the engine is pinned to cores 4 and 5, so no replay process
shares a core with a live session; the five-year run's memory guard and the memory it measured are written
down, and a deploy's code comes from GitHub through the server agent (`docs/specs/SPEC-v15-2026-12-17.md`
§0.F CORES, §11.13, §16). Every figure the replay reports is unchanged.

**Revision of 16 December 2026, afternoon (SPEC v14, carried whole by v15):** the second five-year run lost a shard for memory:
each replay shard kept both of every session's results whole until its report. A session's result now keeps
what the report reads, each shard writes its candidate dump to its own folder, and the box runs two shards at
a time beside the compounded pass (`docs/specs/SPEC-v15-2026-12-17.md` §0.F SHARDMEM and CAND, §11.13).
Every figure the replay reports is unchanged.

**Revision of 16 December 2026, morning (SPEC v13, carried whole by v15):** the live pre-open's minute read had a fixed
page cap that the read outgrew, and the engine refused every start from 07:00 ET; the cap is now computed
from the read's window (`docs/specs/SPEC-v15-2026-12-17.md` §0.F PAGECAP). Every rule below is unchanged.

**Revision of 16 December 2026, night (SPEC v12, carried whole by v15):** the replay's missed book is priced session by session (the
five-year run of 16 December was killed for memory without it), the compounded pass is about twice as fast
with every number the same, and the rerun after the unseal is a plain run; the owner's decisions of 16
December and the box's replay procedure are in `docs/specs/SPEC-v15-2026-12-17.md` §11.13 and §14 and Appendix B.00a.
The rest of this file is the 15 December revision below.

**Revision:** 15 December 2026, describing the SPEC v11 tree, merged to `main` on the owner's order of 15
December 2026 (before it, `main` was `3bc935b`, SPEC v10). The status table
in §1 is rewritten at each release; the revision line says which commit this copy describes, so a reader
can tell whether they are holding a current one.

**What changed at this revision (SPEC v11, 15 December 2026).** One rule, by the owner's decision of 15
December 2026: the shadow book enters exactly like the virtual books, a resting limit at V0's offset on
the decision quote, cancelled if not filled inside the window (decision 33). Every other defect the second
review found is fixed, so the code does what the specification says: the live accounts' leg adoption, the
confirmation, a timed-out order post, `realized_net`, wide-spread quote defects and partial fills; the
live universe ranking, now read from the prior 20 sessions' regular-hours minutes with the replay's own
function; the books' and the shadow's decision quote; half-day post-close prints; a daily session archive
the portal reads; and no test can reach the network. The owner also had the method and the arithmetic of
every figure the replay reports checked against the specification and hand-checked: B's fill rate, a B
half's before-cost result, the ranking band, the missed book, the averages, the drawdown and the coverage
gate were wrong in places and are fixed. Every fix is written out in full, with its file and line, what
the code did, how it was reproduced, its effect, the fix, the test and the commit, in SPEC v11 §0.F. The five
questions that review put to the owner (§0.F Part 5b) the owner answered by accepting every recommendation
(decision 34), and the code now does them: one trade of B is one entry signal; QQQ's deployed return is
open to close, summed; books are compared by a paired test on the per-session difference, with a V5 − V0
line and A and B against V0 in their own table; the per-session statistics start at the first tradable
day; and a missed entry's displaced trade may be a lower-ranked fill in the same minute (§0.F Part 6).
**Deploying it:** [`docs/DEPLOY-v11-2026-12-15.md`](docs/DEPLOY-v11-2026-12-15.md).

A paper-trading system for US equities. It runs an opening-range-breakout strategy against a
Shariah-screened pool of 190 NASDAQ-100 and S&P 500 names, decides once per completed one-minute candle,
and writes every decision to a hash-chained log that can be verified from the files alone. It trades
against Alpaca's **paper** endpoint only: it places no live orders and holds no live keys. Alongside the
two paper accounts it runs eight virtual books, a shadow book for the names that did not qualify, a
paired per-entry ledger, and a blind five-year replay whose results are the basis for any decision about
real money.

The strategy, the exits, the books and the replay's information rule are specified in
[`docs/specs/`](docs/specs/). This file describes the software: what it is, how it is built, how to run
it and how to test it. **Where this file and the specification disagree, the specification wins.**

## 1. Status

| Area | State on 15 December 2026 |
|---|---|
| Engine | Runs on the box under systemd. One process per session, one SIP connection, two paper accounts, eight virtual books, a shadow book and the paired ledger. |
| Deployed tree | A verified bundle unpacked at `/opt/paper-trading`, with `DEPLOYED` recording the commit, the tree hash and the bundle's sha256. |
| Suite | On this revision (`b5d7a8a`): 1,713 pass, 47 skip, 0 fail, exit 0, in one process; the portal's suite is 184 pass, 2 skip. No test can open a connection to anything but loopback. Thirteen of the skips are evidence tests that need the recorded 11 December session, which lives on the `recorded-session-2026-12-11` branch rather than in this tree; they pass wherever it is present. See §6. |
| Specification | v17 (`docs/specs/SPEC-v17-2026-12-18.md`) is in force from the evening of 18 December 2026: the flatten and the backstop end flat, an entry-halt file, V7's verdict and the closed VIX question, on top of v16 (18 December 2026), which added V7, the retest-entry shadow of V4 (§8.8, §11.15), to v15's rules: v11's rules, the owner's decisions of 16 December (no more data pulls; the rules final and the holdout opened once), the replay's memory, speed and rerun fixes, the box's replay procedure, the live pre-open read's page cap sized from its window, the replay shards' memory and candidate dumps, the engine's cores apart from the replay's, the run's memory guard and the deploy from GitHub through the server agent. It stands on its own; the earlier versions are history. |
| Deploy scripts | Nine scripts at `monday/deploy/bin/`, installed to `/usr/local/bin`, with a hash table beside them that a test keeps true. One changed at this revision: `pt-session-run` refuses a stale session date (F10). The portal unit changed too (P2, PS2) and is installed by hand. Five of the nine are executed by the suite; `pt-preflight`, `pt-pull`, `pt-stage-creds` and `pt-status` are not. |
| Close and confirm units | Carry `WorkingDirectory=/opt/paper-trading` in the tree; the box carries the same key as a drop-in. Neither unit had run before Monday 15:50. |
| Replay | Runs from a bundle of the same tree that is deployed. The five-year run has not been made. The holdout seal now lives at the data root, `/var/lib/paper-trading/history/HOLDOUT-SEAL.json`; the box's seal has to be moved there at the next deploy. |

Nothing in this repository is production-ready for real money, and nothing in it is presented as
verified beyond the tests named in §6 and the records in `docs/CHANGELOG-DECISIONS.md`.

## 2. Architecture

One process per session. The cycle runs from 09:25 ET to the session's own close: read the feed, decide
on each completed candle, act, log, and repeat. The modules and what each owns:

| Path | What it owns |
|---|---|
| `monday/engine.py` | The cycle: pre-open, signals, entries, exits, the flatten, the confirmation, the heartbeat, and the state file. |
| `monday/signals.py` | The seven entry conditions, VWAP, EMA9, the five-minute ATR, the opening range and the session clock. |
| `monday/books.py` | The eight virtual books (V0–V6b), each a whole account with its own slots, cash, cooldown and stop ban. |
| `monday/ledger.py` | The paired ledger: one record per real entry, A's path and B's path evaluated minute by minute. |
| `monday/accounts.py` | The two paper accounts and their orders: the limit entry, A's bracket, B's split, the daily stop. |
| `monday/marketdata.py` | The SIP stream, the quote cache, the halt feed and the REST snapshots. |
| `monday/shadow.py` | The shadow book for ranks 101–190. |
| `monday/sizing.py` | One sizing function, shared by the live account and the replay. |
| `monday/watchdog.py` | The verdict an operator reads: unit state, chain, alerts and the heartbeat's age. |
| `monday/report.py` | The daily report and the account snapshot. |
| `monday/portal.py` | The dashboard payload. |
| `monday/replay/` | The blind five-year replay: its own engine, books, report, index, holdout gate and tape fetcher. |
| `monday/deploy/` | The systemd units, the nine entry-point scripts and the operator README. |
| `portal/` | The dashboard: `serve.py`, the browser code and the fixtures its tests use. Two tabs, live and historical, in the address bar, drawing the same books in the same order with the same columns; only where the numbers come from changes. |
| `tools/` | The pre-open paper-account check, the positional sweep and the session-overrides generator. |
| `universe/` | The 190-name pool, the top hundred, the manifest and the builder. |
| `legacy/` | The earlier engine, kept so the recorded sessions still verify. It is not run. |

**The dashboard has two tabs, and the tab is in the address bar** (`#/live`, `#/historical`), so a
reload, a bookmark and a shared link all land on the same one. Both tabs draw the same books in the
same order with the same columns; the difference is where the numbers come from, today's session for
one and the five-year replay's index for the other. Every panel names what it is waiting for rather
than drawing a blank one: with nothing on disk the page still draws its shell and says that no session
has run yet and when the engine next will, and the historical tab says the replay has not written its
index and that the panel fills in on its own. **Nothing on the page or in its payload names a path on
the server** - the payload says which source a number came from, not where that source lives.

## 3. Install and run

The box is Ubuntu with Python 3.10 in a virtualenv at `/opt/paper-trading/.venv`, a non-root user
`papertrade`, and paper keys only. The layout:

```
/opt/paper-trading/                 the repository tree, unpacked from a verified bundle
/opt/paper-trading/DEPLOYED         commit, tree hash, bundle sha256, deployed_at (UTC)
/var/lib/paper-trading/current/     PT_HOME: config.json, creds, state.json, log/, heartbeat.json
/var/log/paper-trading/engine/      engine.out.log, engine.err.log, backstop.log
/etc/paper-trading/                 credentials, root 0600, staged into tmpfs at start
/usr/local/bin/pt-*                 the nine entry-point scripts the units call
```

From a checkout, the suite needs only the development requirements:

```bash
pip install -r requirements-dev.txt
python3 -m pytest
```

On the box the engine runs under systemd. The 21 units in `monday/deploy/` are installed in
`/etc/systemd/system` and enabled; the timer that starts the day is
`paper-trading-engine.timer` (07:00 America/New_York, `Persistent=false`), and the net around it is
`paper-trading-backstop.timer` and `paper-trading-outer-watchdog.timer`:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now paper-trading-engine.timer
sudo systemctl enable --now paper-trading-backstop.timer
sudo systemctl enable --now paper-trading-outer-watchdog.timer
```

**The deploy script is not in this repository.** It lives on the box, and it installs four units from
`/root/deploy-units` rather than from the tree; that is recorded here from the box and cannot be checked
from this tree. What the tree does carry is the units themselves, and a bundle of the fixes' branch
carries no `monday/deploy/` at all — so a deploy of such a bundle installs no unit and leaves the
installed ones alone.

**`paper-trading-close.service` and `paper-trading-confirm.service` are installed by hand**, not by the
deploy, and both need `WorkingDirectory=/opt/paper-trading`: the script they run ends in
`exec "$PYTHON" -m monday.engine` with no `cd` and no `PYTHONPATH`, and systemd's default working
directory is `/`, from which the package does not import. The tree carries the key; the box carries it as
a drop-in. Neither unit had ever run before the first Monday close.

The operator document is [`monday/deploy/README.md`](monday/deploy/README.md): the layout on the machine,
which unit starts which script, the schedules, and how to tell whether a session ran.

## 4. Configuration

The engine reads `$PT_HOME/config.json` — `/var/lib/paper-trading/current/config.json` on the box — not
`monday/config.json` in the tree. The tree's copy is the reference the box's is checked against; editing
the tree's copy changes nothing until a deploy puts it there.

The file has ten sections: `session` (start capital, timezone, the code-freeze window, the pre-open, the
entry window, the flatten and confirmation times, the daily-stop percentage), `data` (feed, stream URL,
channels, page limits, the bar and quote age limits, the latency warning), `universe` (pool, size,
liquidity look-back, what the ranking is computed on), `rules` (position size, slot count, deployment cap,
cash guard, stop and target percentages, spread cap, volume multiple, EMA period, cooldown), `execution`
(order type, limit offset in cents and bps with its cap, time in force, the B split, commissions and
slippage), `accounts` (A and B), `books` (V0–V6b), `inplay`, `watchdog` (feed-drop and heartbeat
staleness) and `log_files`.

**The `books.V4.atr_mult` key changed meaning on 13 December.** V4 takes the calibrated `k`, the same
multiplier V2 takes, because the specification defines V4 as V1 + V2 + V3 and V2's declared change is the
stop width `k × ATR(14)`. Both V2 and V4 therefore declare `atr_mult: null`, the calibration supplies the
value before 09:30, and a book with `stop: "atr"` and no multiplier takes no entries rather than falling
back to 1.0. `atr_mult_source` records the pool the calibration measures and, in V4, the specification
line that makes V4 inherit it.

## 5. The books

| Book | The rule that distinguishes it |
|---|---|
| V0 | The approved rules exactly, A's exits. Every other book is measured against it. |
| V1 | V0 restricted to the top twenty names by relative volume at 09:35. |
| V2 | V0 with the stop at `k × ATR(14)` on five-minute bars instead of a fixed percentage. |
| V3 | V0 with no target: hold to the flatten with the same stop. |
| V4 | All three changes together: V1 + V2 + V3. |
| V5 | V0 with a 5 bps entry offset, capped at 6 bps. |
| V6a | No target; a floor at `max(entry × 1.013, entry + 0.60 × (HWM − entry))` once a trade prints ≥ entry × 1.013. |
| V6b | The same, with the first floor at `entry × 1.0065`. |

Each book is a whole account with its own slots, cash, cooldown and stop ban. Every book is reported in R
as well as in dollars, with the mean dollars at risk per trade beside it. **The two real paper accounts
are compared with V0 only.**

## 6. Testing

The suite is pytest, 225 files under `tests/`, 1,390 tests collected on this revision:

```bash
pip install -r requirements-dev.txt
python3 -m pytest -q                         # everything except the portal
python3 -m pytest -q portal/tests            # the dashboard
python3 -m pytest -q tests/test_monday_*.py  # the live engine
python3 -m pytest -q tests/test_replay_*.py  # the replay harness
python3 -m monday.replay.random_entry --synthetic 22 --runs 3 --out /tmp/re   # §11.10 on a synthetic store
```

The box runs Python 3.10, so a release is also compiled and imported under 3.10
(`python3.10 -m compileall -q monday portal tools universe`). The counts below are this section's
13 December figures; the v11 run's numbers are in the register row v174 and in §1.

Two groups dominate: `test_monday_*` (149 files) covers the live engine — the cycle, the accounts, the
books, the ledger, the shadow book, the watchdog, the report and the units' behaviour as the Python sees
it — and `test_replay_*` (57 files) covers the replay harness, the holdout gate, the tape coverage and
the replay's own books. The remaining 203 tests in 19 files are contract, evidence and deploy tests: the
blind-replay contract, the chain, the universe builder, the checks that statements about the recorded
11 December session are true of its log, and the seven files that exercise the deploy scripts.

**Thirteen of those tests need the recorded 11 December session, and they skip when it is absent.**
`sessions/2026-12-11` was removed from `main` at `ef415cf0` and the record now lives on the
`recorded-session-2026-12-11` branch: six in `test_red_team_claims.py`, two in `test_logcounts_report.py`,
one each in `test_bars_pagination.py` and `test_exits.py`, and three in `test_chain.py`. Each skip names
that branch as the place the record lives, and the skip condition is the missing directory rather than
any exception. They are not broken tests: with the record present they all run and pass, which is what
at the head where the directory was still in the tree, 1,215 tests were collected and none failed.

**What the suite does not cover.** Five of the nine scripts in `monday/deploy/bin/` are now executed by
tests: `pt-engine-run`, started against a stub interpreter, which proves the unit's main process is the
engine rather than a lock wrapper and that a second instance still exits 75; `pt-env-sample`;
`pt-session-run`; `pt-outer-watchdog`, against a stand-in clock, systemd and PATH; and
`pt_pull_history.py`. The other four are still read and never run — `pt-preflight`, `pt-pull`,
`pt-stage-creds` and `pt-status` — so a green suite says nothing about them. Seven files under `tests/`
cover the deploy scripts, 23 tests in all, and `tests/test_deploy_bin_readme_hashes.py` keeps the hash
table beside the scripts matching the files themselves.

Tests that need a store or a tape are slower than the rest and some skip without one; the skip reason
says what is missing. `python3 -m pytest -q --collect-only` gives the count without running anything.

## 7. The rules in force

- **The specification** is the highest-numbered `docs/specs/SPEC-*.md`. `SPEC-v17-2026-12-18.md` is the
  one in force from the evening of 18 December 2026; it supersedes `SPEC-v16-2026-12-18.md` and every version before it,
  and it is complete on its own: no earlier version is needed to read, build or check anything. The earlier
  files are kept as they were approved, as history, and v10 to v16 say at their top that they are superseded.
  **Where this README and the specification disagree, the specification wins.**
- **The rules export in force** is `docs/specs/04-rules-export-v1.20.pdf`. The specification carries its
  sections and says that nothing in an earlier export runs outside it.
- **The register** is `docs/CHANGELOG-DECISIONS.md`: one row per change with its reason, who decided it
  and what it did to a reported number. Every decision in this repository is traceable to a row there.
- **The owner's decisions** that are still open are in `docs/OWNER-DECISIONS.md`.
- Supporting documents: `docs/ARCHITECTURE.md` (the cycle, the state, the log chain, the data flow),
  `docs/TESTING.md` (the test layers, written for the earlier engine and partly out of date),
  `docs/MONDAY-ENGINE.md` (the engine in detail).

## 8. The replay and the seal

The five-year replay is a blind run: at minute *t* of day *D* it may read only bars that closed at or
before *t*, quotes and trades stamped at or before *t*, complete sessions strictly before *D*, the
twenty sessions before *D* for the ranking and the volume baseline, and corporate actions effective on or
before *D*. It reads data through one gate that refuses anything beyond its clock.

Quotes and trades are pulled on demand for the minutes that need them. Where a bar spans both the stop
and the target, the stop is assumed to have come first, and the trade is counted as ambiguous with the
target-first result published beside the official one.

**The holdout** is the last twelve months, 251 sessions from 2025-12-12. It is sealed behind a token that
must equal the sha256 of the frozen rules file, it is opened once, and a failed holdout is published as a
failure. **There is one seal, at the data root** (`<store>/HOLDOUT-SEAL.json`; on the box
`/var/lib/paper-trading/history/HOLDOUT-SEAL.json`): the replay, the fetcher, the random-entry test,
`trades_sample` and `pt-pull` all read it, whatever `--out` a run is given (SPEC v11 §11.5).

**What the seal pins, and what it does not.** It pins the frozen rules document and gives provenance to a
commit: the run's index records the rules hash, the sealed commit and the commits between. It does not
pin the stop widths, the exits or the sizes, which are constants in `monday/replay/books.py`. A reader
who sees "rules frozen" beside a rules hash must not conclude that the code which produced a number is
the code the seal covers; where the code is newer than the sealed document, the record says so in words.

## 9. Known limits

These are the limits as they stand, not a list of bugs. Each is recorded with its evidence in
`docs/CHANGELOG-DECISIONS.md`.

- **Four of the nine deploy scripts are executed by no test.** The five findings in them are fixed at
  this revision — a failed alert command no longer starts the repeat suppression period (A2B-06), an
  absent llama-server no longer takes out the host sample and one malformed field no longer takes out
  the whole sample (A2B-10), the engine sample describes the engine rather than the lock wrapper
  (A2B-11), close and confirm run in the tree rather than the caller's directory (A2B-12), and the
  history pull's completion is what was pulled rather than the date (A2B-45) — and the outer watchdog no
  longer reads a failed read as health (A2B-07). What remains: `pt-preflight`, `pt-pull`,
  `pt-stage-creds` and `pt-status` are still executed by nothing, and **the store the gate is checking
  was built under the old pull rule**, so a date is complete by the new rule's standard only if it was
  pulled at the full width. That is a thing to verify against the tape, not against a test.
- **Two monitors disagree about silence.** The shell watchdog treats 120 seconds without a heartbeat as a
  fault; the Python verdict uses `heartbeat_stale_sec`, which is 180. The numbers are reconciled on the
  box, not in the repository.
- **Counters and records with no reader.** Several fields the 13 December fixes write have no consumer in
  the tree yet; they are listed as an open row in the register. A counter nobody reads is a fix that
  looks like it reports something and does not.
- **Unpriced exits.** In the replay, an exit with no bar and no quote at or before its minute is left
  unpriced and counted rather than given an invented price. The count is printed in the report and
  carried in the index.
- **`realized` means two different numbers** in `state.json` (strategy only) and `equity.jsonl`
  (broker-inclusive). Recorded, not reconciled: the portal reads `equity.jsonl`.
- **One fixture models a day that never traded.** Two replay tests use a Sunday as their day; the gate
  they exercise reads `days.json` directly and never consults a session calendar, so the fixture asserts
  nothing false about a real session, but it is recorded as a fixture to correct.
- **`docs/TESTING.md` is stale.** It describes `engine/harness/` and a `tests/test_day_simulation.py` that is not in this tree, and its layer counts predate the current suite. The testing section above is written from the tree and from a collect-only run; read that, not this file, until it is rewritten.

## 10. Repository layout

```
monday/            the engine, its modules and the replay harness
monday/deploy/     the 21 systemd units, the nine entry-point scripts, the operator README
monday/replay/     the blind replay: engine, books, report, index, holdout, tape fetcher
tests/             the pytest suite, 150 files
portal/            the dashboard and its fixtures
tools/             the pre-open account check, the positional sweep, the session-overrides generator
universe/          the 190-name pool and its builder
docs/              the specification, the register, the audits, the reviews, the architecture notes
docs/specs/        every specification and rules export, and the rules history
legacy/            the earlier engine, kept so the recorded sessions verify; not run
trading_days.py    the exchange calendar the history pull imports
```

The recorded 11 December 2026 paper session — four trades, its hash chain and every file it produced — is
on the branch `recorded-session-2026-12-11`, with a README that says what the run was and how to read each
file. It was moved off `main` so that the code and the record each sit on a branch that describes what it
holds.

## 11. Change log and versioning

- **`docs/CHANGELOG-DECISIONS.md`** is the register: every decision, its date, its reason, who decided it
  and what it moved. It is the record of why the code looks the way it does, and it is where a reader
  should go before changing a rule.
- **The specification is versioned, not edited.** A rule change issues a new `SPEC-vNN-YYYY-MM-DD.md`
  that supersedes the previous one, with its own map of what changed and its own statement of any
  reversal. The previous version stays in the tree.
- **This README is revised with each release**, and the revision line at the top names the commit the
  copy describes.
- **`CHANGELOG.md`** lists the changes made to the code since the package was received; the register is
  the authoritative record of decisions.

## 12. Licence and data

No licence is granted for redistribution. Market data is Alpaca's SIP feed under the owner's own
subscription, and nothing in this repository may be used to redistribute it. The universe is screened
against today's Sharia membership, which is a survivor-bias caveat stated at the top of every historical
report.

---

## License

MIT, see `LICENSE`. Anyone may use, copy and change this work for free; when you reuse it, keep the copyright notice and credit Hany Mohamed.
