"""The payload the day ends on: what it says, and where its signals come from.

Observed on 2026-12-14: the page's last write of the day came from `close()`, which publishes with no
signals at all, so the screen went blank at the moment the session ended. Nothing republished after the
15:52 confirmation, so the page still said CLOSING after the day had been verified over - and it said
CLOSING from 15:50 whether or not anything had actually been closed, because the word was the clock
crossing `flat_by` and nothing else.

What must be true now:
  - the terminal word (CLOSED) appears only when a confirmation verified flat for this session;
  - an unconfirmed close says CLOSING and says why;
  - the post-close payload carries the session's own last non-empty screen, with the asof it was
    published at, never recomputed;
  - a session that published nothing says so rather than publishing an empty list;
  - the heartbeat's word and the payload's word are the same word;
  - nothing in that block comes from rejections.jsonl or from a near-miss row.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_monday_engine as base          # noqa: E402


def payload(eng):
    with open(os.path.join(eng.home, "portal_live.json")) as f:
        return json.load(f)


def heartbeat(eng):
    with open(os.path.join(eng.home, "heartbeat.json")) as f:
        return json.load(f)


def screen(*symbols):
    """A cycle's signal dict, in the shape `_mark_and_publish` receives."""
    out = {}
    for i, sym in enumerate(symbols):
        out[sym] = {"symbol": sym, "rank": i + 1, "score": 0.9 - i / 100.0, "ready": True,
                    "fail": None, "ask": 100.02 + i, "bid": 100.0 + i,
                    # a field the payload must NOT publish: only the seven named keys travel
                    "detail": "not published"}
    return out


def publish(eng, hhmm, sigs, force_flat=False):
    eng._mark_and_publish(base.at(hhmm), sigs, force_flat)
    return payload(eng), heartbeat(eng)


# --------------------------------------------------------------- the word itself
def test_the_page_says_open_while_the_session_trades(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    pl, hb = publish(eng, "15:40", screen("S001", "S002"))
    assert pl["market"] == "OPEN", pl.get("market")
    assert pl["close_confirmed"] is False
    assert pl["market_reason"] is None
    assert [r["symbol"] for r in pl["signals"]] == ["S001", "S002"]
    assert pl["signals_state"] == "live"
    assert hb["market"] == "OPEN"


def test_the_terminal_word_waits_for_a_confirmed_close(tmp_path):
    """CLOSING is not the end of the day. Only the confirmation's record is."""
    eng, cfg, symbols = base.build(tmp_path)
    publish(eng, "15:40", screen("S001"))
    pl, hb = publish(eng, "15:50", {}, force_flat=True)          # the close's own publish
    assert pl["market"] == "CLOSING", pl.get("market")
    assert pl["close_confirmed"] is False
    assert "confirmation has not run" in (pl["market_reason"] or ""), pl.get("market_reason")
    assert hb["market"] == "CLOSING" and hb["close_confirmed"] is False

    rec = eng.confirm(base.at("15:52"))                          # a clean, verified flat
    assert rec["kind"] == "close_confirmed", rec
    pl = payload(eng)
    hb = heartbeat(eng)
    assert pl["market"] == "CLOSED", pl.get("market")
    assert pl["close_confirmed"] is True
    assert pl["market_reason"] is None
    assert hb["market"] == "CLOSED" and hb["close_confirmed"] is True


def test_an_unconfirmed_close_says_closing_and_why(tmp_path):
    """A confirmation that found the book unresolved is not the end of the day, and the page says so."""
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.pending = [{"order_id": "ghost-1", "symbol": "S001", "side": "sell", "qty": 10}]
    publish(eng, "15:50", {}, force_flat=True)
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    pl = payload(eng)
    assert pl["market"] == "CLOSING", pl.get("market")
    assert pl["close_confirmed"] is False
    assert "unresolved_ledger_orders" in (pl["market_reason"] or ""), pl.get("market_reason")
    assert heartbeat(eng)["market"] == "CLOSING"


def test_a_confirmation_from_another_session_does_not_close_this_one(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    publish(eng, "15:40", screen("S001"))
    eng.confirm(base.at("15:52"))
    assert payload(eng)["market"] == "CLOSED"
    # the next day's session has not been confirmed, whatever yesterday's record says
    eng.state["session_date"] = "2026-12-15"
    pl, hb = publish(eng, "15:50", {}, force_flat=True)
    assert pl["market"] == "CLOSING", pl.get("market")
    assert pl["close_confirmed"] is False
    assert "2026-12-14" in (pl["market_reason"] or ""), pl.get("market_reason")
    assert hb["market"] == "CLOSING"


# --------------------------------------------------------------- the signals block
def test_the_post_close_payload_carries_the_last_screen_with_its_own_asof(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    live, _ = publish(eng, "15:40", screen("S001", "S002", "S003"))
    asof = live["signals_asof"]
    rows = live["signals"]
    assert live["signals_state"] == "live" and len(rows) == 3

    pl, _ = publish(eng, "15:50", {}, force_flat=True)
    assert pl["signals"] == rows, "the post-close payload did not carry the session's own last screen"
    assert pl["signals_state"] == "carried", pl.get("signals_state")
    assert pl["signals_asof"] == asof, "the carried block lost its original asof"
    assert pl["signals_carried_from"] == asof
    assert pl["signals_recomputed"] is False
    assert "15:40" in str(asof), asof
    # and the seven published keys only: nothing else from the signal travels to the page
    assert set(rows[0]) == {"symbol", "rank", "score", "ready", "fail", "ask", "bid"}


def test_a_session_that_published_nothing_says_so(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    pl, _ = publish(eng, "15:50", {}, force_flat=True)
    assert pl["signals"] == []
    assert pl["signals_state"] == "never_published", pl.get("signals_state")
    assert pl["signals_asof"] is None
    assert "published no signals" in (pl["signals_note"] or ""), pl.get("signals_note")


def test_a_mid_session_minute_with_nothing_ready_is_not_dressed_up_as_a_screen(tmp_path):
    """The carry is a post-close rule: a quiet minute in the session reports itself, not an old screen."""
    eng, cfg, symbols = base.build(tmp_path)
    publish(eng, "15:40", screen("S001", "S002"))
    pl, _ = publish(eng, "15:41", {}, force_flat=False)
    assert pl["signals"] == []
    assert pl["signals_state"] == "live_empty", pl.get("signals_state")


def test_nothing_comes_from_rejections_or_near_misses(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    eng.chain.append("rejections.jsonl", {"account": "A", "symbol": "REJX", "reason": "spread",
                                          "minute": "15:39"})
    eng.chain.append("decisions.jsonl", {"kind": "near_miss", "symbol": "NMX", "rank": 4,
                                         "minute": "15:39"})
    publish(eng, "15:40", screen("S001"))
    pl, _ = publish(eng, "15:50", {}, force_flat=True)
    got = [r["symbol"] for r in pl["signals"]]
    assert got == ["S001"], got
    assert "REJX" not in got and "NMX" not in got


# --------------------------------------------------------------- one word, two files
def test_the_heartbeat_and_the_payload_carry_the_same_word(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    for hhmm, sigs, flat in (("15:40", screen("S001"), False), ("15:50", {}, True)):
        pl, hb = publish(eng, hhmm, sigs, force_flat=flat)
        assert hb["market"] == pl["market"], (hhmm, hb["market"], pl["market"])
        assert hb["market_reason"] == pl["market_reason"], (hhmm, hb.get("market_reason"),
                                                            pl.get("market_reason"))
        assert hb["close_confirmed"] == pl["close_confirmed"], hhmm
    eng.confirm(base.at("15:52"))
    pl, hb = payload(eng), heartbeat(eng)
    assert hb["market"] == pl["market"] == "CLOSED", (hb["market"], pl["market"])
    assert hb["close_confirmed"] is True and pl["close_confirmed"] is True
    assert hb["session_closed"] is True, "the trading window is still reported as closed"


def test_the_confirmation_does_not_rewrite_the_heartbeats_pid_or_time(tmp_path):
    """The heartbeat's pid and at belong to the live process; a confirmation is not that process."""
    eng, cfg, symbols = base.build(tmp_path)
    publish(eng, "15:40", screen("S001"))
    before = heartbeat(eng)
    eng.confirm(base.at("15:52"))
    after = heartbeat(eng)
    assert after["pid"] == before["pid"], (before.get("pid"), after.get("pid"))
    assert after["at"] == before["at"], (before.get("at"), after.get("at"))
    assert after["market"] == "CLOSED"


def test_the_close_and_the_confirmation_together_end_the_day_on_the_page(tmp_path):
    """The live path, not a hand-built publish: close() then confirm()."""
    eng, cfg, symbols = base.build(tmp_path)
    publish(eng, "15:40", screen("S001", "S002"))
    eng.close(base.at("15:50"))
    pl = payload(eng)
    assert pl["market"] == "CLOSING", pl.get("market")
    assert [r["symbol"] for r in pl["signals"]] == ["S001", "S002"], pl["signals"]
    assert pl["signals_state"] == "carried"
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmed", rec
    pl = payload(eng)
    assert pl["market"] == "CLOSED" and pl["close_confirmed"] is True
    assert [r["symbol"] for r in pl["signals"]] == ["S001", "S002"]
    assert pl["signals_asof"] == payload(eng)["signals_carried_from"]


def test_a_position_still_held_names_itself_on_the_page(tmp_path):
    """The commonest failure there is. A position still held at 15:52 carries no class and no error on
    its problem row, and the page used to render that as "did not verify flat: unspecified"."""
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    publish(eng, "15:50", {}, force_flat=True)
    rec = eng.confirm(base.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    plain = [p for p in rec["problems"] if p.get("positions")]
    assert plain, rec["problems"]
    assert "class" not in plain[0] and "error" not in plain[0], plain[0]
    reason = payload(eng)["market_reason"] or ""
    assert "positions_still_held" in reason, reason
    assert "A" in reason and "S001" in reason, reason
    assert "unspecified" not in reason, reason
