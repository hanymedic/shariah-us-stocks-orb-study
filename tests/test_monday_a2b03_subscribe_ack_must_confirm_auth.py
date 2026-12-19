"""A2B-03: the subscribe acknowledgement must confirm authentication.

`SipStream.connect` sent the auth frame, read the greeting, and required it to be `success/connected`.
It then sent the subscribe frame and read the ack - and never looked at it. If the server answered the
subscribe with an error frame (an auth rejection arriving after the greeting, a refused subscription),
`connect` returned the stream itself with `auth_refused` False, so the caller had a connected object
that would never deliver a quote and no flag saying why.

The refusal is the point of the gate: a feed that cannot be confirmed must end the process, not run the
session on a socket that is silent.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import marketdata                                     # noqa: E402

SIP_URL = "wss://stream.data.alpaca.markets/v2/sip"
AUTH_OK = [{"T": "success", "msg": "connected"}]
AUTH_REFUSED = [{"T": "error", "code": 401, "msg": "auth failed"}]


class FakeWs:
    def __init__(self, incoming):
        self.incoming = list(incoming)
        self.sent = []

    def connect(self):
        return self

    def send_text(self, text):
        self.sent.append(json.loads(text))

    def recv_text(self):
        if not self.incoming:
            raise marketdata.WsError("connection closed")
        return json.dumps(self.incoming.pop(0))

    def close(self):
        return None


def _stream(incoming):
    market = marketdata.LiveMarket(["SPY"])
    market.quote_interest = set()
    return marketdata.SipStream("k", "s", market, SIP_URL,
                                ws_factory=lambda url: FakeWs(incoming))


def test_an_error_frame_after_the_greeting_is_a_refusal():
    stream = _stream([AUTH_OK, AUTH_REFUSED])
    with pytest.raises(marketdata.FeedRefused):
        stream.connect()
    assert stream.auth_refused is True, "a rejected subscription left auth_refused False"
    assert "auth" in (stream.auth_message or "").lower(), stream.auth_message


def test_a_confirmed_subscription_connects():
    stream = _stream([AUTH_OK, []])
    assert stream.connect() is stream
    assert stream.auth_refused is False
    # the frames it sent: auth first, then the subscription for the pool
    assert stream.ws.sent[0]["action"] == "auth"
    assert stream.ws.sent[1]["action"] == "subscribe"
