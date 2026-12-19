"""The SIP transport: the websocket handshake and frames, and the stream's own translation."""
import base64
import json
import os
import socket
import struct
import sys
import threading
from datetime import datetime, timedelta, timezone

from monday import marketdata


def _frame(text, opcode=0x1):
    payload = text.encode()
    n = len(payload)
    if n < 126:
        head = bytes([0x80 | opcode, n])
    else:
        head = bytes([0x80 | opcode, 126]) + struct.pack("!H", n)
    return head + payload


class OneShotServer:
    """Accepts one websocket client, answers the handshake, sends one text frame and closes."""

    def __init__(self, messages):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.messages = messages
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def _serve(self):
        conn, _ = self.sock.accept()
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        key = [l.split(b":", 1)[1].strip() for l in data.split(b"\r\n")
               if l.lower().startswith(b"sec-websocket-key")][0]
        accept = base64.b64encode(__import__("hashlib").sha1(
            key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).decode()
        conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                      "Connection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % accept).encode())
        for m in self.messages:
            conn.sendall(_frame(m))
        conn.close()


def test_the_websocket_handshake_and_a_text_frame():
    srv = OneShotServer(['[{"T":"success","msg":"connected"}]']).start()
    ws = marketdata.WsClient("ws://127.0.0.1:%d/stream" % srv.port).connect()
    assert json.loads(ws.recv_text())[0]["msg"] == "connected"
    ws.close()


def test_a_refused_upgrade_raises():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def serve():
        c, _ = srv.accept()
        c.recv(4096)
        c.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
        c.close()
    threading.Thread(target=serve, daemon=True).start()
    try:
        marketdata.WsClient("ws://127.0.0.1:%d/" % srv.getsockname()[1]).connect()
        assert False, "a refused upgrade must raise"
    except marketdata.WsError as e:
        assert "refused" in str(e)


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


def test_the_stream_authenticates_subscribes_and_feeds_the_market():
    market = marketdata.LiveMarket(["AAA", "BBB"])
    ws = FakeWs([[{"T": "success", "msg": "connected"}],
                 [{"T": "subscription", "trades": ["AAA", "BBB"], "quotes": ["AAA", "BBB"]}]])
    stream = marketdata.SipStream("key", "secret", market, "wss://example/v2/sip", ws_factory=lambda url: ws)
    stream.connect()
    assert ws.sent[0]["action"] == "auth" and ws.sent[0]["key"] == "key"
    assert ws.sent[1]["action"] == "subscribe" and ws.sent[1]["trades"] == ["AAA", "BBB"]
    stream.handle([{"T": "t", "S": "AAA", "p": 100.0, "s": 10, "t": "2026-12-14T14:30:05.123456789Z"},
                   {"T": "q", "S": "AAA", "bp": 99.99, "ap": 100.01, "t": "2026-12-14T14:30:05.5Z"}])
    assert market.bars_for("AAA") == []            # the minute is still forming
    # GR-4: the cycle seals the minute that just closed, so it passes the decision minute; the
    # 14:30 bucket is sealed by a cycle at 14:31, and by nothing earlier.
    market.seal_all(datetime(2026, 12, 14, 14, 31, tzinfo=timezone.utc))
    assert market.bars_for("AAA")[0]["c"] == 100.0
    assert market.bars_for("AAA")[0]["n"] == 1          # the trade count the bars file records
    assert market.quote["AAA"]["ask"] == 100.01


def test_a_dropped_connection_reconnects_without_losing_the_session():
    market = marketdata.LiveMarket(["AAA"])
    attempts = {"n": 0}

    def factory(url):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise marketdata.WsError("refused")
        return FakeWs([[{"T": "success", "msg": "connected"}], [{"T": "subscription"}],
                       [{"T": "t", "S": "AAA", "p": 100.0, "s": 1, "t": "2026-12-14T14:30:05Z"}]])
    slept = []
    stream = marketdata.SipStream("k", "s", market, "wss://example/v2/sip", ws_factory=factory,
                                  sleep=lambda s: slept.append(s))
    stream.run(should_stop=lambda: market.trades_seen > 0)
    assert attempts["n"] == 2 and slept and market.trades_seen == 1
    assert stream.reconnects == 1


def test_a_trading_status_message_halts_and_resumes_a_name():
    market = marketdata.LiveMarket(["AAA"])
    stream = marketdata.SipStream("k", "s", market, "wss://example/v2/sip", ws_factory=lambda url: None)
    stream.handle([{"T": "s", "S": "AAA", "sc": "H", "sm": "Trading Halt", "rc": "T12",
                    "t": "2026-12-14T15:00:00Z"}])
    assert market.is_halted("AAA") is True
    stream.handle([{"T": "s", "S": "AAA", "sc": "T", "sm": "Trading Resumption",
                    "t": "2026-12-14T15:10:00Z"}])
    assert market.is_halted("AAA") is False
