# legacy/ - the earlier engine, kept and not run

`legacy/engine/` is the engine that ran the sessions before the Monday engine. **Nothing in `monday/` imports it and no unit starts it**, checked with `grep` across the code, the deploy units and the runbook.

It is kept rather than deleted because the recorded sessions still verify with it: `python3 legacy/engine/engine.py verify --log sessions/2026-12-11/log` recomputes every hash of the 11 December session, and `legacy/engine/report.py` rebuilds that day's report. **That path is on the branch `recorded-session-2026-12-11`, not on main:** the session record moved there on 13 December 2026, so the command runs from a checkout of that branch.

`legacy/OPERATIONS.md` is the document that told an operator to run it. **It was on the same branch as the Monday engine, and following it would have started the wrong program**: `MondayEngine` reads `$PT_HOME/config.json` first, and that file has no `accounts`, `session`, `rules` or `execution`, so it attaches no accounts and runs a session with none, without an error.

**The engine that runs now is `monday/`, and its operator documentation is `monday/deploy/README.md`.**
