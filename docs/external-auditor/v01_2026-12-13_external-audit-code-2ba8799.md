# External audit of the code against SPEC v06

**From: المدقق الخارجي (the External Auditor)**
**Date:** 13 December 2026
**Status of this document:** findings only. Nothing here is an instruction to any builder. Each item states the problem, its cause, its exact place, and a suggested direction for resolving it, as guidance. The owner decides what is done and by whom.

## 1. What was audited, and against what

| Item | Value |
|---|---|
| Specification | `docs/specs/SPEC-v06-2026-12-12.md` on `main` (added in `c1f74a3`). It is the newest specification in the repository and states that it is the only one in force; it supersedes SPEC v02 to v05. No later specification exists. |
| Owner decisions read with it | `docs/OWNER-DECISIONS.md` (entry 4 = R7: last entry 20 minutes before the flatten on every session, derived from that session's close), `docs/RULE-holdout.md`, `docs/BOUNDARY-SENTENCE.md`, and the owner's ten recorded answers. |
| Code audited | branch `code/merged-2026-12-12` at **`2ba8799`** (newest; the last reviewed commit was `baacd1a`). |
| Documents branch | `main` at **`b0e227b`** (newest; the last reviewed commit was `f3b0312`). |
| Scope | Every Python module under `monday/` (live engine), `monday/replay/` (five-year replay), `monday/deploy/` (systemd units, timers, README), `portal/`, `tools/`, `universe/build_universe_v02.py`, `monday/config.json`, `pyproject.toml`. About 20,000 lines of production code were read; `legacy/` was checked only for whether it is shipped or reachable. |
| Method | Line-by-line reading against the specification, with the runtime path traced from each systemd unit to the function it calls before any live-risk claim. Where a claim could be settled by execution, a throwaway script was run outside the repository against the code at `2ba8799`. No file in the repository was changed. |
| Full test suite at `2ba8799` | 964 passed, 34 skipped, 0 failed, exit code 0 (about 3 min 35 s). |
| Identifier scan | Every file on `main`, `code/merged-2026-12-12` and `claude/project-thread-8eo249`, including PDF text, PDF metadata, raw PDF bytes, and xlsx/docx contents, plus every commit's author, committer and message: **zero hits** for the owner's name, email, company domain or assistant name. |

**How to read severity.** *Critical*: stops the experiment from doing what the specification says on the first live day, or can hold a position overnight. *High*: moves the five-year number, the live safety net, or the evidence the reports give, in a way the specification forbids. *Medium*: a real mismatch with a narrower effect. *Low*: a mismatch that is harmless today but is a parity or evidence gap.

**What each finding touches:** **5Y** = the five-year replay number; **LIVE** = the live session's safety or behaviour; **EVID** = the evidence the reports and logs give; **PARITY** = live and replay apply the rule differently.

## 2. The items that need the owner first

These are official errors against the specification. Everything else is in section 4.

1. **EA-1 (critical, LIVE): on Monday 14 December condition 5 cannot pass for any name, so the live engine will take no entries all day.** The volume baseline is fetched over 30 calendar days, which holds only 19 sessions before 14 December; the 20-session rule then returns no baseline for any minute.
2. **EA-2 (critical, LIVE): after the stop and target are moved to the fill's levels, the engine loses track of both broker legs.** The broker gives a replaced order a new id; the code keeps the old one. A leg that fills afterwards is never recorded, and at the flatten the engine refuses to sell because the old leg reads as still live, so the position can be held overnight without a stop.
3. **EA-3 (high, LIVE/EVID): every entry filled through reconciliation records double the quantity and about half the entry price.** Every engine exit (flatten, daily stop, B's runner) then reports a profit or loss that is wrong by a large factor.
4. **EA-4 (high, LIVE): an engine process that starts or restarts at or after the confirmation minute confirms without ever flattening.**
5. **EA-5 (high, 5Y/EVID): the holdout can never be replayed.** The day filter drops every holdout day before the unseal step runs, so the one permitted unseal is spent and no holdout result can exist.
6. **EA-6 (high, EVID): the pre-registered random-entry test of §11.6 is not built at all.**
7. **Replay findings that move the five-year number (EA-20 to EA-28).** The five-year run was cleared on `baacd1a`. These findings are in the replay code at `2ba8799`. Whether the run goes ahead before they are resolved is the owner's decision.


## 3. Findings: the live engine

### EA-1. Critical. LIVE, PARITY. The volume baseline window holds 19 sessions on 14 December, so condition 5 cannot pass
- **Location:** `monday/engine.py:1539-1540` (`_build_vol_baseline`): `days = int(spec.get("days", 30))` and `start = (now - timedelta(days=days))…`. Feeds `monday/signals.py:425-460` (`build_vol_baseline`), which calls `baseline_over_sessions` (`signals.py:402-422`, `if len(days) < sessions: return None`).
- **Spec:** §3 (CL-7) and §4 condition 5: all 20 prior sessions are required. Owner decision: the baseline is the last 20 sessions, a missing minute counted as 0, divided by 20, `None` below 20.
- **Problem:** the history window is 30 **calendar** days. `monday/config.json` has no `vol_baseline` section, so the default of 30 runs. For the pre-open of Monday 14 December the window starts 2026-11-14 and holds 19 sessions: 16–20 Nov, 23–25 and 27 Nov (26 Nov is Thanksgiving), 30 Nov–4 Dec, and 7–11 Dec. Every name therefore gets no baseline for any minute, condition 5 fails for all 190 names, and no account or book enters all day. The only trace is `names_with_full_baseline: 0` in `system.jsonl`. There is no alert and no refusal.
- **Cause:** the window is counted in calendar days, while the rule is counted in sessions. The replay counts sessions, so the two trees disagree.
- **Not limited to Monday:** about 45 sessions between 14 Dec 2026 and the end of 2027 have 18 or 19 sessions in a 30-day window (for example 21 Dec, 28 Dec, 4 Jan, 19 Jan).
- **Caveat:** if the configuration file on the server sets `vol_baseline.days` higher than the repository's, the outcome differs. That file is not in the repository.
- **Suggested approach (guidance):** take the window as the last 20 completed sessions from the exchange calendar, plus a margin, the same way the replay does. Treating "fewer than N names with a full baseline" as an alerted refusal at the pre-open would make this visible before 09:30.

### EA-2. Critical. LIVE, EVID. After a leg replace the engine keeps the replaced order's id
- **Location:** `monday/accounts.py:683-719` (`_replace_leg`; the PATCH at 699 returns `True` on HTTP 200 and the response body is not read). The same pattern is in `move_stop` (`accounts.py:826-835`). Downstream: `_check_exit_legs` (`737-753`), `cancel_exit_legs` (`882-924`), and `NON_TERMINAL` (`accounts.py:92-93`, which lists `"replaced"`), used by the 15:52 check (`engine.py:1488`).
- **Spec:** §6 CL-9 (both legs are replaced with the fill's levels); §5 (cooldown on every recorded exit; the ban when the original stop executes); §7 (the flatten cancels, confirms, then sells; zero positions and zero orders at the confirmation).
- **Problem:** Alpaca's order replace creates a new order with a new id, and the old order moves to status `replaced`. The code keeps the old ids in `stop_leg` and `target_leg`. After any fill that is not at the decision ask (so after almost every entry), and after every move of B's runner stop:
  - a leg that then fills at the broker is never recorded: no closed row, no cooldown, and no stop ban, so the same name can be bought again after a stop;
  - at the flatten and the daily stop, `cancel_exit_legs` reads `replaced`, which is not terminal, so it logs `exit_blocked_by_live_legs` and sends no sell. The new legs are day orders and expire at the close, so the position can be carried overnight with no stop;
  - the 15:52 check counts `replaced` as a live order and raises an alarm on every day with a replace.
- **Cause:** the code assumes the order id survives a replace. The test fake (`tests/monday_fakes.py:271-286`) edits the order in place, which hides the problem. `tools/paper_account_check.py` never exercises a replace against the paper account.
- **How it was checked:** code read. In addition, a fake that behaves like Alpaca on replace (new id; the old order cannot be cancelled) was run: after a fill at 100.02 against an ask of 100.00, `flatten_all()` returned `[None]`, logged `exit_blocked_by_live_legs`, and left the 100 shares held.
- **Suggested approach (guidance):**
  - take the new id from the replace response (or follow `replaced_by`) everywhere a leg id is held: the position, B's halves and the watch list;
  - treat `replaced` as "look at the order that replaced it", neither live nor terminal on its own;
  - confirm the broker's behaviour once on the paper account before a session, and make the fake behave the same way.

### EA-3. High. LIVE, EVID. A fill seen through reconciliation doubles the quantity and halves the entry price
- **Location:** `monday/engine.py:1229` sets `e.update({"qty": qty, …})` at send time. `monday/accounts.py:522-526` (`_record_fill`) then adds the filled quantity to it: `e["qty"] = e["qty"] + int(qty)`. The entry price is then computed as `sum(qty*px)/e["qty"]` over the doubled quantity.
- **Spec:** §1 (every number comes from the log or the account state); §6 (levels and R from the real fill); §9 (the decision rule uses the filled set's mean).
- **Problem:** an entry that fills after the order response, which is the usual case because the response is `accepted`, is stored as twice its quantity at about half its price. Exits the engine makes itself (the flatten, the daily stop, B's runner exits, quote-defect exits) then record P&L against the halved price. A 100-share fill at 100.02 was stored as qty 200 at 50.01, and the flatten at 100.50 recorded +5,049.00 instead of about +48. Exits through a broker leg are not affected, because they use the leg's own price.
- **Cause:** the planned quantity and the filled quantity are kept in one field.
- **Touches:** the A and B realised figures, win rates, mean win and loss, `pct_after_costs` (the §9 filled-set mean), `_account_costs`, and the paired ledger's fill fields.
- **Suggested approach (guidance):** keep the planned and the filled quantity apart, and compute the entry only from actual fills. A test that runs send, then a fill on reconcile, then an engine exit would show the defect on the current commit.

### EA-4. High. LIVE. A process that reaches the confirmation minute first confirms without flattening
- **Location:** `monday/engine.py:1779-1803` (`run_session`): `if hhmm >= confirm_by and not confirmed:` is tested before `if hhmm >= flat_by and not closed:` and ends with `break`. `closed` is a local variable and is not persisted. `engine.close(now)` (`:1801`) is outside any `try`.
- **Spec:** §7 Flatten: at the bar closing at the flatten time, every position is closed; the flatten never waits, and nothing is held overnight.
- **Problem:** if the engine starts or restarts with its first minute at or after `confirm_by` (with `Restart=on-failure` and `RestartSec=5`, a crash in the confirmation minute or later is enough), it confirms, records the failure, writes `session_end` and exits 0 without ever calling `close()`. An exception inside `close()` crashes the process into the same path.
- **How it was checked:** code read; a fake-clock run starting at 15:51:40 produced only `confirm` and `closed: False`.
- **Note:** the out-of-process close timer and the backstop exist as nets. The close timer calls `/usr/local/bin/pt-session-run`, which is not in the repository (EA-7, EA-64).
- **Suggested approach (guidance):** make the close a precondition of the confirmation (past the flatten time and not yet closed means flatten first, at any time), and keep the close status in saved state so a restart knows it.

### EA-7. High. LIVE. The standalone `close` and `confirm` commands run on an empty state
- **Location:** `monday/engine.py:1895-1909` (`main`: `eng = MondayEngine(home)`, then `eng.close()` or `eng.confirm()` with no `load_state`). `load_state` is called only from `preopen` (`engine.py:356`). `monday/deadline.py:57` spawns `python -m monday.engine close`.
- **Spec:** §7 engine exits (cancel the brackets, confirm the cancel, then sell); §5 (every engine exit cancels working orders first).
- **Problem:** the accounts' `pending` and `exit_legs` are empty in a fresh engine, so nothing is cancelled before the sell. A market sell for shares held by live broker legs is the case GR-6 fixed for the in-process path. `close()` then calls `_mark_and_publish` and `save_state`, which overwrites the day's state with an empty one. After that, `backstop.session_had()` answers that no pre-open happened and nothing was owed, so the backstop goes quiet on the day it exists for.
- **How it was checked:** code read; a fake-broker run showed `session_had` changing from `(True, …)` to `(False, 'no pre-open … nothing was owed')`.
- **Suggested approach (guidance):** have the standalone commands load the day's state or refuse to run without it. Have the flatten net cancel every open order the broker reports for the account, not only the ones the engine remembers. A net should not overwrite state it did not load.

### EA-8. High. LIVE. B's 422 rule sends a sell with no symbol, and does not cancel the old leg
- **Location:** `monday/accounts.py:826-835` (`move_stop`, line 834 `self._unprotected(half.get("symbol"), …)`); the halves are built at `accounts.py:533-537` without a `symbol` key; `_unprotected` at `837-860`.
- **Spec:** §7 B mechanics: a stop rejected with HTTP 422 triggers an immediate engine sell, logged with the stop, bid, ask and last trade.
- **Problem:**
  - the "immediate sell" is posted as `{"symbol": None, …}`;
  - even with the right symbol, the old −0.65% leg still holds the shares, and it is not cancelled first, so the broker would refuse the sell;
  - `move_stop` writes `half["stop"] = new_stop` before the request, so the engine believes the stop is at the entry while the broker still has −0.65%;
  - if the old leg then fills, `_leg_filled` classes it as `breakeven` because the target was reached, so a −0.65% loss is recorded as breakeven and writes no ban.
- **Cause:** the half record does not carry its symbol, and the 422 path does not cancel and confirm before selling. The existing test builds a half that does have a symbol, so it passes.
- **Suggested approach (guidance):** carry the symbol on each half; cancel and confirm the old leg before the sell; change the recorded stop only after the broker accepts the move; classify a leg fill by the level it actually filled at.

### EA-9. Medium. LIVE. A 422 on B's second-half *buy* triggers a market sell
- **Location:** `monday/accounts.py:331-332` (`enter`, B branch): `if code2 == 422: self._unprotected(sym, second, stop, "second_half_stop_422")`.
- **Spec:** §7 (the 422 rule is for a stop on a position that exists); §1 (paper only, no added risk).
- **Problem:** a rejected second-half entry means those shares were never bought, yet `second` shares are sold at market. With no position this can open a short on a margin paper account; with the first half filled, its legs hold the shares and the sell is refused.
- **Suggested approach (guidance):** treat a rejected second-half entry as an entry that did not happen, log it, and let the first half with its own bracket be the whole B position.

### EA-10. High. LIVE. A failed account read at the pre-open fixes the daily stop at 98,000
- **Location:** `monday/engine.py:469-471` (`preopen`: `acc.refresh(); acc.set_opening_equity(acc.equity)`); `monday/accounts.py:226-230` (`refresh` keeps the previous equity when the read fails, initially the config's `start_capital`).
- **Spec:** §7 daily stop: 2% below **that account's** equity at the session's open.
- **Problem:** if the account read fails at the pre-open, the opening equity is recorded as 100,000 and the floor as 98,000 for the whole day (it is persisted and never re-derived). On an account at 96,500 the account halts at the first cycle; on one at 103,000 the effective stop is about 4.9%. The pre-open also runs at 07:00, not at the open.
- **Suggested approach (guidance):** set the floor only from a confirmed broker read, taken at or just before the open, and alert and refuse to trade the account when that read fails.

### EA-11. High. LIVE. A name that leaves the quote set can never be quoted again that day
- **Location:** `monday/marketdata.py:339-354` (`want_quotes`) with `monday/engine.py:593` (`_ensure_quotes`: `if sig.get("ready") or (fails and fails <= {"c7", "no_quote"}):`).
- **Spec:** §2 quotes on demand: a name is quoted when conditions 1–6 hold.
- **Problem:** when a name is unsubscribed, its last quote stays cached. On later cycles `compute_signal` fails it with `quote_stale`, which is not in the interest test, so the name is never subscribed again and cannot trade for the rest of the day once its first quote spell ends.
- **How it was checked:** a script ran subscribe, drop, then a re-qualifying setup: the signal failed with `{'quote_stale'}` and the interest test returned False.
- **Suggested approach (guidance):** clear or mark the cached quote when the subscription is dropped, or treat `quote_stale` like `no_quote` in the interest test.

### EA-12. High. LIVE, PARITY, 5Y. The 40% deployment cap shrinks the order live and refuses it in the replay
- **Location:** live `monday/engine.py:1209-1212` → `monday/accounts.py:258-264` (`size_for`: `min(equity*20%, equity*40% − deployed, cash*98%)`), and the same in `monday/books.py:81-86`; replay `monday/replay/books.py:439-441` (`projected > 40%` → refused, reason `deployment`).
- **Spec:** §5 Deployment cap: it **refuses** an order that would take total deployment above 40% of equity.
- **Problem:** when the first position is in profit, the replay refuses the second entry while live buys a slightly smaller one. Example: first position marked at 20,300 on 100,300 equity; live `size_for` gave 198 shares for 19,820; replay `can_enter` gave `(False, 'deployment')`.
- **Suggested approach (guidance):** use the spec's reading ("refuses") and one implementation in accounts, live books and the replay.

### EA-13. High. EVID, PARITY. The R7 entry window is applied only to the real accounts
- **Location:** the window `entry_end_hhmm(flat_by)` is checked only in `monday/engine.py` `_entries` (`:1139-1141`). The virtual books receive every ready signal at `engine.py:852-854` (`books.on_minute(now, candidates, …)`), and the shadow book at `engine.py:850`. Neither `VirtualBook.on_minute` (`monday/books.py:97-253`) nor `shadow.cycle` (`monday/shadow.py:154-259`) checks the time.
- **Spec:** §4 entry window 09:39 to 15:30 inclusive; owner decision 4 (R7: 20 minutes before the flatten on every session); §8 (the real accounts are compared with V0); §3 (the shadow book uses the §4 rules).
- **Problem:** live V0–V6b and the shadow book can enter at 09:36–09:38 and at 15:31–15:49 (12:31–12:49 on a 13:00 day). Calling the live V0 book directly with a ready candidate took entries at 09:36 and at 15:45. The replay applies the window to every book, so live books and the replay differ.
- **Suggested approach (guidance):** filter the candidate list once, with the calendar-derived window, before it reaches the accounts, the books, the shadow book and the missed book.

### EA-14. Medium. LIVE. An exit sells even when a working buy's cancel was not confirmed
- **Location:** `monday/accounts.py:1034-1045` (`exit_position`).
- **Spec:** §5: every engine exit and the daily stop cancel working orders and confirm the cancel first.
- **Problem:** when `cancel()` returns None, the order is read once and then removed from `pending` whatever the read said, and the sell proceeds. Bracket legs cancelled here with `self.cancel(leg)` are not checked. A buy whose cancel was never confirmed can still fill after the flatten or the daily stop.
- **Suggested approach (guidance):** apply the rule `cancel_exit_legs` already uses: an order whose cancel is unconfirmed stays pending and blocks the sell until the broker reports it terminal.

### EA-15. Medium. LIVE. A mid-session restart has no backfill of today's bars
- **Location:** `monday/engine.py:1737-1753` (`run_session`), `:368-369` (`preopen` returns early once done), `:467` (the shadow book is created only in a full pre-open).
- **Spec:** §2 (VWAP cumulative from 09:30); §4 (opening range); §7 (B's candle exits).
- **Problem:** after a restart the live market holds only the bars since the restart. VWAP is computed from those bars alone, EMA9 is missing until 9 bars exist, every name reports `no_opening_range` (so no entries), the in-play set never forms, and `self.shadow` stays None, so open shadow trades are never marked or closed. B's runner exits are judged on the wrong VWAP and EMA.
- **Suggested approach (guidance):** on a restart, rebuild today's 1-minute bars from 09:30 by REST, or block candle exits and log a `data_gap` until the series is complete; recreate the shadow book when state is loaded.

### EA-16. Medium. LIVE, EVID. The daily readiness check trades a tradable name in account A only
- **Location:** `monday/deploy/paper-trading-check.service:16` (`paper_account_check.py entry-flatten --symbol AAPL --qty 1 --wait 90 --creds …/creds_a.json`), timer at 09:30:30 ET; `tools/paper_account_check.py:214-223` (always account "A"), `:166-182` (one marker per day, not per account); read at `monday/engine.py:1147-1171`.
- **Spec:** §7 (A and B differ only in the exit); §1 (numbers come from the log).
- **Problem:** every session account A buys and sells one AAPL share while the engine runs. AAPL is in the pool and ranked 4, so it is tradable. A's equity, costs and daily-stop base include a trade the strategy did not make, and B gets none. If the check's own flatten fails, A holds AAPL in a slot. Account B and B's split order path are never checked.
- **Suggested approach (guidance):** use a symbol outside the pool, or run it before the opening equity is read and record its effect as its own line; check both accounts symmetrically.

### EA-17. Medium. LIVE. The engine unit in the tree still starts at boot
- **Location:** `monday/deploy/paper-trading-engine.service:51-52` (`WantedBy=multi-user.target`); `monday/deploy/README.md:51` says the unit is "enabled", and `:97` says its install section is disabled on the server.
- **Problem:** the unit in the tree starts the engine at boot. A reboot at 10:00 would run a pre-open then, with a late baseline and a late opening equity; a reboot on a weekend or holiday starts a session that fails and restarts (EA-64, L21). The README contradicts itself, and the timer's intent (`Persistent=false`: a late start must not trade a session it never saw open) is undone.
- **Suggested approach (guidance):** make the tree match the server, keep only the timer path, or have the session refuse to start after a set time unless today's state already exists.

### EA-18. Medium. LIVE, EVID. The entry watcher crashes when a cancel is not confirmed
- **Location:** `monday/entrywatch.py:95-96` and `110-112` (`returned_at = round(s["t"] - cancel_t, 2)` with `cancel_t` None); `monday/engine.py:1242-1243` (`minute` written onto `records[-1]`, a previous order's record).
- **Spec:** §6 (record whether and when the ask returned to the limit within 60 s); §9 (returned group against ran group).
- **Problem:** when the cancel is refused (Alpaca 422 because the order just filled, or a network error) and a later ask is at or below the limit, the watcher raises `TypeError`. No `entry_window` record is written, and the quote subscription is never released. This is the fill-at-the-deadline race, so it removes exactly the cases §9 depends on. Separately, the minute is attached to the wrong record.
- **Suggested approach (guidance):** measure "returned" from `cancel_t or cancel_req`, and attach the minute when the watch starts.

### EA-19. Medium. LIVE. The 5-second quote age is measured from the cycle start, not from the send
- **Location:** `monday/engine.py:654-682` (`_decision_quote`: `age = now - ts`), called at `:1204`; `monday/accounts.py` `enter` (`266-357`) does not check the age again.
- **Spec:** §5 Stale quote: the age is measured from the exchange timestamp **to the moment the order is sent**.
- **Problem:** `now` is taken at the start of the cycle. Before the sends, the cycle refreshes and reconciles both accounts, checks assets, computes 190 signals, takes REST snapshots and runs B's runner exits (each waiting up to 3 s), then posts A's orders before B's. A quote 4 s old at `now` can be well past 5 s when B's order leaves, and still pass.
- **Suggested approach (guidance):** re-check the age against the wall clock just before each order is sent, and record that age as the one used.


## 4. Findings: the five-year replay

### EA-5. High. 5Y, EVID. The holdout can never be replayed, and opening it does not re-check the rules
- **Location:** `monday/replay/cli.py:918-920` (`if a.holdout_start: blocked = …; days = [d for d in days if d < a.holdout_start]`) runs before `holdout.unseal(...)` at `cli.py:937-938`. On the tape side `monday/replay/tape_coverage.py:441` (`require_boundary`) raises `HoldoutNotCovered` for any holdout day whatever the seal says. `monday/replay/holdout.py:136-150` (`unseal`) compares the token with the seal's stored hash only.
- **Spec:** §11.4: the gate refuses holdout days **unless** an unseal token equals the sha256 of the frozen rules file; the holdout is opened once; §11.5: development and holdout are reported separately.
- **Problem:** with a valid token, every holdout day is still dropped before the unseal step, so no holdout day is ever replayed, while the single permitted unseal is spent. A synthetic run with `--unseal` followed by the runbook's command printed "holding back 2 session(s)", with the seal showing `unsealed: true`. Separately, `unseal` does not hash the rules file at the time of opening, so a changed rules file is not caught at that moment (`rules_final` is a report flag and blocks nothing).
- **Cause:** the boundary filter never consults the seal's unsealed state; the token check trusts the stored hash.
- **Suggested approach (guidance):** check the token and re-hash the rules file before any day filtering; when the seal is open and the hashes match, run the holdout as its own invocation with its own report and index, never pooled with development; apply the same rule in the coverage gate; then bring `REPLAY-RUNBOOK.md` §5 into line.

### EA-6. High. EVID. The pre-registered random-entry test (§11.6) is not built
- **Location:** the whole tree. A search outside `legacy/` for R-time, R-name, PCG64, `default_rng` or any random-entry runner finds nothing; `monday/replay/acceptance_items.py` and `acceptance_run.py` have no §13.6 item.
- **Spec:** §11.6 (R-time and R-name, 200 seeds each, PCG64, seeds 1–200, development window only, refused by the holdout gate, skipped trades counted, the 95th-percentile decision table); §13.6 acceptance.
- **Problem:** no runner, no seed handling, no percentile table, and no holdout refusal for it. The specification fixed this test before the first five-year run so that the run's result cannot shape it.
- **Suggested approach (guidance):** a separate replay mode that reuses the day simulation with a randomised minute (R-time) or name and minute (R-name), refused when any day is on or after the boundary, recording skipped trades and seeds, writing the percentile table to the report, with acceptance items for each §13.6 check.

### EA-20. High. 5Y. A marketable limit order ignores the quote standing at the moment it is sent
- **Location:** `monday/replay/books.py:105-107` (`rest_against_path`: `window = [e for e in path.events if start_s + 1e-9 < e[0] <= end_s …]`), called from `monday/replay/engine.py:333-334`.
- **Spec:** §8 entry model: the limit rule against the recorded ask path; "the modelled fill is the ask at the moment it is at or below the limit"; §6 lifetime from acceptance.
- **Problem:** only quote events strictly after the send are considered. The quote in force at the send, which is the decision quote and whose ask is below the limit by construction, is ignored. A marketable limit fills only if a later update inside the 10 s has ask ≤ limit; otherwise it is recorded as unfilled and goes to the missed book. Scratch case: decision ask 100.00, limit 100.02, next update at +18 s with ask 100.08 → `filled: False`, `ask_at_send: None`, missed entry at 100.08.
- **Cause:** a modelling choice ("the order reaches the book at the first recorded quote after the decision", per the docstring at `books.py:91-95`) that the specification does not contain.
- **Touches:** the fill rate of every book and the missed book, hence the five-year number and the §9 evidence.
- **Suggested approach (guidance):** treat the quote in force at acceptance as the first event of the window, record it as `ask_at_send` and in the high/low ask, and then re-check the coverage gate's assumptions.

### EA-21. High. EVID. The §9 missed-book decision pools every book's copy of the same signal
- **Location:** `monday/replay/engine.py:336-345` (one entry record per book for every candidate); `monday/replay/missed.py:180-200` (`build`), `214-288` (`decide`), `315-329` (`aggregate`); `cli.py:564-565`, `772-774`.
- **Spec:** §9: each group judged on its own, at least 20 trades, against the filled set's mean by more than 1 SE.
- **Problem:** one cancelled signal produces an identical missed row for V0, V2, V3, V5, V6a, V6b and B (plus V1 and V4 when in play), and `decide` pools them with no book filter. The filled set mixes V3, the V6 trails, V2's ATR stops and B's halves. n is inflated about 7×, the SE shrinks by about √7, and the 20-trade gate is met on about three real signals. A synthetic day gave 10,003 missed rows from 1,429 distinct signals.
- **Suggested approach (guidance):** decide §9 on one book's own entries against that same book's filled trades (V0 for A's rule; B separately).

### EA-22. Medium. 5Y. A bar that opens above the target is booked as a stop and counted ambiguous
- **Location:** `monday/replay/books.py:165-168`, `182-194` (`exit_for_bar`); `265-270` (`b_exits_for_bar`).
- **Spec:** §11.3: stop first only "if it cannot be told" which came first; §7 triggers.
- **Problem:** `ambiguous = bool(stop_hit and target_hit)` never looks at the open. With entry 100, stop 99.35, target 101.30 and a bar o 101.60 / l 99.20, the result is a stop at 99.35, ambiguous, for A and for B. A bar that opens at or above target + 1¢ traded the target first.
- **Suggested approach (guidance):** resolve by the open first (open ≥ target + 1¢ → target; open ≤ stop → stop), and apply stop-first only when the open lies between the levels.

### EA-23. Medium. 5Y, PARITY. A target on a gap fills at the open, not at the target
- **Location:** `monday/replay/books.py:228-234` (`_fill_at_target`: `return bar["o"] if bar["o"] >= level + TICK … else level`).
- **Spec:** §7 "Target: a resting limit sell, so it fills **at the target price**"; §8 "fills at the target".
- **Problem:** the case above books 101.60 instead of 101.30. The live engine books the target. This overstates the replay's winners against the specification and against live.
- **Suggested approach (guidance):** fill at the target price in every case; a gap rule for targets would need to be written into the specification by the owner first.

### EA-24. Medium. 5Y. B's candle exits and the stop fills use the bid from the start of the minute
- **Location:** `monday/replay/engine.py:399` and `:505` (bid read at `i*60 + 0.5` s); `monday/replay/books.py:214-225` (`_fill_at_stop`: `min(bid, level)`), `:334`.
- **Spec:** §7: candle exits are judged on the completed candle and the engine then sells at the valid quote; a stop "fills at the bid at that moment, which is at the level or worse".
- **Problem:** B's EMA9/VWAP runner exits are sold at a bid from about 60 s before the decision existed (favourable on a falling candle), and the defect test for the 3-candle wait is made on that early quote. For stops, a start-of-minute bid on a falling minute is almost always above the level, so `min(bid, level)` collapses to the level, the optimistic end of the rule.
- **Suggested approach (guidance):** read the bid, and judge the quote's validity, at candle close plus the declared latency for candle exits; for stops, use the bid at the first trade through the level where trades exist, and state and count a conservative fallback where they do not.

### EA-25. Medium. 5Y, PARITY. The replay takes entries before it processes the minute's exits and the daily stop
- **Location:** `monday/replay/engine.py:276-371` (entries) run before `372-447` (exits of bar i) and `448-464` (daily stop). Live `on_minute` (`monday/engine.py:829-851`) runs reconcile and the daily stop first, then B's exits, then entries.
- **Spec:** §5 slots; §7 (after the daily stop, no new entries for the rest of the session).
- **Problem:** a slot freed by an exit inside bar i cannot be used at bar i's close, and an account already below its daily stop at bar i's close can still enter at that close; the daily stop then liquidates that new position at the next minute's bid, before its own fill.
- **Suggested approach (guidance):** process each minute in the live order: exits of bar i, then the daily-stop check, then entries at bar i's close.

### EA-26. Medium. 5Y, information rule. The flatten and entry deadline are taken from the last bar anywhere in the day
- **Location:** `monday/replay/engine.py:204-214` (`last_bar = max(b["i"] … day_bars …)`, then `close_i`, `flat_i`, `entry_last`).
- **Spec:** §11.1 (never read any bar after t); owner decision 4 (the close is the calendar's).
- **Problem:** before minute 0, the day's flatten and deadline depend on the last bar present in the full day. When a day's bars stop early, decisions before that point change. A synthetic day cut after bar 300 gave `flat_i` 290 instead of 379, with a flatten row at about 14:30. The contract tests (14 passed) perturb bars but never remove them, so they do not catch it.
- **Suggested approach (guidance):** take the close from the calendar only, and treat bars that stop early as a `data_gap` for the names and minutes involved.

### EA-27. Medium. 5Y. The replay crashes when a held name has no bar and no quote at the flatten or daily stop
- **Location:** `monday/replay/engine.py:453` and `:469` call `_exit_price_q(…, mk.get(sym), …)`, which returns `close=None` at `:545`; that reaches `acct.close` and `slip_cost(float(None))`.
- **Spec:** §7: engine exits with a defective quote are marked against the last trade.
- **Problem:** a V3 position with bars 378–380 removed raised `TypeError`, stopping the day and the run.
- **Suggested approach (guidance):** mark against the last traded close at or before that minute (as `missed.last_traded` does) and count these cases.

### EA-28. Medium. EVID. The target-first bound books B's ambiguous trades as stops anyway
- **Location:** `monday/replay/books.py:265-270` (B's first-half branch ignores `ctx["policy"]`); `monday/replay/engine.py:397-398` (target set to None on the fill bar under either policy).
- **Spec:** §11.3: beside the official result, the result if the ambiguous trades had hit the target first.
- **Problem:** the target-first run treats B's ambiguous bars and every fill-minute ambiguous trade exactly as the official run does, so the published gap understates the bias toward loss.
- **Suggested approach (guidance):** honour the policy in B's branch, and on the fill bar when its high reaches target + 1¢.

### EA-29. Medium. 5Y, PARITY. V2/V4: silent fallbacks and two different ATR definitions
- **Location:** `monday/replay/books.py:539-543` (`stop_for`: `if spec.stop_mode == "atr" and atr and k: … return 0.65% stop`); `monday/books.py:255-261` (same fallback live); `monday/signals.py:640-685` (`calibrate_atr`, line 660 `atr(fives, atr_bars) if len(fives) >= 3 else None`), `monday/replay/cli.py:243` (`>= 3`); `monday/signals.py:267` (live `atr14` from `atr_5min`, today's buckets only); `monday/history.py:409` (calibration over the whole pool); `monday/config.json:123` (V4 `"atr_mult": 1.0`, V2 `null`); the calibrated k is held only in memory and is not restored by `load_state`.
- **Spec:** §8 V2: stop = k × ATR(14) on the 14 most recent completed 5-minute bars, spanning the previous session, split-adjusted; k calibrated daily on the 100 tradable names; owner decision: rolling ATR.
- **Problem:**
  - with no ATR or no k, V2/V4 silently trade V0's 0.65% stop, in both trees, with nothing in the log;
  - the calibration accepts a name with only 3 five-minute bars;
  - k is fitted on an ATR of 13 true ranges (`fives[-14:]`), while the replay's stop uses 14 (`atr_at_decision`, `buckets[-15:]`);
  - the live signal's `atr14` uses today's buckets only (at 09:45, 2 true ranges), not the rolling ATR spanning the previous session;
  - if calibration fails, or after a restart, V2 takes no entries while V4 trades with an undeclared k = 1.0.
- **Suggested approach (guidance):** one ATR function (the replay's rolling one) for live, replay and calibration; require the full 15 bars; when ATR or k is missing, take no V2/V4 entry and write a `data_gap` row; keep V4's k null like V2's; persist the day's k in saved state.

### EA-30. Medium. 5Y, information rule. Post-close prints on half days enter the next sessions' look-backs
- **Location:** `monday/replay/cli.py:184-191` (`per_day_inputs`) and `237-244` (`atr_inputs`) do not cut prior sessions at the calendar close; the same-day cut exists only at `monday/replay/engine.py:114-120`.
- **Spec:** §11.1 "complete sessions strictly before D"; the code's own comment at `engine.py:115-117` says a post-close print is not a session minute.
- **Problem:** on half days the store holds prints after 13:00. They feed the next session's rolling ATR, that day's k calibration, the condition-5 baseline and the traded-value ranking.
- **Suggested approach (guidance):** apply the calendar's session end to every prior session used for a look-back.

### EA-31. High. 5Y. For account B, the quote pull list stops at the first exit
- **Location:** `monday/replay/tape_coverage.py:234-251` (`exit_reads`): `if outs: return {j: exit_role(spec.name), j + 1: close_role(spec.name)}`.
- **Spec:** §11.3 quotes on demand "for open positions"; §7 B runner exits.
- **Problem:** B's first exit is normally the first half's target, so the runner's later minutes (EMA9/VWAP exit, runner stop, daily stop, flatten) are never required in the pull list, and the coverage gate can pass without them. In the replay, a missing quote on a runner candle exit leads to a 3-candle wait and a `quote-defect` exit at the bar's close, so B's runner results become modelled defects caused by missing data, not real quotes. A scratch call returned only `{12: 'exit.B', 13: 'close.B'}`.
- **Suggested approach (guidance):** keep walking B's position after a partial exit until no shares remain, require each exit minute and its next minute, and add a test comparing the pull list with the minutes the day simulation actually reads.

### EA-32. Medium. 5Y. A second fetch pass overwrites the day's tape file instead of merging
- **Location:** `monday/replay/tape_fetcher.py:476-477` and `595-596` (`tape = {}` then `_write_json_atomic(…/tape/<day>.json, tape)`).
- **Spec:** §11.3 quotes on demand; the coverage gate.
- **Problem:** a second pass (the runbook's resume advice) replaces the file with only that pass's quotes, deleting the first pass's. Two passes with different pull lists left only the second list's symbol. The gate then shows gaps, so the failure is visible but never converges.
- **Suggested approach (guidance):** load the existing day file and merge per symbol and minute before the atomic write; never drop a minute that a later pass failed to fetch.

### EA-33. Medium. 5Y. Trades are never fetched, so no ambiguous minute is ever resolved
- **Location:** `monday/replay/tape_fetcher.py:308` (each row is `[round(seconds, 3), bp, ap, None]`); no trades endpoint is called anywhere.
- **Spec:** §11.3 "Trades: fetched on demand for the fill minute and for any minute in which a level may have been crossed, so the order inside the minute is known where it can be"; §7 CL-11 ("with trade prints for that minute, the sequence is exact").
- **Problem:** every ambiguous minute is settled stop-first, including those trades could settle. The owner has accepted a quotes-only tape for the run (recorded in the reviewer's notes); the specification's text has not been changed to say so.
- **Suggested approach (guidance):** either fetch trades for fill minutes and level-crossing minutes and report how many were resolved, or have the owner record the quotes-only decision as an amendment to §11.3 so the report and the specification agree.

### EA-34. Medium. EVID. "Two retries" is implemented as two attempts, and the owner's ceiling is missing
- **Location:** `monday/replay/tape_coverage.py:73` (`RETRY_AFTER = 2`), `:319` (`("blank", reason) if attempts >= RETRY_AFTER else ("gap", reason)`), `:537-539` (verdict pass when gaps and pending are zero; blank minutes uncapped).
- **Spec / owner decision:** "empty after 2 retries" is recorded; a minute that cannot be obtained closes on 4 conditions with a 1% / 0.1% ceiling.
- **Problem:** a minute is classed blank after one retry, and no ceiling on blank minutes exists anywhere, so the gate passes whatever the blank share.
- **Suggested approach (guidance):** require the first attempt plus two retries, fail the gate above the owner's ceilings, and print the blank share in the report.

### EA-35. Medium. 5Y. A partly failed splits fetch is accepted as complete
- **Location:** `monday/replay/fetch_splits.py:83-90` (a failed chunk is printed and skipped, and `splits.json` is still written); `monday/replay/corporate.py:343-349` (one request, no `next_page_token` handling), `:61-62` (`require` accepts the file if it exists).
- **Spec:** §2 split adjustment, each split logged.
- **Problem:** missing splits leave condition 5's baseline and V2's ATR unadjusted after a split, with nothing to show the file is incomplete. Whether the API pages for this window was not tested against the live service.
- **Suggested approach (guidance):** record completeness in the file, follow pagination, refuse an incomplete file in `require`, and exit non-zero when any chunk fails.

### EA-36. Medium. EVID. The missed book prices its positions differently from the books
- **Location:** `monday/replay/missed.py:51-74` (`track_a`), `77-136` (`track_b`).
- **Spec:** §6 costs "in every book and in the replay"; §7 stop at the open on a gap; half-up levels; CL-11.
- **Problem:** missed returns carry no commission or slippage but are compared with filled returns that are net of costs, which favours "move the lever"; `track_a` fills stops at the level even on a gap and does not round its levels; tracking starts at the beginning of the next minute, before the missed entry; `track_b`'s time exit can use a close from before the entry.
- **Suggested approach (guidance):** price missed positions with the same exit, rounding and cost functions as the books.


## 5. Findings: reports, evidence and the live ledger

### EA-42. Medium. EVID. The QQQ "buy-and-hold" figure leaves out every overnight move
- **Location:** `monday/replay/cli.py:484-487` (each day stores `last close / first open - 1`); `monday/replay/report.py:393-407` (`qqq_block` compounds those daily figures and its docstring calls the result "buy-and-hold from the first session's open to the last session's close").
- **Spec:** §11.5: QQQ over the same days, full return and return on the actual deployment.
- **Problem:** compounding open-to-close returns gives QQQ's intraday-only return, not a buy-and-hold return. Over five years the two can differ a great deal, so the benchmark the owner reads beside the result is mislabelled.
- **Suggested approach (guidance):** either compute buy-and-hold from the first open to the last close directly and keep the intraday series as a second, labelled line, or rename the figure to "QQQ held during market hours only".

### EA-44. High. LIVE, EVID. The live decision latency is never measured, so §10's replacement can never happen
- **Location:** `monday/accounts.py:42-43` (`stamp()` writes `"%Y-%m-%d %H:%M:%S ET"`) and `:276-279` (`signal_close_ts` = the signal's `bar_ts`; `sent_ts` = `stamp(...)`); `monday/engine.py:684-714` (`_measure_decision_latency` parses both with `marketdata.parse_iso`, inside `try/except: continue`); `monday/engine.py:223-228` (`load_state` discards the whole state when `session_date` is not today).
- **Spec:** §4 and §10: 2 s is declared until a full session is measured; then the measured median replaces it, measured from the candle's **close** to the order being sent; a latency above 60 s is refused.
- **Problem:** checked by execution: `parse_iso("2026-12-14 09:46:02 ET")` raises `ValueError`, so every `entry_sent` row is skipped and the median is always `None`. Three further gaps sit behind this one:
  - `signal_close_ts` is the candle's open, so even a parsed figure would be about 60 s too long;
  - the median is held in `state.json`, which the next session's `load_state` throws away, so it never reaches the next session as §10 intends;
  - no check refuses a latency above 60 s.
- **Suggested approach (guidance):** write machine-readable timestamps (ISO with offset) for the stage times; use candle open + 60 s as the close; keep the measured median in a file that outlives the session; add the 60 s refusal; add a test that runs one scripted session and then reads a measured median the next day.

### EA-46. High. EVID. The paired ledger prices account A's time exit at the stop level
- **Location:** `monday/ledger.py:79-82` (`rule = "time"` then `self._fill(rule, rec, bid, bar_open, None)`); `:112-122` (`_fill`: anything that is not `"target"` is priced as a stop, `min(bid, stop_level)`).
- **Spec:** §7: the flatten sells at the bid; the ledger is the A-versus-B evidence.
- **Problem:** at the flatten, A's still-open position is recorded at `min(bid, stop)`, which is the stop level whenever the price is above the stop. A position up 1% at 15:50 is booked as a 0.65% loss. B's time exit (`:93-94`) uses the bid, so every A-versus-B comparison that includes a time exit is biased against A.
- **Suggested approach (guidance):** give `"time"` its own branch at the bid (the last trade if there is no valid quote), the same as B's; add a test with a position above its entry at the flatten.

### EA-47. Medium. EVID. The ledger triggers A's target on the bar high and B's target on the last price
- **Location:** `monday/ledger.py:75-76` (A: `hi >= target + 0.01`) against `:87` (B: `last >= target + 0.01`).
- **Spec:** §7: the target triggers on a trade at least 1¢ through it, the same for both accounts (A and B differ only in the exit after the target).
- **Problem:** the same minute can close A at the target and leave B's first half open, which the paired ledger then reports as an A-versus-B difference that comes from the ledger itself. Other ledger points reported by the line reading: positions are registered at the send rather than at the fill, and a 1-share B entry cannot be split into halves.
- **Suggested approach (guidance):** one trigger function for both accounts (the bar high, as the books use); register on the fill; state how a 1-share B entry is handled.

### EA-50. Low. LIVE, PARITY. The 30-minute cooldown is measured from minute stamps on the engine clock
- **Location:** `monday/accounts.py:512`, `:804`, `:1111` (`self.blocked[sym] = clock().strftime("%H:%M")`); `monday/engine.py:1195` and `:1286-1291` (`_mins_since` subtracts whole minutes).
- **Spec:** §5: 30 minutes from the exit.
- **Problem:** an exit at 10:00:59 and a signal at 10:30:00 count as 30 minutes, so the cooldown can end up to 59 s early; the exit time used is the engine's clock when it noticed the exit, not the broker's fill time.
- **Suggested approach (guidance):** store the fill timestamp in seconds from the broker and compare in seconds, as the replay does.

### EA-64. Further items found by line reading
These are lower severity. Each names the file and the function so it can be checked. They are guidance, not tasks. The numbers between EA-37 and EA-63 that have no heading of their own are folded into this table.

| # | Area | File, function | Problem | Suggested direction |
|---|---|---|---|---|
| 1 | Replay index | `monday/replay/index.py` (`meta.get("seal")`), `portal/serve.py` | The index reads the seal from `meta.seal`, while the holdout fields are written at the top level of meta (`report.py:445-450`); the two shapes do not match, which the line reading found can stop the portal from showing the holdout state. | One schema for the seal and the holdout block, read the same way by index, report and portal. |
| 2 | Report | `monday/replay/report.py:512-514`, `:1050` | Halts are counted, but a halted minute has no result line; averages per class include quote-defect exits in the line reading. | Show halts and quote-defect exits as their own classes, outside the means they would distort. |
| 3 | Report | `monday/replay/report.py:567-590` (`_trees_and_seal`) | The header names the replay tree and the live tree, but not the sealed commit and every commit between it and the run, as the seal settlement requires. | Print the sealed commit, the run commit and the list between them (already computed in `index.py:64-90`). |
| 4 | Report | `monday/replay/report.py:640-652` | The survivor-bias sentence comes after several other paragraphs, not at the top as §11.3 says. | Move it to the first paragraph. |
| 5 | Report | `monday/replay/index.py:139-152`, `:275-279` | Account B is counted in the book index beside the virtual books, and the ambiguous bound is one pooled figure. | Keep B in the per-account table only; give the bound per book. |
| 6 | Live report | `monday/report.py:300-317`, `:455-457` | The latency fields are read from `entry_sent` rows that carry unparseable stamps (EA-44); the untrustworthy-minutes line depends on the same data. | Fix with EA-44. |
| 7 | Live report | `monday/report.py` | No R figure, no dollars at risk, no costs line and no weekly report beside the daily one (§11.5 asks for R and costs beside $). | Reuse the replay report's columns. |
| 8 | Live virtual books | `monday/books.py` | The live books do not use the replay's fill functions (ask vs limit, snapshot triggers, gap vs bar open), so live and replay books can differ on the same day. | Call `monday/replay/books.py`'s functions from the live books. |
| 9 | Live signals | `monday/signals.py` (condition 1 ask, VWAP fallback, EMA9, c5 zero volume, c6 QQQ minute) | Small differences between the live and replay forms of the seven conditions, including a fallback from the ask to the last price and a VWAP fallback. | One shared function per condition, used by both trees. |
| 10 | Live signals | `monday/engine.py` (stale candle) | A candle older than 180 s can be evaluated again on a later cycle. | Mark a candle as decided once. |
| 11 | In-play set | `monday/engine.py:1113-1116` | When the in-play set cannot be built, the engine defers and retries instead of writing the `data_gap` row R6 asks for. | Write the `data_gap` row and keep V1/V4 out for the session. |
| 12 | Shadow book | `monday/shadow.py` | The shadow book (ranks 101–190) is defined by rank rather than by membership of the tradable 100 on that day. | Use the day's tradable set. |
| 13 | Partial fill | `monday/accounts.py` | After a partial fill the legs keep the ask-based levels rather than levels from the fill. | Recompute from the average fill, as for a full fill. |
| 14 | Wide spread | `monday/signals.py:181-182` and the replay | A wide spread on an exit quote is not treated as a quote defect live, while the replay treats it differently. | One defect rule in both trees. |
| 15 | Second replay path | `monday/history.py:297` (`run`) | An older replay path still exists and, by the line reading, sees bars from later in the day. | Remove it from the package or make it refuse to run. |
| 16 | Acceptance | `monday/replay/acceptance_items.py`, `acceptance_run.py`, `monday/acceptance.py` | The acceptance mapping still runs legacy items, and several §13 items have no test (including §13.6, see EA-6). | Map every §13 item to a test that can fail. |
| 17 | Positional sweep | `tools/` positional sweep | It exits with code 1: 60 hits, 10 with no recorded reason. | Record a reason for each hit or remove it. |
| 18 | Port scenarios | `monday/replay/port_scenarios.py` | 19 of 20 scenarios pass; `partial_fill_settlement` fails; some scenarios are duplicated. | Resolve the failing scenario before it is used as evidence. |
| 19 | Deploy | `monday/deploy/README.md` | The README's enable list names the wrong watchdog unit; `pt-session-run` lives outside the tree and some units run as root. | Bring the list into line with the units that exist. |
| 20 | Deploy | `monday/deploy/` (sampler, backstop, holiday) | The sampler runs hourly; the backstop's confirm-failed path and a holiday start can loop. | Each unit ends cleanly on a closed day. |
| 21 | Replay details | `monday/replay/` | Duplicate rounding helpers; a `-1` bar index; equity taken at entry for sizing; V6 high-water mark; halts not applied in the replay; the half-day count; `size_tape` broken; one-year limit in `corporate.py`. | Each is small; each should be checked against §6–§8 when the replay is next touched. |

## 6. Status

| Finding | Severity | Touches | State at `2ba8799` |
|---|---|---|---|
| EA-1 volume baseline 19 sessions | Critical | LIVE | Open. Affects Monday 14 Dec. |
| EA-2 replaced leg ids | Critical | LIVE | Open. |
| EA-3 quantity doubling on reconcile | High | LIVE, EVID | Open. |
| EA-4 confirm before flatten on restart | High | LIVE | Open. |
| EA-5 holdout never replayable | High | 5Y, EVID | Open. |
| EA-6 random-entry test missing | High | EVID | Open. |
| EA-7 to EA-19 | High / Medium | LIVE | Open. |
| EA-20 to EA-28 | High / Medium | 5Y | Open. Move the five-year number. |
| EA-29 to EA-36 | Medium / High | 5Y, EVID | Open. |
| EA-42, EA-44, EA-46, EA-47, EA-50 | Medium / High | EVID, LIVE | Open. |
| EA-64 table | Low / Medium | mixed | Open. |

## 7. Checked and found correct

- **R7 on the real accounts:** the last entry is derived from the session's own close (20 minutes before the flatten); the flatten and the confirmation follow the calendar, through `run_session`.
- **The fixed-time items of the earlier review (GR-1, GR-3):** the timers and the backstop now take their times from `monday/deadline.py`; a 13:00 session flattens at 12:50.
- **The backstop unit** is enabled in the deploy README.
- **The full test suite at `2ba8799`:** 964 passed, 34 skipped, 0 failed.
- **Identifier scan:** zero hits on every branch, in text, PDFs (text, metadata, raw bytes), xlsx/docx, and every commit's author, committer and message.
- **No API keys or credential files** are committed on any branch.

---
*المدقق الخارجي (the External Auditor). This document records findings only; it changes no code and instructs no one.*
