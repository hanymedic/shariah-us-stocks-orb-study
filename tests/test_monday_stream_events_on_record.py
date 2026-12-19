"""SPEC v11 §2.10, §0.F RD: the live stream's own health is written to system.jsonl.

`SipStream` reports subscribed, disconnected, auth refused, a failed quote subscription and an
unreadable frame only through its `on_event` callback, and with no callback it falls back to a no-op.
`run_session` built the stream without one, so a frame that raised lost its quote and left no record,
and `report.py`'s `connection_drops` counted `stream_disconnected` records nobody wrote.

On 15 Dec 2026 the line was added by hand on the box (engine.py, `on_event=` in the SipStream call);
the next deploy of the repository tree would have removed it. These tests pin it in the repository.
"""
import inspect
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
import test_monday_scripted_day as sd                              # noqa: E402

from monday import engine as engine_module                         # noqa: E402
from monday.engine import MondayEngine                             # noqa: E402


def _engine(tmp_path):
    home = str(tmp_path)
    cfg = sd.home_config(tmp_path)
    now = [sd.at("09:31", 5)]
    fakes.clear_day(home, sd.DAY)
    engine = MondayEngine(home, cfg=cfg, clients=sd.brokers(), clock=lambda: now[0])
    engine.attach_accounts()
    engine.preopen(now[0])
    engine.market = engine.live_market()
    return engine


def _system(engine, prefix="stream_"):
    path = os.path.join(engine.chain.log_dir, "system.jsonl")
    out = []
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    if str(r.get("event", "")).startswith(prefix):
                        out.append(r)
    return out


def test_run_session_builds_the_stream_with_the_sink():
    src = inspect.getsource(engine_module.run_session)
    assert "build_stream(engine)" in src, "run_session builds its stream some other way"
    assert "on_event=stream_event_sink(engine)" in inspect.getsource(engine_module.build_stream)


def test_an_unreadable_frame_lands_in_system_jsonl(tmp_path):
    engine = _engine(tmp_path)
    stream = engine_module.build_stream(engine)
    # a trade frame with a price that is not a number: SipStream catches it and reports it
    stream.handle([{"T": "t", "S": sd.NAMES[0], "p": "not-a-price", "s": 1, "t": "2026-12-15T14:31:05Z"}])
    rows = _system(engine)
    assert [r["event"] for r in rows] == ["stream_message_error"], rows
    assert rows[0]["count"] == 1 and "not-a-price" in rows[0]["msg"] and rows[0]["error"]
    assert rows[0]["at"] == engine_module.stamp(engine.clock())
    # and the chain still verifies with the stream's records in it
    assert engine.chain.verify(strict=False)[0], engine.chain.last_error


def test_disconnects_and_subscriptions_are_recorded_and_counted_by_the_report(tmp_path):
    engine = _engine(tmp_path)
    stream = engine_module.build_stream(engine)
    stream.on_event("stream_subscribed", {"ack": [{"T": "subscription"}], "symbols": 191, "quotes": 0})
    stream.on_event("stream_disconnected", {"error": "socket closed", "reconnects": 1})
    stream.on_event("stream_disconnected", {"error": "socket closed", "reconnects": 2})
    events = [r["event"] for r in _system(engine)]
    assert events == ["stream_subscribed", "stream_disconnected", "stream_disconnected"]
    assert _system(engine)[2]["reconnects"] == 2
    # report.py's reliability block reads these same records
    drops = len([r for r in _system(engine) if r["event"] == "stream_disconnected"])
    assert drops == 2


def test_a_flood_of_frame_errors_is_summarised_not_written_per_frame(tmp_path):
    engine = _engine(tmp_path)
    sink = engine_module.stream_event_sink(engine)
    total = engine_module.STREAM_ERRORS_IN_FULL + 2 * engine_module.STREAM_ERRORS_EVERY + 5
    for i in range(total):
        sink("stream_message_error", {"msg": {"T": "q", "i": i, "pad": "x" * 2000}, "error": "boom"})
    rows = _system(engine)
    counts = [r["count"] for r in rows]
    full = list(range(1, engine_module.STREAM_ERRORS_IN_FULL + 1))
    assert counts == full + [engine_module.STREAM_ERRORS_EVERY, 2 * engine_module.STREAM_ERRORS_EVERY]
    assert all(len(r["msg"]) <= engine_module.STREAM_MSG_CHARS for r in rows)


def test_the_sink_never_raises_into_the_stream_thread(tmp_path):
    engine = _engine(tmp_path)
    sink = engine_module.stream_event_sink(engine)

    def broken(name, rec):
        raise OSError("disk full")

    engine.chain.append = broken
    # SipStream calls on_event from inside its own except blocks; a raise here would turn a bad
    # frame into a reconnect, or end the thread from the disconnect branch
    sink("stream_disconnected", {"error": "x", "reconnects": 1})
    sink("stream_message_error", {"msg": "y", "error": "z"})
    sink("stream_subscribed", None)
