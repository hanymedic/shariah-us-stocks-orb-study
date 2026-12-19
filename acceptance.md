# Acceptance, 2026-12-12T01:00:59-0500

Verdict: **all automated checks pass**  ({"pass": 27, "fail": 0, "not_run": 7, "total": 34})

| # | Item | Status | Number behind it |
|---|---|---|---|
| 1-16-17 | Items 1, 16 and 17: the 20 scenarios ported, run_day, and the two contract tests shipped in our tree | not run | owned by the replay builder |
| 10 | Item 10: the 15:50 close and the 15:52 zero check | pass | deselected 11, passed 2 |
| 11-12 | Items 11 and 12: a stream drop over two minutes, a halt and a resume | pass | passed 11 |
| 13 | Item 13: the guards, including the 5 s stale quote | pass | passed 5 |
| 14 | Item 14: the virtual books, the trade-triggered stop and the V6 floors | pass | passed 23 |
| 15 | Item 15: the chain verifies with per-file counts | pass | passed 9 |
| 15a | Item 15a: latency over entry-window minutes only, and the 07:00 check | pass | passed 3 |
| 15b | Item 15b: the four entry stage times | pass | deselected 8, passed 1 |
| 15d | Item 15d: on-demand quotes, subscribe and drop | pass | deselected 5, passed 4 |
| 15e | Item 15e: ambiguous replay minutes and the target-first bound | not run | owned by the replay builder |
| 15f | Item 15f: mean dollars at risk per book | not run | owned by the replay builder |
| 16-18-contract | Items 16-18: the blind-replay contract (v06 reference checks) | pass | passed 9 |
| 19 | Item 19: the holdout sealed by the frozen rules' sha256 | not run | owned by the replay builder |
| 22 | Item 22: the per-group decision rule for the missed book | pass | passed 3 |
| 23 | Item 23: books entering on the §6 limit against the ask path | not run | owned by the replay builder |
| 3-15c | Item 3 and 15c: limit offset, ceil and the tick under $33.33 | pass | deselected 7, passed 2 |
| 4 | Item 4: the 10 s window from acceptance, capped at the minute | pass | passed 6 |
| 5 | Item 5: partial fill at 10 s, remainder cancelled, OCO for the filled quantity | pass | deselected 10, passed 1 |
| 6 | Item 6: the missed book opens at the first ask after the cancel | pass | deselected 20, passed 3 |
| 7 | Item 7: B with an odd quantity and with one share | pass | deselected 10, passed 1 |
| 8 | Item 8: a stop rejected with 422 sold at once and logged with its prices | pass | deselected 10, passed 1 |
| 9 | Item 9: the daily stop in one account only | pass | deselected 9, passed 2 |
| day-sim-1 | Whole-day simulation, seed 1 | pass | deselected 49, passed 24 |
| day-sim-13 | Whole-day simulation, seed 13 | pass | deselected 61, passed 12 |
| day-sim-2 | Whole-day simulation, seed 2 | pass | deselected 61, passed 12 |
| day-sim-3 | Whole-day simulation, seed 3 | pass | deselected 61, passed 12 |
| day-sim-5 | Whole-day simulation, seed 5 | pass | deselected 61, passed 12 |
| day-sim-8 | Whole-day simulation, seed 8 | pass | deselected 61, passed 12 |
| day-sim-forced | Whole-day simulation, forced daily-stop day | pass | deselected 72, passed 1 |
| fast | The fast suite (every test except the whole-day simulation) | pass | passed 288 |
| feed | The feed gate: SIP requested, refusal instead of a silent fallback | pass | passed 8 |
| relay | Item 11 delivery: a mail or chat relay | not run | owned by the deployment, pending the watcher |
| scenarios | The 20 replay scenarios of the base repository | pass | scenarios 20/20 |
| vps | 15a live: a real 07:00 run on the VPS with the SIP stream | not run | owned by the needs the VPS |
