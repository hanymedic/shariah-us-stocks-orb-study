"""The feed gate: one startup line, and a hard refusal instead of a silent fallback.

The SIP subscription has no readable REST surface, so the socket is the only place the entitlement
is observable. These tests drive the probe with scripted frames: an IEX-only tape, a refused auth,
and a genuine SIP tape, plus the URL that selects the wrong feed.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import marketdata                                       # noqa: E402
from monday.engine import MondayEngine, run_session                 # noqa: E402


class FakeWs:
    def __init__(self, incoming):
        self.incoming = list(incoming)
        self.sent = []
        self.closed = False

    def connect(self):
        return self

    def send_text(self, text):
        self.sent.append(json.loads(text))

    def recv_text(self):
        if not self.incoming:
            raise marketdata.WsError("connection closed")
        return json.dumps(self.incoming.pop(0))

    def close(self):
        self.closed = True


AUTH_OK = [{"T": "success", "msg": "connected"}]
QUOTE_IEX = [{"T": "q", "S": "SPY", "bp": 599.99, "ap": 600.01, "bx": "V", "ax": "V",
              "t": "2026-12-14T14:30:05.5Z"}]
QUOTE_SIP = [{"T": "q", "S": "SPY", "bp": 599.99, "ap": 600.01, "bx": "Q", "ax": "P",
              "t": "2026-12-14T14:30:05.5Z"}]
AUTH_REFUSED = [{"T": "error", "code": 401, "msg": "auth failed"}]
SIP_URL = "wss://stream.data.alpaca.markets/v2/sip"
IEX_URL = "wss://stream.data.alpaca.markets/v2/iex"


def probe_with(frames, url=SIP_URL):
    return lambda key, secret, u, feed="sip": marketdata.probe_feed(
        key, secret, url, feed=feed, ws_factory=lambda _url: FakeWs(frames), timeout=1.0)


def test_an_iex_only_tape_is_refused_when_sip_was_requested(capsys):
    obs = probe_with([AUTH_OK, QUOTE_IEX])("k", "s", SIP_URL)
    assert obs["tape"] == "iex" and obs["quotes"] == 1 and obs["first_quote_ts"]
    with pytest.raises(marketdata.FeedRefused):
        marketdata.check_feed("sip", SIP_URL, obs["tape"], auth_refused=False)


def test_a_refused_auth_is_refused_rather_than_fallen_back_from(capsys):
    obs = probe_with([AUTH_REFUSED])("k", "s", SIP_URL)
    assert obs["auth_refused"] is True and "auth failed" in (obs["auth_message"] or "")
    assert obs["tape"] == "none"
    with pytest.raises(marketdata.FeedRefused):
        marketdata.check_feed("sip", SIP_URL, obs["tape"], auth_refused=True)


def test_a_sip_tape_passes_the_gate(capsys):
    obs = probe_with([AUTH_OK, QUOTE_SIP])("k", "s", SIP_URL)
    assert obs["tape"] == "sip"
    verdict = marketdata.check_feed("sip", SIP_URL, obs["tape"])
    assert verdict["ok"] is True


def test_the_url_must_select_sip_too():
    with pytest.raises(marketdata.FeedRefused):
        marketdata.check_feed("sip", IEX_URL, "sip")
    stream = marketdata.SipStream("k", "s", marketdata.LiveMarket(["SPY"]), IEX_URL,
                                  ws_factory=lambda url: FakeWs([AUTH_OK]))
    with pytest.raises(marketdata.FeedRefused):
        stream.connect()


def test_a_refused_feed_ends_the_reader_instead_of_retrying():
    """A refusal must not enter the reconnect loop: retrying would quietly downgrade the session."""
    market = marketdata.LiveMarket(["SPY"])
    calls = []
    stream = marketdata.SipStream("k", "s", market, IEX_URL,
                                  ws_factory=lambda url: calls.append(url), sleep=lambda s: None)
    with pytest.raises(marketdata.FeedRefused):
        stream.run()
    assert calls == [], "it should refuse before opening a socket"


def test_the_startup_line_names_the_feed_the_tape_the_first_quote_and_auth(capsys):
    obs = probe_with([AUTH_OK, QUOTE_SIP])("k", "s", SIP_URL)
    obs["requested_feed"] = "sip"
    line = marketdata.describe_feed(obs)
    assert "feed=sip" in line and "tape=sip" in line and "first_quote=2026-12-14T14:30:05.5Z" in line
    assert "auth_refused=False" in line


def engine_for(tmp_path):
    pool = fakes.make_pool(tmp_path, n=190, tradeable=100)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = json.load(open(os.path.join(here, "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False, "provided": {}}
    clients = {"A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")}
    return MondayEngine(str(tmp_path), cfg=cfg, clients=clients)


def test_a_live_run_refuses_and_never_reaches_the_open(tmp_path, capsys):
    eng = engine_for(tmp_path)
    res = run_session(str(tmp_path), engine=eng, probe=probe_with([AUTH_OK, QUOTE_IEX]))
    assert res["ok"] is False and "sip" in res["refused"]
    assert eng.state.get("preopen_done") in (None, False), "a refused feed must not reach pre-open"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    refused = [r for r in rows if r.get("event") == "feed_refused"]
    assert refused and refused[-1]["observation"]["tape"] == "iex"
    out = capsys.readouterr()
    assert "STARTUP feed=sip tape=iex" in out.out
    assert "REFUSED" in out.err


def test_a_verified_sip_start_is_logged_before_the_open(tmp_path, capsys):
    eng = engine_for(tmp_path)
    obs = eng.verify_feed(probe=probe_with([AUTH_OK, QUOTE_SIP]))
    assert obs["verdict"]["ok"] is True and eng.state["feed"]["tape"] == "sip"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    assert [r for r in rows if r.get("event") == "feed_verified"]
    assert "STARTUP feed=sip tape=sip" in capsys.readouterr().out
