"""The portal payload, built from the session's files and nothing else.

The portal may not open its own data connection: it reads state.json, heartbeat.json and the log
files. That is a rule, not a preference, so this module imports no client and makes no request. A
test replaces every socket entry point with a raiser and still builds the payload.
"""
import json
import os

from . import chain as chainmod
from . import shadow as shadowmod


def _rows(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            if line.strip():
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    return out


def build_payload(home, files=None, report=None):
    home = os.path.abspath(home)
    log_dir = os.path.join(home, "log")
    state = json.load(open(os.path.join(home, "state.json"))) if os.path.exists(os.path.join(home, "state.json")) else {}
    hb = json.load(open(os.path.join(home, "heartbeat.json"))) if os.path.exists(os.path.join(home, "heartbeat.json")) else {}
    if not files:
        files = state.get("log_files")
    if not files:
        cfgp = os.path.join(home, "config.json")
        files = (json.load(open(cfgp)).get("log_files") if os.path.exists(cfgp) else []) or []
    # GR-20: the engine passes the report it already computed for this cycle. Building a new Chain
    # and verifying the whole day here put L28's ~30 s pass back inside every trading cycle, through
    # the page payload, so by the afternoon the cycle overran its own minute. With no report given
    # (a standalone caller), it verifies only what it needs and says so through `verified`.
    if report is None:
        ch = chainmod.Chain(log_dir, files)
        report = ch.report(tail=True)
    rep = report
    books_log = _rows(os.path.join(log_dir, "books.jsonl"))
    paired = _rows(os.path.join(log_dir, "paired.jsonl"))
    quotes = _rows(os.path.join(log_dir, "quotes.jsonl"))
    universe_rows = _rows(os.path.join(log_dir, "universe.jsonl"))
    accounts = state.get("accounts") or {}
    book_summary = {}
    for name in sorted({r.get("book") for r in books_log if r.get("book")}):
        entries = [r for r in books_log if r.get("book") == name and r.get("kind") == "book_entry"]
        exits = [r for r in books_log if r.get("book") == name and r.get("kind") == "book_exit"]
        pnl = round(sum(float(r.get("pnl") or 0) for r in exits), 2)
        book_summary[name] = {"entries": len(entries), "exits": len(exits), "realized": pnl}
    paired_closed = [r for r in paired if r.get("kind") == "paired_result"]

    def _gross(a):
        # F8: the strategy's gross. A snapshot written before `realized_gross` existed carries only
        # the raw `realized`, which is the nearest gross it has.
        v = a.get("realized_gross")
        return v if v is not None else a.get("realized")

    def _net(a):
        # F8 (SPEC v10 §6.8): net is after commission and slippage, and the state file now writes it
        # under that meaning. An older snapshot's `realized_net` was a gross figure, so without
        # `realized_gross` beside it the net is computed from the gross and the costs instead.
        if a.get("realized_gross") is not None and a.get("realized_net") is not None:
            return round(float(a["realized_net"]), 2)
        g = _gross(a)
        if g is None:
            return None
        return round(float(g or 0) - float(a.get("costs") or 0), 2)

    payload = {
        "asof": hb.get("at") or state.get("at"),
        "minute": hb.get("minute"),
        "market": hb.get("market"),
        "data_source": hb.get("feed"),
        "accounts": {
            name: {"equity": a.get("equity"), "cash": a.get("cash"),
                   # F8: `realized` on the page is the strategy's gross, named again as
                   # `realized_gross`; `realized_net` and `net_realized` are the state file's net
                   "realized": _gross(a), "realized_gross": _gross(a),
                   # GR-22: the costs the account's closed trades carry, and the net they leave, so
                   # the page's net is the books' net and not a gross figure beside a net one
                   "costs": a.get("costs"),
                   "net_realized": _net(a),
                   # the same net under the name the page's model reads as its fallback, so a
                   # payload whose costs are a bare total publishes a net instead of a gap
                   "realized_net": _net(a),
                   "halted": a.get("halted"), "positions": a.get("positions") or [],
                   "working_orders": a.get("pending"),
                   "trades": (a.get("closed") or [])[-30:]}
            for name, a in accounts.items()},
        "divergences": [d for a in accounts.values() for d in (a.get("divergences") or [])],
        "universe": (universe_rows[-1] if universe_rows else {}),
        "books": book_summary,
        "shadow": shadowmod.summary_from_log(log_dir),
        "paired": {"closed": len(paired_closed),
                   "b_minus_a": round(sum(float(r.get("difference_b_minus_a") or 0) for r in paired_closed), 2),
                   "last": paired_closed[-1] if paired_closed else None},
        "refused_quotes": quotes[-20:],
        "system": {"heartbeat": hb, "chain": {"ok": rep["ok"], "head": rep["head"],
                                              "records": rep["total_records"],
                                              "in_head_chain": rep["records_in_head_chain"],
                                              "verified": rep.get("verified"),
                                              "error": rep["error"]},
                   "engine_fingerprint": state.get("fingerprint"),
                   "preopen_done": state.get("preopen_done"),
                   "minutes": state.get("minutes"), "missed": state.get("missed") or []},
    }
    return payload
