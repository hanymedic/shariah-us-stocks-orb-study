# engine/replay — the historical replay, the virtual books, the report

Mine (replay side). Nothing here edits `engine/engine.py`, `engine/config.json`, `engine/exits.py`,
`engine/report.py`, the harness, or `history.py`.

| file | what it is |
|---|---|
| `quote_source.py` | the quote accessor the replay consumes: `snapshot(source, sym, at)` dispatches to the live `LiveMarket.quote_for(sym, now)` or to a recorded path; maps `QuoteUnavailable` reasons to the §5 guards |
| `books.py` | the §6 limit rule and the §8 fill model: entry rests against the recorded ask path, stop on the last trade filling at the bid, target only 1 c through, V6 floors, R and dollars at risk |
| `signals.py` | the seven conditions and the guards, prefix series only |
| `engine.py` | `run_day(day_bars, history)` and `simulate_day(...)`: every book on the same signals, one gate |
| `report.py` | the report: R beside dollars, mean dollars at risk, ambiguous-minute bound, both curves, the headers |
| `missed.py` | the missed book and the §9 decision rule |
| `holdout.py` | the seal: sha256 of the frozen rules, recorded before opening, opened once |
| `cli.py` | run a range of days from a store and write the report |
| `synth.py` | synthetic sessions for tests. Never a result; the report prints SYNTHETIC |

Run the tests: `python3 -m pytest tests/test_replay_*.py`
