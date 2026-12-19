"""On-demand quotes and the four entry stage times (SPEC v04 §10, §6, acceptance 15b and 15d).

Quotes are subscribed only for names where conditions 1-6 hold, or where an order or a position is
open. A name that first qualifies gets one REST snapshot, timed as a stage. The quote door is strict:
it raises rather than serve a quote that is missing, crossed or older than the guard, and the guard
is measured on the exchange timestamp.
"""
import json
import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import marketdata                                       # noqa: E402

DAY = "2026-12-14"


def at(hhmm):
    return fakes.datetime.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=fakes.EST)


# ---------------------------------------------------------------- the market door
def test_quote_interest_is_a_set_of_names_and_moves_in_deltas():
    m = marketdata.LiveMarket(["AAA", "BBB", "CCC"])
    calls = []
    m.quote_subscriber = lambda add, drop: calls.append((add, drop))
    assert m.want_quotes(["AAA", "BBB"], now=at("09:40")) == (["AAA", "BBB"], [])
    assert m.want_quotes(["AAA", "BBB"], now=at("09:41")) == ([], []), "idempotent"
    assert m.want_quotes(["BBB", "CCC"], now=at("09:42")) == (["CCC"], ["AAA"])
    assert calls == [(["AAA", "BBB"], []), (["CCC"], ["AAA"])]
    assert len(m.quote_events) == 2 and m.quote_events[-1]["interested"] == 2


def test_the_quote_door_raises_rather_than_serving_a_quote_it_cannot_vouch_for():
    m = marketdata.LiveMarket(["AAA"])
    with pytest.raises(marketdata.QuoteUnavailable) as e:
        m.quote_for("AAA", now=at("10:00"))
    assert e.value.reason == "no_quote"
    m.set_quote("AAA", 100.01, 100.00, "2026-12-14T15:00:00Z")       # crossed
    with pytest.raises(marketdata.QuoteUnavailable) as e:
        m.quote_for("AAA", now=at("10:00"))
    assert e.value.reason == "crossed_quote"
    m.set_quote("AAA", 99.99, 100.01, "2026-12-14T14:59:50Z")        # 10 s old at 10:00 ET
    with pytest.raises(marketdata.QuoteUnavailable) as e:
        m.quote_for("AAA", now=at("10:00"))
    assert e.value.reason == "quote_stale"
    m.set_quote("AAA", 99.99, 100.01, "2026-12-14T14:59:57Z")        # 3 s old
    q = m.quote_for("AAA", now=at("10:00"))
    assert q["ask"] == 100.01 and q["source"] == "snapshot"


def test_the_stream_subscribes_trades_and_statuses_for_all_but_quotes_only_on_demand():
    market = marketdata.LiveMarket(["AAA", "BBB"])
    sent = []

    class Ws:
        def __init__(self):
            self.incoming = [[{"T": "success", "msg": "connected"}],
                             [{"T": "subscription", "trades": ["AAA", "BBB"]}],
                             [{"T": "subscription", "quotes": ["AAA"]}]]

        def connect(self):
            return self

        def send_text(self, text):
            sent.append(json.loads(text))

        def recv_text(self):
            return json.dumps(self.incoming.pop(0))

        def close(self):
            pass

    stream = marketdata.SipStream("k", "s", market, "wss://x/v2/sip", ws_factory=lambda url: Ws())
    stream.connect()
    assert sent[1]["trades"] == ["AAA", "BBB"] and "quotes" not in sent[1]
    assert market.quote_subscriber is not None
    market.want_quotes(["AAA"], now=at("09:40"))
    assert sent[-1] == {"action": "subscribe", "quotes": ["AAA"]}
    market.want_quotes([], now=at("09:41"))
    assert sent[-1] == {"action": "unsubscribe", "quotes": ["AAA"]}


def test_a_snapshot_is_read_from_the_rest_endpoint_with_its_exchange_timestamp():
    client = fakes.FakeAccountClient("data")
    client.snapshots["AAA"] = (99.99, 100.01, "2026-12-14T15:00:00Z")
    q = marketdata.fetch_quote_snapshot(client, "AAA")
    assert q == {"bid": 99.99, "ask": 100.01, "ts": "2026-12-14T15:00:00Z"}
    assert marketdata.fetch_quote_snapshot(client, "ZZZ") is None


# ---------------------------------------------------------------- the engine
def test_a_name_that_first_qualifies_gets_one_timed_snapshot_and_is_dropped_after(tmp_path):
    from test_monday_engine import build, feed_minute
    eng, cfg, symbols = build(tmp_path)
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    ask = round(bars[-1]["c"] + 0.01, 2)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    data = eng.clients["data"]
    data.snapshots["S001"] = (round(ask - 0.02, 2), ask, "2026-12-14T14:59:58Z")
    # the market carries no quote for S001, so condition 7 cannot pass until the snapshot arrives
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    stages = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    stage = [r for r in stages if r.get("kind") == "quote_stage" and r.get("symbol") == "S001"]
    assert stage, "the snapshot must be recorded as a stage"
    assert stage[0]["got_quote"] is True and stage[0]["snapshot_ms"] is not None
    assert eng.market.quote["S001"]["source"] == "snapshot"
    assert "S001" in eng.accounts["A"].entries, "the entry goes out on the snapshot's quote"
    # 2026-12-14: the whole tradable pool is subscribed for quotes at the universe lock, on the owner's
    # rule, so an unrelated pool name IS in the interest set. What it does not get is a snapshot it
    # never needed: this assertion used to read `"S002" not in eng.market.quote_interest`, which was
    # true of the narrow on-demand rule and false of the rule that has been live since 12:46 ET.
    assert "S002" in eng.market.quote_interest, "the pool is subscribed as a whole"
    assert not [r for r in stages if r.get("kind") == "quote_stage" and r.get("symbol") == "S002"], \
        "a name that needed no snapshot must not be given one"
    assert "S002" not in eng.accounts["A"].entries
    eng.watcher.join(2.0)


def test_a_name_subscribed_at_the_lock_still_gets_its_first_quote_as_a_snapshot(tmp_path):
    """SPEC v06 §10 under the pool-wide subscription: the stage is keyed on the name, not on the add.

    Since 2026-12-14 the whole tradable pool is subscribed for quotes at the universe lock, so from
    then on `want_quotes` has nothing to add for a pool name: the subscription delta is empty for
    every name in the pool. Keying the first-quote snapshot on that delta meant a pool name whose
    stream quote had not arrived never got a snapshot, never recorded a quote_stage row, and could
    satisfy neither c1 nor c7 - it could not enter, and no row said why.
    """
    from test_monday_engine import build, feed_minute
    eng, cfg, symbols = build(tmp_path)
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    ask = round(bars[-1]["c"] + 0.01, 2)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    eng.clients["data"].snapshots["S001"] = (round(ask - 0.02, 2), ask, "2026-12-14T14:59:59Z")
    assert "S001" in eng.market.quote_interest, "the pool is subscribed at the lock"
    assert eng.market.want_quotes(sorted(eng.tradeable), now=now) == ([], []), \
        "nothing to add or drop: the delta the first-quote stage used to hang on"
    qqq = fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": qqq},
                {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    log = os.path.join(eng.log_dir, "decisions.jsonl")
    stages = [json.loads(x) for x in open(log)]
    s001 = [r for r in stages if r.get("kind") == "quote_stage" and r.get("symbol") == "S001"]
    assert len(s001) == 1, "the subscribed name's first quote is one REST snapshot, timed as a stage"
    assert s001[0]["got_quote"] is True and s001[0]["snapshot_ms"] is not None
    assert s001[0]["quote_ts"] == "2026-12-14T14:59:59Z"
    # one per name per session: the next minute does not ask for it again
    later = at("10:01")
    feed_minute(eng, "10:01", {"S001": bars, "QQQ": qqq},
                {"QQQ": (499.9, 500.1, later - timedelta(seconds=1))}, later)
    stages = [json.loads(x) for x in open(log)]
    assert len([r for r in stages if r.get("kind") == "quote_stage" and r.get("symbol") == "S001"]) == 1
    eng.watcher.join(2.0)


def test_a_snapshot_older_than_the_quote_on_file_is_set_aside(tmp_path):
    """The stage must not displace a newer quote that arrived while its REST call was in flight.

    The "already has an ask" check runs before the round-trip, so a stream quote can land inside it.
    `set_quote` writes whatever it is given, so installing the snapshot unconditionally replaced the
    newer stream quote with an older one and appended it to the history out of order.
    """
    from test_monday_engine import build, feed_minute
    eng, cfg, symbols = build(tmp_path)
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    ask = round(bars[-1]["c"] + 0.01, 2)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    dclient = eng.clients["data"]
    dclient.snapshots["S001"] = (round(ask - 0.30, 2), round(ask - 0.28, 2), "2026-12-14T14:58:00Z")
    real_get = dclient.get
    stream = {"bid": round(ask - 0.01, 2), "ask": ask}

    def get_mid_flight(path, params=None, data=False):
        # the stream quotes the name one second ago while the REST snapshot is still in flight
        if path.endswith("/S001/snapshot"):
            eng.market.on_quote("S001", stream["bid"], stream["ask"], now - timedelta(seconds=1))
        return real_get(path, params, data)

    dclient.get = get_mid_flight
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    stage = [r for r in rows if r.get("kind") == "quote_stage" and r.get("symbol") == "S001"]
    assert len(stage) == 1 and stage[0]["got_quote"] is True
    assert stage[0]["installed"] is False, "an older snapshot was installed over a newer quote"
    assert eng.market.quote["S001"]["ask"] == stream["ask"]
    assert eng.market.quote["S001"].get("source") != "snapshot"
    hist = eng.market.quote_hist["S001"]
    assert [h[0] for h in hist] == sorted(h[0] for h in hist), "the history is out of order"
    eng.watcher.join(2.0)


def test_a_failed_snapshot_is_retried_three_times_and_then_left_alone(tmp_path):
    """A transient failure must not cost a name its first quote for the session, and must not retry all day.

    The name is counted as staged only when a snapshot was installed, and a per-name attempt counter
    bounds the retries at QUOTE_SNAPSHOT_ATTEMPTS.
    """
    from test_monday_engine import build, feed_minute
    from monday import engine as engine_mod
    eng, cfg, symbols = build(tmp_path)
    bars = fakes.rising_bars(DAY)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    qqq = fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)
    for hhmm in ("10:00", "10:01", "10:02", "10:03"):
        now = at(hhmm)
        feed_minute(eng, hhmm, {"S001": bars, "QQQ": qqq},
                    {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    stage = [r for r in rows if r.get("kind") == "quote_stage" and r.get("symbol") == "S001"]
    assert len(stage) == engine_mod.QUOTE_SNAPSHOT_ATTEMPTS, [r.get("got_quote") for r in stage]
    assert not any(r["got_quote"] for r in stage), "the fixture is meant to answer nothing"
    assert eng.quote_stage_attempts["S001"] == engine_mod.QUOTE_SNAPSHOT_ATTEMPTS
    eng.watcher.join(2.0)


def test_the_four_stage_times_are_on_the_entry_and_the_window_runs_from_acceptance(tmp_path):
    from test_monday_engine import build, feed_minute
    eng, cfg, symbols = build(tmp_path)
    eng.cfg["execution"].update({"entry_window_sec": 0.2, "entry_post_window_sec": 0.1,
                                 "entry_sample_sec": 0.05})
    eng.watcher.cfg = eng._flat_cfg()
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    ask = round(bars[-1]["c"] + 0.01, 2)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    eng.clients["data"].snapshots["S001"] = (round(ask - 0.02, 2), ask, "2026-12-14T14:59:59Z")
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    sent = [r for r in rows if r.get("kind") == "entry_sent" and r.get("account") == "A"]
    assert sent, "an entry must have been sent"
    rec = sent[0]
    for key in ("signal_close_ts", "snapshot_ts", "sent_ts", "accepted_ts"):
        assert rec.get(key), key
    eng.watcher.join(2.0)
    windows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "window.jsonl"))] \
        if os.path.exists(os.path.join(eng.log_dir, "window.jsonl")) else []
    if windows:
        w = [r for r in windows if r.get("kind") == "entry_window"][0]
        assert w["window_from"] == "broker acceptance"
        assert w["window_seconds"] <= 10.0


# ---------------------------------------------------------------- item 2 / 15c: the tick and the offset
def test_the_limit_rounds_up_and_the_one_cent_tick_wins_below_thirty_three_dollars():
    from monday.accounts import limit_quote
    cfg = {"entry_limit_floor_cents": 1, "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3}
    ten = limit_quote(10.0, cfg, stop=10.0 * 0.9935)
    assert ten["price"] == 10.01 and ten["effective_offset_cents"] == 1.0
    assert ten["below_33_33"] is True and ten["tick_rounded"] is True
    assert ten["effective_offset_bps"] == 10.0, "one cent on a $10 name is 10 bps, three times the cap"
    assert ten["offset_fraction_of_R"] == pytest.approx(0.1538, abs=0.001), "about 15% of the trade's risk"
    twenty = limit_quote(20.0, cfg, stop=20.0 * 0.9935)
    assert twenty["price"] == 20.01, "at $20 the offset is exactly one cent"
    hundred = limit_quote(100.0, cfg, stop=100.0 * 0.9935)
    assert hundred["price"] == 100.02 and hundred["term"] == "percent"
    assert hundred["effective_offset_cents"] == 2.0 and hundred["below_33_33"] is False
    # never at the ask itself, which is what rounding to the nearest cent used to do
    for ask in (5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 33.33):
        q = limit_quote(ask, cfg, stop=ask * 0.9935)
        assert q["price"] > ask, ask


def test_the_entry_path_refuses_a_quote_older_than_the_guard(tmp_path):
    """The strict door on the entry path itself: scoring already refuses a stale quote, and so does
    the moment of the order, through quote_for."""
    from test_monday_engine import build
    eng, cfg, symbols = build(tmp_path)
    now = at("10:00")
    last = 100.0
    eng.market.load({}, {"S001": (99.99, 100.01, now - timedelta(seconds=30))}, minute=now)
    sig = {"symbol": "S001", "ready": True, "score": 7, "ask": 100.01, "bid": 99.99,
           "rank": 1, "rel_strength": 1.0, "bar_ts": "2026-12-14T09:59:00-05:00"}
    eng._entries(now, {"S001": sig})
    assert "S001" not in eng.accounts["A"].entries, "a stale quote must not carry an entry"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "rejections.jsonl"))]
    assert any("quote_stale" in (r.get("failed") or []) for r in rows), "the refusal names the guard that fired"
    assert eng.cfg["data"]["max_quote_age_sec"] == 5


def test_the_morning_log_names_the_cheapest_names_and_the_report_counts_them(tmp_path):
    from test_monday_engine import build
    from monday import report
    eng, cfg, symbols = build(tmp_path)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "preopen.jsonl"))]
    cheap = [r for r in rows if r.get("kind") == "lowest_priced_names"]
    assert cheap and len(cheap[0]["names"]) == 10
    assert all("below_33_33" in n for n in cheap[0]["names"])
    out = report.tick_rounding([
        {"below_33_33": True, "effective_offset_bps": 10.0, "offset_fraction_of_R": 0.15, "tick_rounded": True},
        {"below_33_33": False, "effective_offset_bps": 2.0, "offset_fraction_of_R": 0.03, "tick_rounded": False}])
    assert out["below_33_33"] == 1 and out["share_pct"] == 50.0
    assert out["mean_offset_bps_below"] == 10.0 and out["mean_offset_bps_above"] == 2.0
