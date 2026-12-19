# Code review of `code/merged-2026-12-12` at `40af4e2`, pass 5 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Tree read:** `40af4e2`, zip sha256 `a29dde18…`, line numbers this tree's.

**Scope:** what he reads and what tells him the box is alive:
- `monday/report.py`: the summary and the markdown;
- `monday/watchdog.py`: the alerts and the `state` command;
- `monday/universe.py` and the entry gate that consumes it;
- `monday/portal.py`, read but nothing found worth a finding: it reads files only, imports no client, and its numbers come from the same logs as the report.

---

### L21. The watchdog's primary alert fires every day by design, and its verdict never clears

`check` (watchdog.py, 50) raises `engine_stale` when the heartbeat is older than `heartbeat_stale_sec` (180 s). The heartbeat is written only by `_mark_and_publish`, which runs from `on_minute` and `close`. The engine writes no heartbeat before the first cycle at 09:25 and none after the 15:50 close, so from about 15:54 every evening, and from boot until 09:25 every morning, the watchdog raises the alert that means "the engine has stopped".

`state` (137) then sets `verdict` to `attention` unless `not alerts` (193), where `alerts` is every line ever written to `watchdog_alerts.jsonl`, not the conditions open now. One historical alert makes the verdict `attention` for the rest of the box's life, and `alert_count` grows without bound.

**Cost.** The one signal that is supposed to tell him the engine died fires twice a day when it is healthy, and the single-word verdict he will look at is permanently `attention` after the first evening. That is how an alert becomes noise, and the module's own comment about the feed after the close shows the author knew the principle.

**Fix.** Write a heartbeat from the pre-open, the 07:00 check and a once-a-minute idle tick, or judge staleness only inside the session window (`session_hours` already knows it). Make the verdict depend on the alerts whose condition is currently true, and keep the historical file as history.

**Test.** A heartbeat at 16:00 with no session open: assert no `engine_stale`. A stale alert written yesterday and a healthy heartbeat now: assert `verdict == "ok"`.

### L22. `position_size_result` is arithmetic extrapolation presented beside measured results

`report.py` (390) computes, for 20, 50 and 100 percent, `sum(realized pnl) * p / 20.0`. It is a linear rescale of what the 20% size produced.

**Cost.** At 50% the two slots need 100% of equity and at 100% they need 200%, which the cash guard and the deployment cap refuse; the field also ignores that a larger position changes the fills and the stops' dollar risk. Anyone reading `summary.json` or a portal that surfaces it sees three numbers where one is measured and two are not, and nothing in the field says which. It is not in `report.md`, which is the only reason this is not higher.

**Fix.** Either drop the field or rename it `position_size_linear_extrapolation` and add a `simulated: false` beside it. A real answer needs the books' fill model at the other sizes.

**Test.** Assert the field carries its `simulated: false` flag, or that it is absent.

### L23. The report names the wrong latency figure when both exist

`report.py` (312): `"figure": lat_used[0]`, where `lat_used` is `sorted({...})` of the source labels. Sorted alphabetically, `declared …` precedes `measured …`, so a session that began on the declared 2 s and switched to a measured median reports `declared` as the figure used, whatever the entries actually used.

**Cost.** The report's own line about which latency priced the decisions is wrong in exactly the session where the answer matters, the first live one.

**Fix.** Report the figure of the last entry, or a count per source, not the first label alphabetically.

**Test.** Two entries, one `declared` and one `measured`: assert the report names both with counts.

### L24. The entry gate is a rank test, so an unmeasured name can trade when fewer than 100 names are qualified

`universe.rank_pool` (39) sorts measured names first and unmeasured after, then cuts `qualified[:100]` for the tradable list, and the comment at 51 states the rule: an unmeasured name can never be tradable, whatever its rank number says. But `lock` returns `ranks` for every name in the pool including the unmeasured (110), and the engine's entry gate is `self.ranks.get(symbol) <= 100` (engine.py, 707, 914, 973), not membership in the tradable list. On a day with 90 qualified names, the first ten unmeasured names carry ranks 91 to 100 and pass the gate.

The same three gates hardcode 100 instead of reading `universe.tradeable_count`, so a session configured with a different cut silently keeps the 190/100 one.

**Cost.** A name with no liquidity measurement can be ordered, which is the one thing the universe rule forbids, and the universe record would show it as shadow. It also means the logged `tradeable` list and the set the engine can actually trade are two different sets.

**Fix.** Gate on membership in `self.tradeable` (a set), not on the rank number, and read the count from config.

**Test.** 90 measured and 100 unmeasured names; assert no order on an unmeasured name and that `tradeable` in the log equals the set the engine can trade.

---

## What this means for the run

L21 is the one that decides whether he can trust the box's own signals on Monday: an alert that fires every evening and a verdict that never clears will be ignored by Wednesday. L24 is a rule violation that needs a day with fewer than 100 qualified names to bite, which makes it unlikely on Monday and certain eventually. L22 and L23 are reporting defects that mislead a reader rather than the engine.

**Every fix lands with its named test.** The existing suites pass with every finding above present, so their passing is not evidence for these points.
