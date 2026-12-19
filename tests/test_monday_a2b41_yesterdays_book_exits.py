"""A2B-41: yesterday's virtual book exits do not enter today's report.

A PT_HOME reused across sessions keeps its log directory: pre-open rolls the session forward in
`state.json` but nothing archives `books.jsonl`. `report.build` aggregated every `book_exit` row in the
file, so a day's book totals included the previous session's trades - the auditor's reproduction:
a V0 exit for +101 recorded yesterday, pre-open run for the next day with zero closed V0 trades, and
the report showed one win and +101.

The row now carries its session date, and the report counts only the rows of the session it is
reporting. Rows written before this change carry no date and are still counted, because a log that
cannot say which day it belongs to cannot be filtered honestly.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import report                                        # noqa: E402

TODAY = "2026-12-14"
YESTERDAY = "2026-12-11"


def _home(tmp_path, rows):
    (tmp_path / "log").mkdir()
    (tmp_path / "state.json").write_text(json.dumps({"session_date": TODAY,
                                                     "accounts": {"A": {"equity": 100000.0,
                                                                        "realized": 0.0,
                                                                        "closed": []}}}))
    with open(tmp_path / "log" / "books.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return str(tmp_path)


def _book_exit(day, pnl, sym="AAA"):
    row = {"kind": "book_exit", "book": "V0", "symbol": sym, "qty": 10, "entry": 100.0,
           "exit": 100.0 + pnl / 10.0, "rule": "target", "pnl": pnl, "t": "10:30"}
    if day is not None:
        row["day"] = day
    return row


def test_yesterdays_book_exits_are_not_in_todays_report(tmp_path):
    doc = report.build(_home(tmp_path, [_book_exit(YESTERDAY, 101.0)]))
    # a book with no trades today is absent from the day's table, which reads as zero: the property
    # under test is that yesterday's +101 is not in it
    v0 = (doc.get("books") or {}).get("V0") or {}
    assert v0.get("trades", 0) == 0, v0
    assert (v0.get("pnl") or 0) == 0, v0
    assert v0.get("wins", 0) == 0, v0


def test_todays_book_exits_are_counted(tmp_path):
    doc = report.build(_home(tmp_path, [_book_exit(TODAY, 5.0), _book_exit(YESTERDAY, 101.0)]))
    v0 = (doc.get("books") or {}).get("V0") or {}
    assert v0.get("trades") == 1, v0
    assert v0.get("pnl") == 5.0, v0
