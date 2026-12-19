"""out/index.json: the dashboard's schema, absent-not-zero, and agreement with the report."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as R, index as IDX, report as RPT   # noqa: E402


def _trade(book="V0", pnl=100.0, risk=130.0, amb=False):
    return {"book": book, "symbol": "AAA", "entry": 100.0, "exit": 101.3, "shares": 200,
            "pnl": pnl, "risk": risk, "r": pnl / risk, "kind": "target", "ambiguous": amb,
            "offset_cents": 2.0, "offset_bps": 2.0, "offset_over_r": 0.03, "below_33_33": False,
            "entry_minute": 10, "exit_minute": 20}


def _entry(book="V0", filled=True):
    return {"book": book, "symbol": "AAA", "i": 10, "ask": 100.0, "limit": 100.02, "offset": 0.02,
            "offset_cents": 2.0, "offset_bps": 2.0, "below_33_33": False, "filled": filled,
            "returned_within_60s": None}


def _day(day, trades, entries, ambiguous=0, decisions=None):
    r = R.DayResult(day)
    r.trades, r.entries, r.ambiguous = trades, entries, ambiguous
    r.decisions = decisions or []
    return r


def test_the_schema_and_the_books_are_declared():
    doc = IDX.build([_day("2025-01-02", [_trade()], [_entry()])],
                    meta={"data_source": "sip", "rules_sha": "a" * 64})
    assert doc["schema"] == "paperdesk.replay-index/1"
    assert doc["data_source"] == "sip" and doc["start_equity"] == 100000.0
    assert doc["books"][0]["id"] == "V0" and doc["books"][0]["start_equity"] == 100000.0
    assert doc["books"][0]["kind"] == "book" and doc["synthetic"] is False
    assert doc["rules_sha256"] == "a" * 64


def test_a_declared_book_sits_out_a_day_as_zero_and_an_undeclared_one_is_absent():
    """The portal's rule: a session with no trades is pnl 0 and trades 0; a book not in the run
    has no row at all."""
    doc = IDX.build([_day("2025-01-02", [_trade("V0")], [_entry("V0")])],
                    meta={"data_source": "sip"}, declared=["V0", "V2"])
    row = doc["days"][0]["books"]["V2"]
    assert row["pnl"] == 0.0 and row["trades"] == 0 and row["end_equity"] == 100000.0
    assert "V3" not in doc["days"][0]["books"]          # never declared, never traded: absent
    assert [b["id"] for b in doc["books"]] == ["V0", "V2"]


def test_the_day_row_carries_trades_r_values_and_dollars_at_risk():
    doc = IDX.build([_day("2025-01-02", [_trade(pnl=100.0, risk=130.0), _trade(pnl=-65.0, risk=130.0)],
                          [_entry(), _entry()])], meta={"data_source": "sip"})
    row = doc["days"][0]["books"]["V0"]
    assert row["trades"] == 2 and row["wins"] == 1
    assert row["pnl"] == 35.0 and row["risk_sum"] == 260.0
    assert len(row["r_values"]) == 2                       # a histogram needs trades, not a sum
    assert abs(row["r"] - (100.0 / 130.0 - 65.0 / 130.0)) < 1e-3   # rounded to 4 dp


def test_the_index_pnl_matches_the_report_for_the_same_day():
    days = [_day("2025-01-02", [_trade(pnl=100.0), _trade(pnl=-40.0)], [_entry(), _entry()])]
    doc = IDX.build(days, meta={"data_source": "sip"})
    rep = RPT.build(days, meta={"data_source": "sip"})
    assert doc["days"][0]["books"]["V0"]["pnl"] == rep["books_summary"]["V0"]["pnl"]


def test_near_miss_and_quality_are_carried_per_day():
    decisions = [{"kind": "near_miss", "symbol": "AAA", "rank": 5, "score": 6, "failed": "c5"},
                 {"kind": "near_miss_minute", "minute": "10:00", "total": 3, "by_condition": {"c5": 3}}]
    doc = IDX.build([_day("2025-01-02", [], [], decisions=decisions)], meta={"data_source": "sip"})
    nm = doc["days"][0]["near_miss"]
    assert nm["six_of_seven"] == 3 and nm["top"][0]["failed"] == ["c5"]
    assert doc["days"][0]["quality"]["feed"] == "sip"


def test_a_synthetic_source_is_labelled(tmp_path):
    doc = IDX.build([_day("2025-01-02", [_trade()], [_entry()])], meta={"data_source": "synthetic"})
    path = IDX.write(doc, str(tmp_path))
    assert json.load(open(path))["data_source"] == "synthetic"
