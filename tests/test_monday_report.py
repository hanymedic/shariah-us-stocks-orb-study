"""The daily report: what it must contain, and what it must refuse to imply."""
import json
import os

import pytest

from monday import report


def test_stage_times_and_slippage_and_data_gap_blocks_are_in_the_summary(tmp_path):
    """SPEC v06 §6 and §12: the six stage times, the actual slippage beside the modelled figure, and
    the data_gap count are readings in the report, and a missing pair is null rather than zero."""
    st = report.stage_times(
        [{"symbol": "AAA", "order_id": "o1", "signal_close_ts": "2026-12-14T10:00:00 ET",
          "snapshot_ts": "2026-12-14T10:00:00.400 ET", "sent_ts": "2026-12-14T10:00:00.600 ET",
          "accepted_ts": "2026-12-14T10:00:00.900 ET"}],
        [{"order_id": "o1", "filled": True, "slippage_actual_bps": 1.0, "slippage_modelled_bps": 2.0}],
        [{"order_id": "o1", "fill_ts": "2026-12-14T10:00:02.900 ET",
          "legs_replaced_ts": "2026-12-14T10:00:03.400 ET"}])
    med = st["median"]
    assert med["close_to_snapshot"] == pytest.approx(0.4)
    assert med["snapshot_to_sent"] == pytest.approx(0.2)
    assert med["sent_to_accepted"] == pytest.approx(0.3)
    assert med["accepted_to_fill"] == pytest.approx(2.0)
    assert med["fill_to_legs_replaced"] == pytest.approx(0.5)
    assert med["seconds_to_fill"] is None, "no measure row: null, never zero"
    sl = report.slippage_record([{"filled": True, "slippage_actual_bps": 1.0, "slippage_modelled_bps": 2.0},
                                 {"filled": True, "slippage_actual_bps": 3.0, "slippage_modelled_bps": 2.0}])
    assert sl["actual_mean_bps"] == pytest.approx(2.0) and sl["modelled_bps"] == pytest.approx(2.0)
    assert sl["actual_worst_bps"] == pytest.approx(3.0)
    assert "never moves the execution price" in sl["note"]


def test_a_window_without_a_missed_row_names_that_instead_of_nulling_silently():
    out = report.entry_windows([{"order_id": "o9", "symbol": "AAA", "mechanism": {}}], [])
    assert out["rows"][0]["missed_result_pct"] is None
    assert out["rows"][0]["missed_result_source"] == "no missed row for this order id"
    out2 = report.entry_windows([{"order_id": "o9", "symbol": "AAA", "mechanism": {}}],
                                [{"order_id": "o9", "pct": 1.5}])
    assert out2["rows"][0]["missed_result_pct"] == 1.5
    assert out2["rows"][0]["missed_result_source"] == "missed book"


def test_quote_defect_and_post_halt_exits_are_on_their_own_lines_never_in_the_averages():
    """His rule 5, 2026-12-12."""
    closed = [
        {"symbol": "AAA", "rule": "quote_defect", "pnl": -12.5, "entry": 100.0, "exit": 99.9,
         "qty": 125, "ts_et": "10:20 ET", "quote_reason": "quote_stale"},
        {"symbol": "BBB", "rule": "time", "pnl": -3.0, "entry": 50.0, "exit": 49.9, "qty": 30,
         "quote_defect": True, "quote_reason": "no_quote"},
        {"symbol": "CCC", "rule": "time", "pnl": 8.0, "after_halt": True},
        {"symbol": "DDD", "rule": "target", "pnl": 40.0}]
    out = report.quote_defect_exits(closed, [])
    assert out["quote_defect"]["count"] == 2
    assert out["quote_defect"]["pnl"] == -15.5
    assert {r["symbol"] for r in out["quote_defect"]["rows"]} == {"AAA", "BBB"}
    assert out["post_halt"]["count"] == 1 and out["post_halt"]["rows"][0]["symbol"] == "CCC"
    assert out["excluded_from_averages"] is True
    assert "assumption, not a measurement" in out["replay_note"]
    assert "DDD" not in {r["symbol"] for r in out["quote_defect"]["rows"] + out["post_halt"]["rows"]}


def test_a_daily_stop_with_a_bad_quote_is_still_taken_and_classified():
    """His rule 3: the daily stop sells at market immediately; a bad quote does not delay it, it
    classifies it."""
    from monday.accounts import Account
    import monday_fakes as fakes
    from test_monday_accounts import CFG, at

    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at,
                sleep=lambda s: None)
    a.positions = [{"symbol": "AAA", "qty": "10", "avg_entry_price": "100.0",
                    "current_price": "99.0", "market_value": "990.0",
                    "unrealized_pl": "0", "unrealized_plpc": "0"}]

    class _M:
        def snapshot(self, sym):
            return {"bid": 0.0, "ask": 0.0, "last": 0.0, "quote_ts": ""}

    a.market = _M()
    a.exit_position("AAA", "daily stop hit", "daily_stop")
    ex = [r for n, r in rows if r.get("kind") == "exit"][-1]
    assert ex["quote_defect"] is True and ex["waited"] is False
    assert client.posted, "the sell was posted anyway"
