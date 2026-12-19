#!/usr/bin/env python3
"""The Monday engine: one process, one SIP connection, 190 names, two accounts, eight books.

One minute closes -> one decision cycle. No polling loop, no five-minute wake model. It is one
session, not a daemon (GR-7): the process runs under systemd with Restart=on-failure, because it
ends at the confirmation and a clean exit is success. The close and the confirmation run inside this
process at the session's own flat_by and confirm_by, before it returns - not on their own timers.

What a cycle does, in order:
  1  asset check       /v2/assets for the whole universe: tradable, active, not halted
  2  reconcile         both accounts: read every working order, never assume a fill
  3  daily stop        per account, at 98,000, independent of the other
  4  signals           all 190 names, seven conditions on the last completed candle
  5  exits             B's runner (EMA9/VWAP), the 15:50 flatten, the daily stop
  6  shadow book       ranks 101-190, recorded live, never ordered (monday/shadow.py)
  7  entries           top 100 only: slots, cooldown, deployment, assets, quote validity
  8  books             V0-V6, each a whole virtual account, same signals, same minute
  9  paired ledger     both exit rules on the same entry, minute by minute
 10  mark and portal   files only; the portal never opens its own data connection

Everything written goes through one hash chain (monday/chain.py) covering every log file.
"""
import hashlib
import json
import math
import os
import sys
import time
import time as _time
import traceback
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone(timedelta(hours=-5))

HERE = os.path.dirname(os.path.abspath(__file__))
# This module used to prepend its own directory to `sys.path` so it could say `import shadow`. Both
# halves of that were a defect in one process: the insert is permanent, so from then on every bare
# import in the process resolves against `monday/` first - and `monday/replay/` is a package named
# `replay`, so the legacy harness's `import replay` in tests/test_harness_and_hygiene.py got the wrong
# module and 23 of its 55 scenarios failed with "module 'replay' has no attribute 'run_case'", purely
# because test_monday_engine.py had run earlier in the same process. A relative import needs neither.
from . import shadow as shadowbook               # noqa: E402  the reference shadow book, unchanged
from . import marketdata, signals, universe, books, ledger, portal, watchdog, entrywatch  # noqa: E402
from . import accounts as accounts_mod                                        # noqa: E402
from . import archive                                                        # noqa: E402
from .accounts import Account, AlpacaClient, entry_levels, limit_price       # noqa: E402
from .chain import Chain                                                     # noqa: E402

DEFAULT_CONFIG = os.path.join(HERE, "config.json")
MODULE_PATHS = ("chain.py", "marketdata.py", "signals.py", "universe.py", "accounts.py",
                "books.py", "ledger.py", "engine.py", "shadow.py", "watchdog.py", "portal.py")

# His rule 2, 2026-12-12: a candle exit whose quote is defective waits this many candles, or until
# 15:50, whichever comes first; then it sells at market and the exit is classified quote_defect.
# Halted minutes do not count toward it (his rule 4).
QUOTE_DEFECT_MAX_CANDLES = 3
# how many times one name may ask for its first-quote REST snapshot before it is left alone for the
# session: three, the same bound the empty-minute rule uses, so a symbol the data provider has nothing
# for costs three calls a day and not one a minute
QUOTE_SNAPSHOT_ATTEMPTS = 3


def load_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _problem_name(p):
    """A confirmation problem's name, taken from the record itself.

    A2B-51: the first problem on the commonest bad day - a position still held at 15:52 - carries no
    `class` and no `error`, only the positions, so the page read "did not verify flat: unspecified" on
    the most ordinary failure there is. The name comes from whichever key the record does carry, and a
    problem that names nothing says what it does carry rather than a word that says nothing.
    """
    if not isinstance(p, dict):
        return "an unreadable problem row"
    for key in ("class", "error"):
        if p.get(key):
            return str(p[key])
    where = (" in %s" % p["account"]) if p.get("account") else ""
    for key, name in (("positions", "positions_still_held"),
                      ("pending", "unresolved_ledger_orders"),
                      ("broker_orders", "unresolved_broker_orders")):
        items = p.get(key)
        if items:
            named = [str(x.get("symbol") if isinstance(x, dict) else x) for x in list(items)[:5]]
            return "%s%s (%s)" % (name, where, ", ".join(named))
    keys = ", ".join(sorted(k for k in p if k != "account")) or "no fields"
    return "a problem the record does not name%s (%s)" % (where, keys)


def now_et():
    return datetime.now(timezone.utc).astimezone(ET)


def stamp(dt=None):
    return (dt or now_et()).strftime("%Y-%m-%d %H:%M:%S ET")


def fingerprint(paths=None):
    """One hash over the engine's own source, for the code-freeze record and the portal."""
    h = hashlib.sha256()
    for name in (paths or MODULE_PATHS):
        p = name if os.path.isabs(name) else os.path.join(HERE, name)
        try:
            h.update(open(p, "rb").read())
        except Exception:
            h.update(b"missing")
    return h.hexdigest()


class OpeningEquityUnavailable(RuntimeError):
    """The pre-open could not read an account's equity, so the day's stop has no real floor."""


class AssetsUnavailable(RuntimeError):
    """The pre-open could not read the tradable/active map, so the session must not start."""


READINESS_MARKER = "paper_check_%s.json"


HALT_FILE = "HALT_ENTRIES"


def halt_reason(home):
    """The text of the entry-halt file when it exists, else None (HALT-1).

    The file's presence is the switch; what it says is only the record of why. An empty or
    unreadable file still halts, because a switch that someone set must not be ignored for its
    contents.
    """
    path = os.path.join(home, HALT_FILE)
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            return f.read(500).strip() or "no reason given"
    except OSError:
        return "the halt file exists and could not be read"


def readiness_marker_path(home, day):
    """Where the day's paper-account check writes its pass: `$PT_HOME/paper_check_<YYYY-MM-DD>.json`."""
    return os.path.join(os.path.abspath(home), READINESS_MARKER % str(day))


def read_readiness(home, day):
    """(ok, reason, marker) for the session's readiness gate. Fails CLOSED on every bad input.

    The gate exists because the entry path had no precondition at all: a bracket buy went through
    with no paper-account check for that date, and the check was a script nothing ran, writing a
    result nothing read. The refusal is the point, so every way the marker can be wrong is a refusal
    with its own reason - absent, unreadable, another day's, `pass` not true.

    `tree_hash` is recorded, never refused on. The check and the engine do not yet share a recipe for
    computing it, and refusing a correct pass because two different recipes disagree is a guard
    satisfied by its own failure: the session would silently not run, which is the shape this whole
    night has been about. It is carried in the refusal record and in `state.json` for the audit.
    """
    path = readiness_marker_path(home, day)
    if not os.path.exists(path):
        return False, "paper_check_missing", None
    try:
        with open(path) as f:
            doc = json.load(f)
    except Exception as e:                       # noqa: BLE001 - unreadable is a refusal, not a pass
        return False, "paper_check_unreadable: %s" % e, None
    if not isinstance(doc, dict):
        return False, "paper_check_unreadable: not a JSON object", None
    if str(doc.get("date") or "") != str(day):
        return False, "paper_check_wrong_date: %r is not %s" % (doc.get("date"), day), doc
    if doc.get("pass") is not True:
        return False, "paper_check_not_passed: pass=%r" % (doc.get("pass"),), doc
    return True, "ok", doc


# GR-24: the four sections this engine cannot run without. The earlier engine's config.json has
# none of them - its keys are flat (watchlist, data_feed, flat_by) - and loading it here attached no
# accounts, built no books and ran a session with zero accounts, without an error, which is the
# worst shape a misconfiguration can take on a morning the market is open.
REQUIRED_CONFIG_SECTIONS = ("accounts", "session", "rules", "execution")


class ConfigRefused(ValueError):
    """A config this engine will not run with, named before anything is started."""


def check_config(cfg, where="config.json"):
    """Refuse a config that is not this engine's, by name, before a session is built on it."""
    cfg = cfg or {}
    missing = [k for k in REQUIRED_CONFIG_SECTIONS if not isinstance(cfg.get(k), dict) or not cfg.get(k)]
    if missing:
        raise ConfigRefused(
            "%s has no %s: it is not this engine's config. MondayEngine reads accounts, session, "
            "rules and execution, and the earlier engine's config.json has none of them, so it "
            "would run a session with no accounts and no rules. Use monday/config.json."
            % (where, ", ".join(missing)))
    return cfg


class MondayEngine:
    def __init__(self, home, cfg=None, chain=None, market=None, clients=None, clock=None,
                 sleep=time.sleep, log_dir=None):
        self.home = os.path.abspath(home)
        os.makedirs(self.home, exist_ok=True)
        cfg_path = os.path.join(self.home, "config.json")
        self.cfg = check_config(
            cfg or load_json(cfg_path, load_json(DEFAULT_CONFIG, {})),
            where=cfg_path if (cfg is None and os.path.exists(cfg_path)) else "the config passed to MondayEngine")
        if not os.path.exists(cfg_path):
            save_json(cfg_path, self.cfg)      # the session directory carries the parameters it ran with
        self.clock = clock or now_et
        self.sleep = sleep
        self.log_dir = log_dir or os.path.join(self.home, "log")
        os.makedirs(self.log_dir, exist_ok=True)
        self.chain = chain or Chain(self.log_dir, self.cfg.get("log_files") or [])
        self.market = market
        if self.market is not None and getattr(self.market, "on_bar", None) is None:
            self.market.on_bar = self.record_bar
        self.clients = clients or {}
        self.accounts = {}
        self.books = books.BookSet(self._flat_cfg(), self.chain.append)
        self.missed = books.MissedBook(self._flat_cfg(), self.chain.append)
        self.watcher = entrywatch.EntryWatcher(self._flat_cfg(), self.chain.append)
        self.ledger = ledger.PairedLedger(self.cfg, self.chain, self.chain.append, self.clock)
        self.state = {"session_date": None, "preopen_done": False, "universe": None,
                      "shadow_book": [], "shadow_book_closed": [], "vol_base": {},
                      "fingerprint": None, "minutes": 0, "missed": []}
        self.ranks = {}
        self.tradeable = []
        self.shadow_names = []
        self.prior_bars = {}
        self.assets = {}
        self.assets_at = None
        self.premarket = {}
        self.prev_close = {}
        self.shadow = None
        self.last_cycle = None
        self._ratios = {}
        self._inplay_top = None
        # the names that have had their one REST snapshot this session (SPEC v06 §10), and how many
        # times each name has asked for one without an answer
        self.quote_staged = set()
        self.quote_stage_attempts = {}

    # ---------------------------------------------------------------- setup
    def _flat_cfg(self):
        flat = {}
        flat.update(self.cfg.get("rules") or {})
        flat.update(self.cfg.get("data") or {})
        flat.update(self.cfg.get("execution") or {})
        flat.update(self.cfg.get("session") or {})
        flat["books"] = self.cfg.get("books") or {}
        flat["inplay"] = self.cfg.get("inplay") or {}
        return flat

    def attach_accounts(self, clients=None):
        clients = clients or self.clients
        for name, spec in (self.cfg.get("accounts") or {}).items():
            client = clients.get(name)
            if client is None:
                creds = load_json(os.path.join(self.home, spec.get("creds", "creds_%s.json" % name)), {})
                client = AlpacaClient(creds.get("key_id") or creds.get("username", ""),
                                      creds.get("secret") or creds.get("password", ""))
            self.accounts[name] = Account(name, client, self._flat_cfg(), self.chain, self.chain.append,
                                          clock=self.clock, sleep=self.sleep)
            self.accounts[name].market = self.market

    def load_state(self, today):
        path = os.path.join(self.home, "state.json")
        st = load_json(path, {}) or {}
        if st.get("session_date") != today:
            return False
        self.state = st
        if not self.state.get("vol_base"):
            provided = ((self.cfg.get("vol_baseline") or {}).get("provided") or {})
            if provided:
                self.state["vol_base"] = provided
        for name, acc_state in (st.get("accounts") or {}).items():
            acc = self.accounts.get(name)
            if not acc:
                continue
            acc.entries = _halves_as_ints(acc_state.get("entries") or {})
            acc.pending = acc_state.get("pending") or []
            acc.blocked = acc_state.get("blocked") or {}
            acc.stopped = acc_state.get("stopped") or []
            acc.halted = bool(acc_state.get("halted"))
            acc.realized = float(acc_state.get("realized") or 0)
            # RS: the readiness check's P&L stays out of the strategy's figures across a restart
            acc.realized_readiness = float(acc_state.get("realized_readiness_check") or 0)
            acc.__dict__["_readiness_symbols"] = set(acc_state.get("readiness_symbols") or ())
            acc.closed = acc_state.get("closed") or []
            # GR-10
            acc.exit_legs = acc_state.get("exit_legs") or []
            acc._leg_recorded = set(acc_state.get("leg_recorded") or ())
            acc.__dict__["_recorded_orders"] = set(acc_state.get("recorded_orders") or ())
            # GR-11
            acc.opening_equity = acc_state.get("opening_equity")
            acc.daily_stop_level = acc_state.get("daily_stop_level")
        for name, bs in (st.get("books") or {}).items():
            book = self.books.books.get(name)
            if book:
                book.positions = bs.get("positions") or {}
                # SPEC v09 §8.2: a sent virtual order holds cash that `cash` no longer counts, so it is
                # restored with it; its window is read at the next cycle like any other
                book.pending = bs.get("pending") or {}
                book.closed = bs.get("closed") or []
                book.cooldown = bs.get("cooldown") or {}
                book.stopped = bs.get("stopped") or []
                book.cash = float(bs.get("cash") or book.cash)
                book.realized = float(bs.get("realized") or 0)
                book.equity = float(bs.get("equity") or book.equity)
                # GR-11: the book's own floor and its halted state survive a restart
                if bs.get("open_equity") is not None:
                    book.open_equity = float(bs["open_equity"])
                if bs.get("day_stop_level") is not None:
                    book.day_stop_level = float(bs["day_stop_level"])
                book.halted_for_day = bool(bs.get("halted_for_day"))
        self.ledger.open = st.get("ledger_open") or {}
        self.ranks = st.get("ranks") or {}
        self.tradeable = st.get("tradeable") or []
        self.shadow_names = st.get("shadow_names") or []
        self.premarket = st.get("premarket") or {}
        self.prev_close = st.get("prev_close") or {}
        return True

    def _account_costs(self, acc):
        """What this account's closed trades cost, from the books' one cost model.

        GR-22: the page showed no costs because nothing computed them. The broker's fills carry no
        commission line in our logs, and a paper fill is not free in the model the books and the
        replay use, so the same two lines are charged here through `books.net_of_costs` rather than
        through a second copy of the arithmetic.
        """
        cfg = self._flat_cfg()
        total = 0.0
        for r in (acc.closed or []):
            if r.get("readiness_check"):
                # EA-16 / F8: the readiness check's trade is outside the strategy's gross, so its
                # costs are outside the strategy's net too
                continue
            qty = float(r.get("qty") or 0)
            if not qty:
                continue
            gross = float(r.get("pnl") or 0)
            exits = [{"px": float(r.get("exit") or 0), "qty": qty}]
            net = books.net_of_costs(gross, float(r.get("entry") or 0), exits, qty, cfg)
            total += gross - net
        return round(total, 2)

    def save_state(self, now=None):
        if getattr(self, "state_write_ok", True) is False:
            # EA-7: a timer process that could not load the session's state must not write its own
            # empty one over it. `close`/`confirm` are run by their own units (deadline.py spawns
            # exactly this command), and a fresh process that saved `session_date: None` made the
            # backstop's `session_had` say no pre-open happened - a failed flatten became a silent one.
            return None
        for name, acc in self.accounts.items():
            # F8 (SPEC v10 §6.8): one meaning per key. `realized_gross` is the strategy's P&L before
            # costs (EA-16's readiness trade taken out), `costs` the §6.8 lines on both sides of the
            # strategy's closed trades, and `realized_net` what is left after them - the meaning the
            # payload always gave the key. `realized` stays the account's raw running total, which is
            # what `load_state` restores.
            gross = round(float(acc.state()["realized"]), 2)
            costs = self._account_costs(acc)
            self.state.setdefault("accounts", {})[name] = {
                "entries": acc.entries, "pending": acc.pending, "blocked": acc.blocked,
                "stopped": acc.stopped, "halted": acc.halted, "realized": acc.realized,
                # A2B-42: every close, not the last fifty. The report counted this list and published
                # `realized`, which is the full running total, so on a day with more than fifty closes
                # the trade count and the exit sum stopped reconciling to the dollars beside them
                # (51 one-dollar closes gave realized 51, count 50, exit sum 50). `closed_count` and
                # `realized_gross` are what the report reconciles: the gross figure keeps EA-16's
                # readiness-check trade out of the strategy's numbers, exactly as `state()` does.
                "closed": acc.closed,
                "closed_count": len(acc.closed),
                "realized_gross": gross,
                "realized_net": round(gross - costs, 2),
                # GR-22: the page reads this dict and carried `equity: null`, `positions: []` and no
                # costs, so it showed equity and net as missing and zero open positions all day
                # while the engine held both accounts. The broker's own figures go here, and the
                # costs come from the closed trades above.
                "equity": round(float(acc.equity), 2), "cash": round(float(acc.cash), 2),
                "positions": acc.positions,
                "costs": costs,
                # GR-10: the legs a filled position is protected by, and the record of what has
                # already been read and recorded. Without them a restart lost every live stop and
                # target: a stop that filled at the broker was never recorded, so there was no trade
                # row, no cooldown and no stop ban, and the name could be bought again straight after
                # its stop. B's halves were saved with integer keys that JSON writes back as strings.
                "exit_legs": acc.exit_legs,
                "leg_recorded": sorted(acc._leg_recorded),
                # RS: the readiness check's own P&L and the symbols it still holds. `realized` above
                # includes the check's trade; without these a restart restored it with the check's
                # P&L at zero and counted the check trade in the strategy's figures again.
                "realized_readiness_check": round(float(getattr(acc, "realized_readiness", 0.0)), 2),
                "readiness_symbols": sorted(acc.__dict__.get("_readiness_symbols") or ()),
                "recorded_orders": sorted(getattr(acc, "_recorded_orders", None) or ()),
                # GR-11: the day's floor is fixed at the open and is not re-derived. Restored from
                # the equity at the moment of the restart, an account down 1.5% would stop at about
                # 3.5% below the open.
                "opening_equity": getattr(acc, "opening_equity", None),
                "daily_stop_level": getattr(acc, "daily_stop_level", None),
                # A2B-43: the divergence record, which `_entries` appends in memory when A takes a trade
                # B could not. The report and the portal both read it from here and fell back to zero,
                # so a day on which the two accounts took different entries published as a day they
                # agreed - the one thing the comparison exists to show.
                "divergences": acc.divergences[-20:]}
        self.state["books"] = {name: {"positions": b.positions, "pending": b.pending,
                                      "closed": b.closed[-100:],
                                      "cooldown": b.cooldown, "stopped": b.stopped,
                                      "cash": b.cash, "realized": b.realized, "equity": b.equity,
                                      # GR-11: a book that had hit its own stop traded again after a
                                      # restart, because only its equity was saved
                                      "open_equity": b.open_equity, "day_stop_level": b.day_stop_level,
                                      "halted_for_day": b.halted_for_day}
                               for name, b in self.books.books.items()}
        self.state["ledger_open"] = self.ledger.open
        self.state["ranks"] = self.ranks
        self.state["tradeable"] = self.tradeable
        self.state["shadow_names"] = self.shadow_names
        self.state["premarket"] = self.premarket
        self.state["prev_close"] = self.prev_close
        self.state["at"] = stamp(now or self.clock())
        save_json(os.path.join(self.home, "state.json"), self.state)

    def record_bar(self, sym, bar):
        """One row per closed candle, chained like every other log file.

        This is what makes an exit rule measurable after the session: the engine's own decisions are
        only half the evidence, the other half is the candles it decided on. 190 names x 390 minutes
        is 74,100 rows a session, about 11 MB of JSONL.
        """
        self.chain.append("bars.jsonl", {"kind": "bar", "symbol": sym, "t": bar.get("t"),
                                         "o": bar.get("o"), "h": bar.get("h"), "l": bar.get("l"),
                                         "c": bar.get("c"), "v": bar.get("v"), "n": bar.get("n", 0)})

    # ---------------------------------------------------------------- pre-open
    def _refusal_day(self, now=None):
        """The ET trading date a refusal belongs to: the day the calendar judged, not the write clock.

        A refusal is written by a process that can be a minute into the day and a UTC clock that is
        already on the next one, and state.json is loaded forward across days, so a bare reason cannot
        say which day it is about. The day comes from, in order: the instant the refusal was judged at,
        the session date this pre-open already locked, the clock in ET.
        """
        if now is not None:
            try:
                return now.astimezone(ET).strftime("%Y-%m-%d")
            except Exception:                          # noqa: BLE001 - a naive or odd clock still dates
                return str(now)[:10]
        day = (self.state or {}).get("session_date") if isinstance(self.state, dict) else None
        if day:
            return str(day)[:10]
        try:
            return self.clock().astimezone(ET).strftime("%Y-%m-%d")
        except Exception:                              # noqa: BLE001
            return str(self.clock())[:10]

    def _mark_refused(self, why, now=None):
        """A2B-06b: set the reason AND the day it was judged for, in one place, always together.

        The watchdog has to judge OFF only when the reason is non-empty and its day is today in ET; a
        wrong OFF hides a dead engine all session. One function writes both keys so there is no state
        where one exists without the other, and the only assignment to either is in here.
        """
        self.state["session_refused"] = why
        self.state["session_refused_day"] = self._refusal_day(now)
        return why

    def _clear_previous_refusal(self, now):
        """A2B-06: a new pre-open attempt starts by clearing the last refusal, and says what it cleared.

        The clear is recorded rather than dropped: a refusal that was cleared is a fact about the day,
        and the next reader should be able to see that the session recovered rather than guess it.
        """
        state = self.state if isinstance(self.state, dict) else {}
        prior = state.get("session_refused")
        if not prior:
            return None
        state.pop("session_refused", None)
        # the day goes with the reason it dates: a cleared refusal must not leave a date behind for a
        # reader to pair with the next one
        was_day = state.pop("session_refused_day", None)
        state["refusal_cleared"] = {"at": stamp(now), "was": prior, "day": was_day}
        self.chain.append("system.jsonl", {"event": "session_refusal_cleared", "at": stamp(now),
                                           "was": prior,
                                           "rule": "a refusal belongs to the attempt that produced it; a "
                                                   "successful retry must not leave it in state for the "
                                                   "outer watchdog to read as this session's verdict"})
        return prior

    def preopen(self, now=None, provided=None):
        """Everything that must be true before 09:25: universe locked and hashed, books declared,
        volume baseline built, pre-open measurement logged, assets snapshot taken, fingerprint
        recorded. Idempotent: a restart does not relock the universe or redeclare the books."""
        now = now or self.clock()
        today = now.strftime("%Y-%m-%d")
        if not self.load_state(today):
            self.state = {"session_date": today, "preopen_done": False, "universe": None,
                          "shadow_book": [], "shadow_book_closed": [], "vol_base": {},
                          "fingerprint": None, "minutes": 0, "missed": [], "accounts": {}}
            self._ratios = {}
            self._inplay_top = None
            save_json(os.path.join(self.log_dir, "curve.json"), [])
            previous = load_json(os.path.join(self.home, "previous_head.json"), {}).get("head")
            if previous:
                self.chain.start_session(previous, at=stamp(now), previous_session=previous)
                self.chain.append("system.jsonl", {"event": "session_link", "carry": previous,
                                                   "session_date": today})
        # A2B-06: a refusal describes the ATTEMPT, not the day. Nothing used to clear
        # `session_refused`, so a retry that pre-opened successfully left the old reason in state.json
        # beside `preopen_done: true`, and the outer watchdog - which reads whether the key exists -
        # reported the session OFF and stopped judging the service. Cleared after the state is loaded
        # (the loaded copy is where the old reason lives) and before this attempt does its work, so a
        # failure writes its own reason rather than inheriting yesterday's.
        self._clear_previous_refusal(now)
        if self.state.get("preopen_done"):
            return self.state["universe"]
        # the day's session hours first: everything that follows assumes the session exists and has
        # a close. A failed calendar read refuses the session rather than guessing 15:50.
        provided_hours = (provided or {}).get("session_hours")
        try:
            if provided_hours:
                hours = dict(provided_hours)
                self.chain.append("system.jsonl", dict(hours, event="session_hours", at=stamp(now),
                                                       source=hours.get("source", "provided")))
            else:
                hours = marketdata.session_hours(self._data_client(), today, log=self.chain.append)
        except marketdata.SessionHoursUnavailable as e:
            self.chain.append("system.jsonl", {"event": "preopen_failed_calendar", "at": stamp(now),
                                               "day": today, "error": str(e),
                                               "alert": True,
                                               "rule": "a failed calendar read refuses the session: a "
                                                       "missed session is recoverable, a position held "
                                                       "overnight is not"})
            self._mark_refused(str(e), now)
            self.state["preopen_done"] = False
            save_json(os.path.join(self.log_dir, "state.json"), self.state)
            raise
        # GR-1 note: this runs only when the pre-open has not already run for the day. A state file
        # written before GR-1 by a process that has since been replaced therefore keeps its old flat
        # time for the rest of that session - in-place upgrade only, and it self-heals at the next
        # pre-open. Nothing in a session re-reads the calendar to correct it.
        self.state["session_hours"] = hours
        self.state["flat_by"] = hours["flat_by"]
        self.state["confirm_by"] = hours["confirm_by"]
        cfg_u = self.cfg.get("universe") or {}
        pool_path = cfg_u.get("pool_csv")
        if pool_path and not os.path.isabs(pool_path):
            pool_path = os.path.join(os.path.dirname(HERE), pool_path)
        pool = (provided or {}).get("pool") or universe.load_pool(pool_path)
        client = self._data_client()
        provided = provided or {}
        if provided.get("traded_value") is not None:
            traded, symbols_read = provided["traded_value"], len(provided["traded_value"])
        else:
            # RK (§3.1, §11.1): the ranking is computed from the regular-hours minutes of the 20
            # sessions before today, by the replay's own per-session sum, so live and replay rank the
            # same tape the same way. Daily bars were used before: they may carry extended-hours
            # prints, and their last row at 09:20 was today's pre-market.
            tickers = [p["ticker"] for p in pool]
            spec_vb = self.cfg.get("vol_baseline") or {}
            try:
                minute_rows, closes = self._ranking_minutes(client, tickers, now, spec_vb)
            except marketdata.BaselineUnavailable:
                self.chain.append("system.jsonl", {"event": "universe_ranking_failed", "day": today,
                                                   "alert": True,
                                                   "error": self.state.get("vol_baseline_refused"),
                                                   "rule": "the ranking and the volume baseline read "
                                                           "the same prior-session minutes; a read "
                                                           "that fails refuses the session"})
                self.state["preopen_done"] = False
                save_json(os.path.join(self.log_dir, "state.json"), self.state)
                raise
            traded = signals.ranking_traded_value(
                minute_rows, closes.keys(), today, int(cfg_u.get("liquidity_lookback_sessions", 20)))
            symbols_read = len([t for t in tickers if minute_rows.get(t)])
        lock_cfg = dict(cfg_u, rank_on=cfg_u.get("rank_on", "sip"))
        if (provided or {}).get("pool_size"):
            lock_cfg["pool_size"] = int(provided["pool_size"])
            lock_cfg["tradeable_count"] = int(provided.get("tradeable_count") or min(100, lock_cfg["pool_size"]))
        locked = universe.lock(self.chain, pool, traded, at=stamp(now), cfg=lock_cfg)
        self.ranks = locked["ranks"]
        self.tradeable = locked["tradeable"]
        self.shadow_names = locked["shadow"]
        self.state["universe"] = {"record": locked["record"], "tradeable": self.tradeable,
                                  "shadow": self.shadow_names, "ranks": self.ranks}
        # the pool's quotes are asked for at the lock, not at the first cycle: the 09:30 cycle is a
        # decision, and a quote requested at that moment is one the decision cannot use. With the
        # socket not yet up this only records the interest; the stream subscribes it on connect.
        if self.market is not None and hasattr(self.market, "want_quotes"):
            try:
                q_add, q_drop = self.market.want_quotes(sorted(set(self.tradeable)), now=now)
                self.chain.append("system.jsonl", {
                    "event": "quote_interest_at_lock", "at": stamp(now),
                    "add": q_add, "drop": q_drop,
                    "interested": len(self.market.quote_interest),
                    "rule": "the tradable pool is subscribed for quotes at the universe lock, because "
                            "condition 1 cannot be judged without an ask"})
            except Exception as exc:      # a subscription is not worth a session
                self.chain.append("system.jsonl", {
                    "event": "quote_interest_at_lock_failed", "at": stamp(now),
                    "error": "%s: %s" % (type(exc).__name__, exc), "alert": True})
        if provided.get("vol_base") is not None:
            self.state["vol_base"] = provided["vol_base"]
            self.state["open5_history"] = provided.get("open5_history") or {}
            cal = provided.get("atr_calibration") or {}
            self.state["atr_calibration"] = cal
            self.apply_atr_calibration(cal, why="pre-open")
        else:
            try:
                self._build_vol_baseline(now)
            except marketdata.BaselineUnavailable:
                save_json(os.path.join(self.log_dir, "state.json"), self.state)
                raise
        self.books.declare(at=stamp(now))
        self.missed.declare(at=stamp(now))
        self.state["fingerprint"] = fingerprint()
        self.chain.append("system.jsonl", {"event": "engine_fingerprint", "fingerprint": self.state["fingerprint"],
                                           "python": sys.version.split()[0], "feed": (self.cfg.get("data") or {}).get("feed"),
                                           "symbols": len(pool), "symbols_read": symbols_read})
        # pre-open measurement: logging only, never an entry rule
        for sym in self.tradeable + self.shadow_names:
            snap = self.market.snapshot(sym) if self.market else {}
            rec = signals.preopen_record(sym, snap.get("prev_close"), snap.get("open"),
                                         (self.market.premarket.get(sym, 0.0) if self.market else 0.0),
                                         (self.cfg.get("premarket_avg") or {}).get(sym),
                                         earnings=(self.cfg.get("earnings_today") or {}).get(sym))
            self.premarket[sym] = rec
            self.chain.append("preopen.jsonl", dict(rec, kind="preopen_measurement"))
        cheapest = sorted(((sym, (self.premarket.get(sym) or {}).get("prev_close"))
                           for sym in self.tradeable + self.shadow_names),
                          key=lambda kv: (kv[1] is None, kv[1] or 0))[:10]
        self.chain.append("preopen.jsonl", {
            "kind": "lowest_priced_names", "at": stamp(now), "n": len(cheapest),
            "below_33_33": sum(1 for _s, px in cheapest if px and px < 33.33),
            "names": [{"symbol": s, "prev_close": px, "below_33_33": bool(px and px < 33.33)}
                      for s, px in cheapest],
            "why": "the one-cent tick is a larger share of price and of risk on the cheapest names"})
        # FIX 1: a failed /v2/assets read is not a reason to trade 190 names unchecked. `_assets_ok`
        # used to answer True for an empty map ("assets_unavailable"), so one bad call at 09:20 turned
        # off the only check that a name is tradable and active for the whole session. Two more tries
        # cover a transient 5xx; after that the pre-open refuses, because a persistent refusal here is
        # a configuration or connectivity fault and a session that starts without this check cannot be
        # trusted to know what it is allowed to trade.
        for attempt in range(3):
            self.assets, code = marketdata.fetch_assets(client, self.tradeable + self.shadow_names)
            if code == 200 and self.assets:
                break
            self.chain.append("system.jsonl", {"event": "assets_fetch_failed", "http": code,
                                               "attempt": attempt + 1,
                                               "symbols": len(self.tradeable) + len(self.shadow_names)})
            if attempt < 2:
                self.sleep(2)
        if code != 200 or not self.assets:
            raise AssetsUnavailable("the pre-open could not read /v2/assets (http %r, %d records): the "
                                    "only check that a name is tradable and active would be off for "
                                    "the whole session" % (code, len(self.assets or {})))
        self.assets_at = now
        self.chain.append("system.jsonl", {"event": "assets_loaded", "http": code,
                                           "symbols": len(self.tradeable) + len(self.shadow_names),
                                           "records": len(self.assets)})
        self.shadow = shadowbook.ShadowBook(self.ranks, self.cfg, self.chain.append,
                                            self._quote_prices, stamp,
                                            shadow_names=self.shadow_names)
        for acc in self.accounts.values():
            acc.refresh()
            if not getattr(acc, "equity_ok", False):
                # a failed /v2/account keeps the previous equity, which on a fresh process is
                # start_capital: the day's stop would be fixed at 2% below a number nobody measured,
                # and nothing said so. Refuse rather than invent the day's floor.
                self.chain.append("system.jsonl", {"event": "opening_equity_unavailable",
                                                   "account": acc.name,
                                                   "equity_in_memory": acc.equity})
                raise OpeningEquityUnavailable(
                    "%s: /v2/account did not answer, so there is no opening equity to fix the daily "
                    "stop against (the equity in memory is %r, which on a fresh process is "
                    "start_capital)" % (acc.name, acc.equity))
            acc.set_opening_equity(acc.equity)
        self.state["preopen_done"] = True
        self.save_state(now)
        return self.state["universe"]

    def recover_session(self, now=None):
        """Recover a session this process did not see the open of. Returns whether it ran."""
        now = now or self.clock()
        if not self.needs_session_backfill(now):
            return False
        self.on_process_start(now)
        return True

    def needs_session_backfill(self, now=None):
        """True when this process is running a session whose open it did not see.

        A process that starts after the open holds no bars from before it started, so VWAP begins at
        the restart, EMA9 has too few closes, and `opening_range` - which reads the 09:30-09:34
        candles - has nothing to read: condition 1 then cannot hold for any name, which is the whole
        of the entry rule. The state's `bars_backfilled` record does not answer this question: it is
        the last time a backfill ran, and the bars it loaded lived in the memory of the process that
        has since exited. So the test is the market's own bar list for the benchmark, not the state.
        """
        now = now or self.clock()
        if not (self.state.get("preopen_done")
                and self.state.get("session_date") == now.strftime("%Y-%m-%d")):
            return False
        if now.strftime("%H:%M") <= session_start(self):
            return False
        if self.market is None:
            return False
        try:
            bars = self.market.bars_for(self.rules().get("benchmark") or "QQQ")
        except Exception:                                  # noqa: BLE001 - absence of bars is the answer
            return True
        return not bars

    def on_process_start(self, now=None):
        """Everything a process that started after the open has to recover before its first cycle.

        One method, called from `run_session` and from the tests, so the call site that recovers the day
        is the call site the test drives. It is three things and they are one: today's bars (so VWAP and
        EMA9 do not start at the restart), the previous session's tail (so the live ATR measures the
        calibration's series), and the stored calibration (so V2's stop width on a restarted day is the
        one a fresh day would have had).
        """
        now = now or self.clock()
        self.backfill_session_bars(now)
        self.load_prior_session_bars(now)
        return self.apply_atr_calibration(why="restart")

    def load_prior_session_bars(self, now=None, names=None):
        """EA-29: the previous session's last ~80 minutes, so the live ATR is the calibration's series.

        The calibration measures fourteen true ranges on five-minute bars, spanning into the previous
        session when the last one is short. The live stop measured today's bars only, so at 09:45 it had
        one or two true ranges: the same count, a different series. Sixteen five-minute bars is eighty
        minutes - the window the calibration uses, not a longer one, because a longer series would
        recreate the same mismatch from the other side.

        `adjustment="split"` for the same reason the calibration uses it: a split inside the window
        moves the ATR for every name at once.
        """
        now = now or self.clock()
        day = now.strftime("%Y-%m-%d")
        names = list(names if names is not None else (self.tradeable + self.shadow_names))
        client = self._data_client()
        if client is None or not names:
            self.prior_bars = {}
            return {}
        start = (now - timedelta(days=5)).strftime("%Y-%m-%dT00:00:00-05:00")
        rows = {}
        try:
            rows = marketdata.fetch_bars(client, names, start, end_iso="%sT09:30:00-05:00" % day,
                                         timeframe="5Min", adjustment="split",
                                         feed=(self.cfg.get("data") or {}).get("feed", "sip"),
                                         log=self.chain.append, strict=True)
            # B4 (§2.7, §8.3): the prior session's bars stop at its own close, so a half day's
            # post-close prints are not the last bars of the live ATR
            closes = marketdata.session_closes(client, (now - timedelta(days=5)).strftime("%Y-%m-%d"),
                                               day)
            rows = signals.within_sessions(rows, closes)
        except Exception as e:                           # BarsTruncated and anything else
            # a failed read leaves NO series behind: keeping the previous one while the log says the live
            # ATR fell back to today's bars would be a record that disagrees with itself
            self.prior_bars = {}
            self.chain.append("system.jsonl", {"event": "prior_bars_failed", "at": stamp(now),
                                               "error": "%s: %s" % (type(e).__name__, e),
                                               "action": "the live ATR falls back to today's bars; the "
                                                         "stop is narrower than the calibration's"})
            return {}
        prior = {}
        for sym, rs in (rows or {}).items():
            keep = [b for b in (rs or []) if (signals.bar_dt(b) or now).strftime("%Y-%m-%d") < day]
            if keep:
                prior[sym] = keep[-16:]
        self.prior_bars = prior
        self.chain.append("system.jsonl", {"event": "prior_bars_loaded", "at": stamp(now),
                                           "names": len(prior),
                                           "bars": sum(len(v) for v in prior.values()),
                                           "window": "the last 16 five-minute bars before today's open",
                                           "adjustment": "split",
                                           "rule": "the live ATR measures the same series the "
                                                   "calibration does"})
        return prior

    def apply_atr_calibration(self, cal=None, why="calibration"):
        """A2B-27: the calibrated k is the stop width of every book whose stop is the ATR - V2 and V4.

        SPEC v06 line 281 defines V4 as "all changes together: V1 + V2 + V3", and line 279 defines V2's
        change as the stop width k x ATR(14) on five-minute bars, with k set before 09:30 so the median
        stop width across the pool is 0.65%. V4 inherits k through that composition. This used to write
        k onto V2 only, leaving V4 at the 1.0 config.json declared for it, which is the one reading the
        spec does not support: the replay already gives V4 the same k
        (monday/replay/books.py: BookSpec("V4", stop_mode="atr") through `stop_for(..., k=k)`).

        It is applied here rather than only in the pre-open so a mid-session restart, which returns
        early from the pre-open, gets the stored k on both books.
        """
        cal = cal if cal is not None else (self.state.get("atr_calibration") or {})
        k = (cal or {}).get("k")
        if not k:
            return None
        applied = []
        for name, book in (self.books.books or {}).items():
            if (book.variant or {}).get("stop") != "atr":
                continue
            book.variant["atr_mult"] = k
            book.variant["atr_mult_source"] = "calibrated"
            applied.append(name)
        if not applied:
            return None
        self.chain.append("system.jsonl", {"event": "atr_mult_applied", "books": applied, "k": k,
                                           "why": why,
                                           "rule": "the calibration sets the stop width of every ATR-stop "
                                                   "book; SPEC v06 line 281 makes V4 V1+V2+V3, so V4 takes "
                                                   "V2's k and not the 1.0 it used to declare"})
        return k

    def backfill_session_bars(self, now=None, names=None, timeframe="1Min", adjustment="raw"):
        """EA-15: today's bars from the REST source, for a process that started mid-session.

        A restart has no bars from before the moment it started: VWAP begins at the restart and EMA9
        needs nine bars, so the first half hour of the restarted session is evaluated on a series that
        did not happen. The source is `marketdata.fetch_bars`, which the volume baseline already uses -
        paging, a page-failure log, and `strict`.

        Two rules here:
        - `strict=True` per batch: a page failure raises `BarsTruncated` and that batch is NOT loaded.
          A short series silently loaded is worse than none, because VWAP and EMA9 would be computed
          on it and look fine.
        - it must not hold up the session: one attempt, batched, and any failure is recorded and the
          session continues with what it has.

        `adjustment` is "raw" for today's session: the live tape carries the prices that traded, and a
        split-adjusted bar is a different price from the one the tape would have shown. The ATR
        calibration's callers pass "split" for the opposite reason - a split inside the window moves
        the ATR for every name at once.
        """
        now = now or self.clock()
        day = now.strftime("%Y-%m-%d")
        names = list(names if names is not None else (self.tradeable + self.shadow_names))
        if not names:
            return {"ok": False, "reason": "no names"}
        client = self._data_client()
        if client is None:
            self.chain.append("system.jsonl", {"event": "bars_backfill_failed", "reason": "no data client",
                                               "at": stamp(now)})
            return {"ok": False, "reason": "no data client"}
        start = "%sT09:30:00-05:00" % day
        batch = 25
        got, failed = {}, []
        for i in range(0, len(names), batch):
            part = names[i:i + batch]
            try:
                rows = marketdata.fetch_bars(client, part, start, end_iso=now.isoformat(),
                                             timeframe=timeframe, adjustment=adjustment,
                                             feed=(self.cfg.get("data") or {}).get("feed", "sip"),
                                             log=self.chain.append, strict=True)
            except Exception as e:                       # BarsTruncated and anything else
                failed.extend(part)
                self.chain.append("system.jsonl", {
                    "event": "bars_backfill_failed", "at": stamp(now), "names": len(part),
                    "error": "%s: %s" % (type(e).__name__, e),
                    "action": "this batch is not loaded: a short series would be VWAP and EMA9 on bars "
                              "that did not happen"})
                continue
            for sym, rs in rows.items():
                got.setdefault(sym, []).extend(rs or [])
        loaded = {s: rs for s, rs in got.items() if rs}
        # A2B-02: `hasattr(self.market, "load")` turned a missing capability into a success - the
        # state recorded 7,620 bars backfilled while the live market held none. The bars land, or the
        # backfill says it could not load them and records zero.
        landed = {}
        if loaded:
            loader = getattr(self.market, "load", None) if self.market is not None else None
            if not callable(loader):
                self.chain.append("system.jsonl", {
                    "event": "bars_backfill_failed", "at": stamp(now), "names": len(loaded),
                    "bars": sum(len(v) for v in loaded.values()),
                    "reason": "the market cannot take bars: no callable load()",
                    "action": "nothing was loaded; VWAP and EMA9 start at the restart"})
                self.state["bars_backfilled"] = {"at": stamp(now), "names": 0, "bars": 0,
                                                 "failed_names": len(failed),
                                                 "not_loaded_names": len(loaded),
                                                 "reason": "market_cannot_load",
                                                 "adjustment": adjustment, "timeframe": timeframe}
                return {"ok": False, "names": 0, "failed": failed,
                        "reason": "the market cannot take bars (no callable load())"}
            landed = loader(loaded, {}, minute=now) or {}
        self.state["bars_backfilled"] = {"at": stamp(now), "names": len(landed),
                                         "bars": sum(int(n) for n in landed.values()),
                                         "failed_names": len(failed),
                                         "adjustment": adjustment, "timeframe": timeframe}
        self.chain.append("system.jsonl", {"event": "bars_backfilled", "at": stamp(now),
                                           "names": len(landed),
                                           "bars": sum(int(n) for n in landed.values()),
                                           "failed_names": len(failed),
                                           "adjustment": adjustment, "timeframe": timeframe,
                                           "rule": "a restart reads today's bars from the REST source "
                                                   "so VWAP and EMA9 do not start at the restart"})
        return {"ok": bool(landed), "names": len(landed), "failed": failed}

    def _data_client(self):
        if self.clients.get("data") is not None:
            return self.clients["data"]
        if self.accounts:
            return list(self.accounts.values())[0].client
        return None

    def _quote_prices(self, snap):
        return signals.quote_prices(snap)

    def _shadow_state(self, now):
        """The state view shadow.py expects: its own lists, plus the real books' constraints.

        `blocked` carries a full timestamp here, because the reference book reads the clock out of
        position 11:16 of the stored value.
        """
        blocked = {}
        for acc in self.accounts.values():
            for sym, t in (acc.blocked or {}).items():
                blocked.setdefault(sym, "%s %s:00 ET" % (now.strftime("%Y-%m-%d"), t))
        stopped = set()
        for acc in self.accounts.values():
            stopped |= set(acc.stopped or [])
        return {"shadow_book": self.state.setdefault("shadow_book", []),
                "shadow_book_closed": self.state.setdefault("shadow_book_closed", []),
                # SH3: the shadow's working entry orders, saved with the state like the books' pending
                "shadow_pending": self.state.setdefault("shadow_pending", []),
                "blocked": blocked, "stopped": sorted(stopped)}

    # ---------------------------------------------------------------- the cycle
    def rules(self):
        return self._flat_cfg()

    def stream_symbols(self):
        """A2B-01: every name the live stream must carry - the pool, and the benchmark.

        The market is built from the tradable pool, and `_signals` reads the benchmark's bars from
        that same market (`self.market.bars_for(rules.get("benchmark", "QQQ"))`). The benchmark is
        not tradable, so it was never in the pool, the stream never subscribed it, `bars_for("QQQ")`
        returned [] for the whole session, `qqq_gain_from([])` returned None, and condition 6
        (`stock_gain > qqq_gain` with `qqq_gain is not None`) was False for every name on every live
        session. The result was zero entries that looked exactly like a quiet day.
        """
        bench = (self.rules().get("benchmark") or "QQQ")
        out = list(self.tradeable) + list(self.shadow_names)
        if bench not in out:
            out.append(bench)
        return out

    def live_market(self):
        """The market a live session runs on: one instance over `stream_symbols()`."""
        return marketdata.LiveMarket(self.stream_symbols())

    def write_heartbeat(self, now=None, rep=None, force_flat=False):
        """The heartbeat the watchdogs read, written from one place.

        A2B-05: it used to be written only inside `_mark_and_publish`, i.e. only when a decision
        cycle ran, while the outer watchdog reads it every minute from boot+120s with a two-minute
        silence rule. The engine starts at 07:00 and its first cycle is after 09:30, so the rule
        had nothing true to read for over two hours. `begin_live_session` writes it when the
        process prepares the session; `rep` is the chain report when a cycle has one, and absent
        at the start.
        """
        now = now or self.clock()
        rep = rep or {}
        feed_age = None
        if self.market is not None and getattr(self.market, "last_message_at", None):
            feed_age = round((now - self.market.last_message_at).total_seconds(), 1)
        last_quote = None
        last_bar = None
        if self.market is not None:
            qs = [q.get("ts") for q in getattr(self.market, "quote", {}).values() if q.get("ts")]
            if qs:
                last_quote = max(qs).isoformat() if hasattr(max(qs), "isoformat") else str(max(qs))
            for rows in (getattr(self.market, "bars", {}) or {}).values():
                if rows:
                    t = rows[-1].get("t")
                    last_bar = t if (last_bar is None or str(t) > str(last_bar)) else last_bar
        # A2B-51: one word for the heartbeat and the page payload, and it comes from the confirmation's
        # own record rather than from the clock crossing `flat_by`. `session_closed` stays what it was -
        # the session's trading window is over, which is what tells the watchdog a quiet feed is correct
        # - and the terminal word is the separate fact: CLOSED only once a confirmation verified it.
        word, why = self._market_word(now, force_flat)
        hb = {"pid": os.getpid(), "at": stamp(now), "at_epoch": now.timestamp(),
              "last_quote_ts": last_quote, "last_bar_ts": last_bar,
              "at_utc": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
              "minute": now.strftime("%H:%M"), "feed": (self.cfg.get("data") or {}).get("feed"),
              "market": word, "market_reason": why, "close_confirmed": word == "CLOSED",
              "session_closed": bool(force_flat),
              "flat_by": (self.state or {}).get("flat_by") or (self.cfg.get("session") or {}).get("flat_by", "15:50"),
              "feed_age_sec": feed_age,
              # A2B-04: a null feed age is the failure, not a thing to skip. The flag says "the stream
              # is up and has never delivered a first message", which no age can express.
              "feed_never_arrived": bool(self.market is not None
                                         and getattr(self.market, "last_message_at", None) is None),
              "chain_ok": rep.get("ok"), "chain_head": rep.get("head"), "records": rep.get("total_records"),
              # what kind of pass produced `records`: "tail" verified only what this cycle wrote,
              # "full" recomputed the day. Without this the number reads as a full verification.
              "chain_verified": rep.get("verified"),
              "records_verified_now": rep.get("verified_since_checkpoint"),
              "chain_error": rep.get("error"),
              "accounts": {n: {"equity": round(a.equity, 2), "cash": round(a.cash, 2),
                               "positions": len(a.positions), "pending": len(a.pending),
                               "halted": a.halted,
                               # a heartbeat that reports `positions: 0` from a failed read says the
                               # account is empty when it means "I could not look"
                               "positions_ok": bool(getattr(a, "positions_ok", False)),
                               "equity_ok": bool(getattr(a, "equity_ok", False))}
                           for n, a in self.accounts.items()},
              "books": self.books.summaries()}
        save_json(os.path.join(self.home, "heartbeat.json"), hb)
        return hb

    def begin_live_session(self):
        """A2B-25: what a live session must have before its first cycle, on every day.

        The prior session's tail is what gives the live ATR the series the calibration measures
        (`_signals` passes `prior_bars` to `compute_signal`). `load_prior_session_bars` was reachable
        only through `on_process_start`, and `run_session` calls that only for a process that started
        AFTER the open - so on a normal day, engine up at 07:00 and pre-open at 09:25, the window was
        never loaded and the opening ATR measured today's bars alone. It is loaded here, once, before
        the loop, and a failure is recorded rather than raised: a session without the window trades on
        a narrower stop, which is the defect, but a session that refuses to start is worse.
        """
        if self.prior_bars:
            self.write_heartbeat(self.clock())
            return self.prior_bars
        try:
            prior = self.load_prior_session_bars(self.clock())
            self.write_heartbeat(self.clock())
            return prior
        except Exception as e:                          # noqa: BLE001 - recorded, never fatal
            self.chain.append("system.jsonl", {"event": "prior_bars_failed", "at": stamp(self.clock()),
                                               "error": "%s: %s" % (type(e).__name__, e),
                                               "action": "the session starts without the prior window; "
                                                         "the live ATR falls back to today's bars"})
            self.write_heartbeat(self.clock())
            return {}

    def _refresh_assets(self, now):
        refresh = float((self.cfg.get("data") or {}).get("assets_refresh_sec", 60))
        if self.assets_at and (now - self.assets_at).total_seconds() < refresh:
            return self.assets
        client = self._data_client()
        if client is None:
            return self.assets
        cheapest = sorted(((sym, (self.premarket.get(sym) or {}).get("prev_close"))
                           for sym in self.tradeable + self.shadow_names),
                          key=lambda kv: (kv[1] is None, kv[1] or 0))[:10]
        self.chain.append("preopen.jsonl", {
            "kind": "lowest_priced_names", "at": stamp(now), "n": len(cheapest),
            "below_33_33": sum(1 for _s, px in cheapest if px and px < 33.33),
            "names": [{"symbol": s, "prev_close": px, "below_33_33": bool(px and px < 33.33)}
                      for s, px in cheapest],
            "why": "the one-cent tick is a larger share of price and of risk on the cheapest names"})
        # FIX 5: a failed refresh must keep the previous good table. `fetch_assets` answers `{}, code`
        # on any non-200, so assigning unconditionally cleared a good table, set `assets_at` so it
        # would not retry for a minute, and made `_assets_ok` answer True for all 190 names - while
        # the line below logged `blocked_count: 190`. The log described the opposite of the code.
        fresh, code = marketdata.fetch_assets(client, self.tradeable + self.shadow_names)
        ok = bool(code == 200 and fresh)
        if ok:
            self.assets = fresh
        self.assets_at = now if ok else self.assets_at
        blocked = [s for s in (self.tradeable + self.shadow_names)
                   if not marketdata.asset_ok(self.assets.get(s))[0]]
        self.chain.append("system.jsonl", {"event": "assets_checked", "http": code, "ok": ok,
                                           "symbols": len(self.tradeable) + len(self.shadow_names),
                                           "records": len(fresh), "kept_previous": (not ok),
                                           "table_size": len(self.assets),
                                           "blocked": blocked[:40],
                                           "blocked_count": len(blocked)})
        if not ok:
            self.chain.append("system.jsonl", {"event": "assets_refresh_failed", "http": code,
                                               "kept_previous": True, "table_size": len(self.assets),
                                               "alert": True,
                                               "rule": "a failed refresh does not clear a good table"})
        return self.assets

    def _signals(self, now, symbols=None):
        rules = self.rules()
        qqq_bars = self.market.bars_for(rules.get("benchmark", "QQQ")) if self.market else []
        qqq_gain = signals.qqq_gain_from(qqq_bars)
        vol_base = self.state.get("vol_base") or {}
        out = {}
        for sym in (symbols if symbols is not None else (self.tradeable + self.shadow_names)):
            bars = self.market.bars_for(sym) if self.market else []
            snap = self.market.snapshot(sym) if self.market else {}
            sig = signals.compute_signal(sym, bars, snap, vol_base, qqq_gain, rules, now,
                                         rank=self.ranks.get(sym),
                                         prior_bars=(self.prior_bars or {}).get(sym))
            out[sym] = sig
            self._classify_gap(sym, now, bars, sig)
        return out

    def _data_gap(self, sym, now, reason, detail=None):
        """SPEC v06 §2: a name that cannot be evaluated is written to data_gap with the name, the
        minute and the reason. A name never disappears without a log line.

        One row per name, day and reason: a name with no opening range is a day-level fact, and
        repeating it 390 times would bury the minute-level gaps that matter.
        """
        day = now.strftime("%Y-%m-%d") if hasattr(now, "strftime") else str(now)[:10]
        seen = self.state.setdefault("data_gap_seen", {})
        key = "%s|%s|%s" % (sym, day, reason)
        if key in seen:
            seen[key] += 1
            return
        seen[key] = 1
        self.chain.append("data_gap.jsonl", {
            "symbol": sym, "minute": now.strftime("%H:%M") if hasattr(now, "strftime") else str(now),
            "day": day, "reason": reason, "detail": detail, "at": stamp(now),
            "rule": "SPEC v06 §2: a name that cannot be evaluated is written to data_gap with the name, "
                    "the minute and the reason"})

    def _last_valid_bid(self, sym):
        """The most recent bid that passed the quote guard, for the quote-defect exit."""
        hist = getattr(self.market, "quote_hist", {}) or {}
        for ts, bid, ask in reversed(hist.get(sym) or []):
            try:
                if bid and float(bid) > 0 and float(ask) >= float(bid):
                    return round(float(bid), 4)
            except (TypeError, ValueError):
                continue
        return None

    def _ensure_quotes(self, now, sigs):
        """On-demand quotes (SPEC v06 §10): subscribe for names in play, snapshot the new ones, drop the rest.

        A name is in play when conditions 1-6 hold and only the quote is missing, or when an order or
        a position is open for it. Those names get a live quote subscription; the first time one
        qualifies its quote comes from a REST snapshot, which sits in the decision path and is timed
        as a stage. A name that stops qualifying and has nothing open is unsubscribed in the same call.
        """
        market = self.market
        if market is None or not hasattr(market, "want_quotes"):
            return sigs
        # 2026-12-14, owner-authorised mid-session fix: the tradable pool is subscribed as a whole.
        # c1 needs the ask (signals.py:235) and c7 the spread, so a name with no quote fails both, is
        # gated no_quote, and under the old rule was never asked for - a name that has never been
        # quoted is never "quote-only", so it could not enter the set that asks for a quote. The
        # pool is 100 symbols on the quotes channel while the trades channel already carries all 190,
        # so capacity was never the constraint. A name leaves the subscription only by leaving the
        # pool: this set is rebuilt from `self.tradeable` every cycle, so a re-lock that drops a name
        # drops it here in the same call. The on-demand add below stays for anything outside the pool.
        interest = set(getattr(self, "tradeable", None) or [])
        for sym, sig in sigs.items():
            fails = set(sig.get("fail") or [])
            # EA-11: `quote_stale` belongs in this set. A name whose cached quote aged out is a name
            # the feed has stopped sending, which is exactly when its quote needs asking for again -
            # leaving it out made the exclusion permanent for the rest of the session.
            # 2026-12-14: c1 needs the ask (signals.py:235) and c7 the spread, so a name with no
            # quote could never satisfy either - and this rule only added names whose failures were
            # already quote-only, which such a name never was. c1 joins the quote-only set: a name
            # failing nothing but c1 is a name whose quote is what is missing, so it is asked for.
            if sig.get("ready") or (fails and fails <= {"c1", "c7", "no_quote", "quote_stale"}):
                interest.add(sym)
        for acc in self.accounts.values():
            interest |= set(acc.open_symbols())
            interest |= {p.get("symbol") for p in acc.pending if p.get("symbol")}
        if hasattr(self.watcher, "symbols"):
            interest |= set(self.watcher.symbols())
        # A2B-30: a virtual book's open position is a position. It exits on the same quotes the paper
        # accounts use, and it is not in `acc.open_symbols()` because it is not in an account - so a
        # book holding a name that had stopped qualifying lost its subscription and its marks went
        # stale while it still held the shares. §2's open-position rule is what this set is for.
        for book in (self.books.books or {}).values():
            interest |= set(getattr(book, "positions", {}) or {})
            # a virtual order resting against the ask path is a working order (§2.6, §8.2)
            interest |= set(getattr(book, "pending", {}) or {})
        # the shadow book keeps its open trades in the session state, not on the object
        interest |= {t.get("symbol") for t in (self.state.get("shadow_book") or []) if t.get("symbol")}
        interest |= {o.get("symbol") for o in (self.state.get("shadow_pending") or []) if o.get("symbol")}
        interest.discard(None)
        add, drop = market.want_quotes(sorted(interest), now=now)
        if add or drop:
            self.chain.append("system.jsonl", {"event": "quote_interest", "at": stamp(now),
                                               "add": add, "drop": drop, "interested": len(interest),
                                               "rule": "the tradable pool is subscribed for quotes as a "
                                                       "whole, because condition 1 needs the ask; a name "
                                                       "outside the pool is subscribed only while it is ready, "
                                                       "held, or working an order"})
        # SPEC v06 §10: a name's first quote comes from a REST snapshot, timed as a stage. This loop
        # used to run over `add` - the names the subscription had just added - and that stopped meaning
        # "a name in play for the first time" the moment the tradable pool was subscribed as a whole at
        # the lock (2026-12-14, owner-authorised): `add` is empty from the lock onward, so a pool name
        # whose stream quote had not arrived never got a snapshot, never recorded a quote_stage row, and
        # could not satisfy c1 or c7 at all. The stage is keyed on the name now, not on the
        # subscription: the first minute a name is otherwise qualified and carries no quote of its own,
        # it asks for one snapshot, and it stops asking once one is installed or once it has asked
        # QUOTE_SNAPSHOT_ATTEMPTS times without an answer.
        fetched = {}
        for sym in sorted(interest):
            if sym in self.quote_staged:
                continue
            if (market.quote.get(sym) or {}).get("ask"):
                self.quote_staged.add(sym)  # the stream delivered this name's first quote
                continue
            sig = sigs.get(sym) or {}
            fails = set(sig.get("fail") or [])
            if not (sig.get("ready") or (fails and fails <= {"c1", "c7", "no_quote", "quote_stale"})):
                continue                    # not a name whose own quote is what it is waiting for
            if self.quote_stage_attempts.get(sym, 0) >= QUOTE_SNAPSHOT_ATTEMPTS:
                continue                    # a name that has answered nothing three times is broken
            self.quote_stage_attempts[sym] = self.quote_stage_attempts.get(sym, 0) + 1
            stage = self._quote_snapshot_stage(sym, now)
            if stage:
                fetched[sym] = stage
            if stage and stage.get("installed"):
                self.quote_staged.add(sym)  # installed: the first quote is done for the session
        if fetched:
            rescored = self._signals(now, symbols=sorted(fetched))
            for sym, sig in rescored.items():
                stage = fetched.get(sym) or {}
                sig["snapshot_ts"] = stage.get("snapshot_returned_at")
                sig["snapshot_ms"] = stage.get("snapshot_ms")
                sigs[sym] = sig
        return sigs

    def _classify_gap(self, sym, now, bars, sig):
        """Why this name could not be evaluated this minute, if it could not. SPEC v06 §2 and §5."""
        if not bars:
            return self._data_gap(sym, now, "no_candle", "no completed bar for this name")
        last = bars[-1]
        try:
            c, h, l = float(last["c"]), float(last["h"]), float(last["l"])
        except (KeyError, TypeError, ValueError):
            return self._data_gap(sym, now, "bad_bar", "unreadable bar: %r" % (last,))
        if c <= 0 or h <= 0 or l <= 0 or h < l:
            return self._data_gap(sym, now, "bad_bar", "bar with a non-positive or inverted price")
        orh, orl = signals.opening_range(bars)
        if orh is None or orl is None:
            return self._data_gap(sym, now, "no_opening_range",
                                  "no candle in 09:30-09:34: condition 1 cannot hold, no trade today")
        if "no_quote" in (sig.get("fail") or []):
            return self._data_gap(sym, now, "no_quote", "no quote for this name at the decision moment")
        return None

    def decision_latency(self):
        """The latency from the candle's close to the order being sent: measured, or a declared 2 s.

        SPEC v06 §4 (CL-10) and §10: the decision time is the candle's close plus this figure. The
        declared 2 s stands until a full session has been measured; the report prints which was used.
        """
        ex = self.cfg.get("execution") or {}
        declared = float(ex.get("decision_latency_declared_sec", 2.0))
        m = self.state.get("decision_latency") or {}
        if m.get("median") is None:
            # the state file does not survive the session; the median does
            try:
                m = load_json(os.path.join(self.home, "decision_latency.json"), {}) or {}
            except Exception:
                m = {}
        if m.get("median") is not None:
            return (float(m["median"]),
                    "measured median %.2fs from %d entries" % (float(m["median"]), int(m.get("n") or 0)))
        return declared, "declared %.1fs (no measured median yet)" % declared

    def _decision_quote(self, sym, sig, now):
        """The last quote at or before the decision moment, through the strict door."""
        latency, source = self.decision_latency()
        if latency is not None and float(latency) > 60.0:
            # EA-44: nothing refused a latency above 60 s. A decision priced more than a minute after
            # the candle's close is not the decision the rule describes, so it is refused by name.
            self.chain.append("system.jsonl", {"event": "decision_latency_refused", "symbol": sym,
                                               "latency_sec": latency, "source": source,
                                               "at": now.strftime("%H:%M"),
                                               "rule": "a decision latency above 60 s is refused rather "
                                                       "than applied to a quote that old"})
            return {"refused": True, "reason": "latency_above_60s"}
        # bar_ts is the candle's OPEN; the close is a minute later, and the latency is counted from it.
        # One reading of the decision moment for the accounts, the books and the shadow book.
        when = marketdata.decision_time(sig, latency, now)
        q = self.market.quote_at(sym, when) if hasattr(self.market, "quote_at") else None
        if q is None:
            try:
                q = self.market.quote_for(sym, when) if hasattr(self.market, "quote_for") else None
            except marketdata.QuoteUnavailable as e:
                return {"refused": True, "reason": e.reason}
        if not q:
            return {"refused": True, "reason": "no_quote"}
        ts = q.get("ts")
        ts_iso = ts.isoformat() if hasattr(ts, "isoformat") else ts
        snap = {"bid": q.get("bid"), "ask": q.get("ask"), "last": q.get("bid"), "quote_ts": ts_iso}
        ok, _spread, why = signals.quote_check(snap, self.rules(), now)
        if not ok:
            return {"refused": True, "reason": why}
        age = None
        if ts is not None:
            try:
                age = round((now - ts).total_seconds(), 3)
            except Exception:
                age = None
        return {"ask": float(q.get("ask") or 0), "bid": float(q.get("bid") or 0),
                "quote_ts": ts_iso, "age_sec": age, "decision_time": when.isoformat() if when else None,
                "latency_sec": latency, "latency_source": source, "refused": False}

    def _measure_decision_latency(self, now):
        """The session's median from candle close to order sent, for the next session to use."""
        path = os.path.join(self.log_dir, "decisions.jsonl")
        vals = []
        if os.path.exists(path):
            for line in open(path):
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("kind") != "entry_sent":
                    continue
                try:
                    # EA-44: `stamp()` writes "%Y-%m-%d %H:%M:%S ET"; parse_iso reads it now, and a
                    # record written before that change still carries the candle's OPEN in
                    # `signal_close_ts`, so a row with `bar_open_ts` beside it is read from the close.
                    t0 = marketdata.parse_iso(r.get("signal_close_ts"))
                    t1 = marketdata.parse_iso(r.get("sent_ts"))
                except Exception:
                    continue
                if t0 and t1:
                    vals.append((t1 - t0).total_seconds())
        if not vals:
            return None
        vals.sort()
        n = len(vals)
        med = vals[n // 2] if n % 2 else 0.5 * (vals[n // 2 - 1] + vals[n // 2])
        self.state["decision_latency"] = {"median": round(med, 3), "n": n,
                                          "measured_at": now.strftime("%Y-%m-%d %H:%M")}
        # EA-44: the state file is thrown away by the next session, so a median written only there was
        # measured and then discarded. It is written where the next session's decision quote reads it.
        try:
            save_json(os.path.join(self.home, "decision_latency.json"),
                      {"median": round(med, 3), "n": n, "measured_at": now.strftime("%Y-%m-%d %H:%M")})
        except Exception:
            pass
        self.chain.append("system.jsonl", {"event": "decision_latency_measured", "median_sec": round(med, 3),
                                           "n": n, "at": now.strftime("%Y-%m-%d %H:%M"),
                                           "rule": "from the candle's close to the order being sent; the next "
                                                   "session's decision quote uses this median"})
        return self.state["decision_latency"]

    def _watcher_window(self, accepted_ts, now):
        """(accepted_at, minute_end) in the watcher's own clock, so the ten-second window starts at
        the broker's acceptance and never runs past the end of its own minute."""
        now_clock = self.watcher.clock()
        delay = 0.0
        if accepted_ts:
            try:
                t = marketdata.parse_iso(accepted_ts)
                if t is not None:
                    delay = max(0.0, (self.clock() - t).total_seconds())
            except Exception:
                delay = 0.0
        # A2B-19: the end of the minute is measured on the clock the window actually starts on. It used
        # to be measured from the CYCLE's `now`, which can be most of a minute earlier by the time the
        # broker has answered: at a cycle time of :01, an acceptance at :53 and a reply at :56 gave
        # `left = 59`, so the window was allowed to run to :115 - 55 seconds past the end of the minute
        # it belongs to. §6 allows at most ten seconds from acceptance and never past that boundary.
        left = 60.0 - (float(now_clock) % 60.0)
        return now_clock - delay, now_clock + max(0.0, left)

    def _quote_snapshot_stage(self, sym, now):
        """One REST snapshot for a name that has just qualified, timed and logged as a stage."""
        data = self.cfg.get("data") or {}
        client = self._data_client()
        t0 = time.monotonic()
        try:
            q = marketdata.fetch_quote_snapshot(client, sym, feed=data.get("feed", "sip"))
        except Exception as e:
            q = None
            self.chain.append("system.jsonl", {"event": "quote_snapshot_failed", "symbol": sym,
                                               "error": str(e)[:200], "at": stamp(now)})
        ms = (time.monotonic() - t0) * 1000.0
        rec = {"kind": "quote_stage", "symbol": sym, "requested_at": stamp(now),
               "snapshot_ms": round(ms, 1), "snapshot_returned_at": stamp(self.clock()),
               "quote_ts": (q or {}).get("ts"), "got_quote": bool(q)}
        if q:
            age = marketdata.quote_age(q.get("ts"), self.clock())
            rec["quote_age_s"] = round(age, 3) if age is not None else None
            # a stream quote can arrive during the REST round-trip, and `set_quote` writes whatever it
            # is given: installing the snapshot unconditionally replaced a newer quote with an older one
            # and appended it to the history out of order. The snapshot is written only when it is the
            # newer of the two, and the row says whether it was installed or set aside.
            cur = (self.market.quote.get(sym) or {}).get("ts")
            cur = marketdata.parse_iso(cur) if isinstance(cur, str) else cur
            new_ts = marketdata.parse_iso(q.get("ts")) if isinstance(q.get("ts"), str) else q.get("ts")
            if new_ts is None:
                # a snapshot with no stamp cannot be ordered against what is on file. With nothing on
                # file it is still better than no quote at all, so it is installed and the row says the
                # stamp was missing; with a quote on file it is set aside and the name is not counted as
                # staged, so the attempt counter governs what happens next.
                rec["stamp_missing"] = True
                installed = cur is None
            else:
                installed = cur is None or new_ts > cur
            rec["installed"] = installed
            if installed:
                self.market.set_quote(sym, q["bid"], q["ask"], q["ts"], source="snapshot")
        self.chain.append("decisions.jsonl", rec)
        return rec

    def _near_misses(self, now, sigs):
        """A name that reached six of seven and did not fire, with the one condition that stopped it.

        Bounded on purpose. Every minute writes one aggregate row with the count by failed condition,
        so nothing is invisible, and at most `near_miss_per_minute` detail rows are written naming the
        names; a session cap stops the file growing without limit. What is dropped when a cap bites is
        the detail row, never the count: the aggregate row records how many were logged and how many
        were not, so a capped minute says so instead of looking quiet.
        """
        session = self.cfg.get("session") or {}
        cap_min = int(session.get("near_miss_per_minute", 5))
        cap_day = int(session.get("near_miss_per_session", 500))
        used = int(self.state.get("near_miss_count") or 0)
        rows, by_fail, total = [], {}, 0
        for sym in self.tradeable:
            sig = sigs.get(sym) or {}
            fail = list(sig.get("fail") or [])
            if sig.get("score") != 6 or len(fail) != 1:
                continue
            total += 1
            by_fail[fail[0]] = by_fail.get(fail[0], 0) + 1
            if len(rows) < cap_min and used + len(rows) < cap_day:
                rows.append({"kind": "near_miss", "symbol": sym, "rank": sig.get("rank"),
                             "minute": now.strftime("%H:%M"), "failed": fail[0], "score": 6,
                             "ask": sig.get("ask"), "bid": sig.get("bid"),
                             "spread_pct": sig.get("spread_pct"), "stock_gain": sig.get("stock_gain"),
                             "qqq_gain": sig.get("qqq_gain"), "at": stamp(now)})
        if not total:
            return []
        for r in rows:
            self.chain.append("decisions.jsonl", r)
        used += len(rows)
        self.state["near_miss_count"] = used
        self.chain.append("decisions.jsonl", {
            "kind": "near_miss_minute", "minute": now.strftime("%H:%M"), "total": total,
            "by_condition": by_fail, "logged": len(rows), "dropped": total - len(rows),
            "capped": len(rows) < total or used >= cap_day,
            "cap_per_minute": cap_min, "cap_per_session": cap_day,
            "session_total_so_far": used, "at": stamp(now)})
        return rows

    def _halted(self, sym):
        """A2B-28: the exchange's halt state - the one entry fact /v2/assets does not carry.

        `_assets_ok` refused a halted name for the paper accounts, and nothing else asked: the books'
        candidate list and the shadow book's "real" list were built from readiness and rank alone, so a
        stock the exchange had halted was scored and bought in the reference portfolio - §5 excludes a
        halted stock from scoring, and the portfolio V0 is what every book is measured against.
        """
        return bool(self.market is not None and getattr(self.market, "is_halted", None)
                    and self.market.is_halted(sym))

    def _assets_ok(self, sym):
        """Two checks, because no single Alpaca surface carries both facts.

        /v2/assets is authoritative for whether a symbol is tradable and active. Exchange halt
        state is not in /v2/assets at all: Alpaca publishes it on the market-data stream's
        `statuses` channel (`T:"s"`, codes H/P/T1...), which this engine subscribes to. A halt seen
        there refuses the entry; a resume lifts it.
        """
        if self._halted(sym):
            return False, "halted"
        if not self.assets:
            # never True: an empty map means the pre-open's read failed, and "I could not check" is
            # not "this name is tradable". The pre-open now refuses the session before this is
            # reachable; this is the second lock on the same door.
            return False, "assets_unavailable"
        return marketdata.asset_ok(self.assets.get(sym))

    def on_minute(self, now=None):
        """One decision cycle, at the close of one one-minute candle."""
        now = now or self.clock()
        today = now.strftime("%Y-%m-%d")
        if not self.state.get("preopen_done"):
            self.preopen(now)
        if self.state.get("session_date") != today:
            raise RuntimeError("session rolled over without a pre-open: %s vs %s"
                               % (self.state.get("session_date"), today))
        hhmm = now.strftime("%H:%M")
        rules = self.rules()
        if self.market is not None and hasattr(self.market, "seal_all"):
            # GR-4: seal up to the decision minute, never the minute the cycle is running inside
            self.market.seal_all(now)
        self.state["minutes"] = int(self.state.get("minutes") or 0) + 1
        self._freeze_check(now)
        self._refresh_assets(now)
        # L32: the cycle number is set here, once, for every account and whether or not entries are
        # open. Set inside `_entries` it landed after reconcile had already compared against it, so a
        # working buy was cancelled a minute late, and after 15:30 `_entries` returned before setting
        # it at all, so the boundary net went inert for the rest of the session.
        for acc in self.accounts.values():
            acc.cycle = int(self.state["minutes"])
            stale = acc.end_of_cycle()      # buys an earlier cycle left working: they are cancelled now
            if stale:
                acc.cancel_all("cycle_boundary", only=stale)
            acc.refresh()
            acc.reconcile()
            acc.daily_stop()
        sigs = self._signals(now)
        sigs = self._ensure_quotes(now, sigs)
        self._near_misses(now, sigs)
        # the day's own flat time, from the calendar read at the pre-open; config only as the fallback
        # when there was no pre-open (a half day flattens at 12:50, not 15:50)
        flat_by = (self.state or {}).get("flat_by") or (self.cfg.get("session") or {}).get("flat_by", "15:50")
        force_flat = hhmm >= flat_by
        if force_flat:
            for acc in self.accounts.values():
                # no adoption here, on purpose: this is the session's own process, so `pending` holds
                # the orders it sent and `cancel_all` sees them. `close()` adopts because a close is
                # usually a different process, started with an empty `pending`.
                acc.flatten_all("flat_by_1550")
        else:
            self._b_runner_exits(now, sigs)
        self._inplay_measure(now)
        self._shadow_cycle(now, sigs, force_flat)
        entered = self._entries(now, sigs)
        # A2B-24: the missed-order book is fed here, not inside `_entries`. That function returns before
        # the drain when the entry window is closed or the readiness gate refuses, so a pending order
        # that was cancelled at 15:31 - the first minute after the last entry cycle - stayed in the
        # account's `missed` list for the rest of the day and never reached §9's comparison.
        self._register_missed(now, sigs, entered)
        # EA-13: the R7 entry window is a rule of the session, not of the real accounts. It lived only in
        # `_entries`, so the candidate list handed to the books and to the shadow carried every ready
        # name at every minute: V0 - the book account A is judged against - took entries the rule
        # forbids, and the comparison counted them. The same window, from the same two sources: the
        # configured start and the day's own flat time minus the runway.
        _start = (self.cfg.get("session") or {}).get("entry_window_start", "09:39")
        _end = signals.entry_end_hhmm(flat_by)
        in_window = _start <= hhmm <= _end
        candidates = ([s for s in sigs.values() if s.get("ready")
                       and self._tradeable(s["symbol"]) and not self._halted(s["symbol"])]
                      if in_window else [])
        # DQ, SPEC v10 §4.4 and §8.2: the books decide on the quote at the candle's close plus the same
        # latency the accounts' decision quote uses - measured once a session has been, else 2 s
        self.books.latency_s = self.decision_latency()[0]
        self.books.on_minute(now, candidates, self.market, force_flat=force_flat,
                             inplay=self._inplay_fn(now))
        self.missed.on_minute(now, self.market, force_flat=force_flat, signals=sigs, windows=self._windows())
        self._ledger_observe(now, sigs, force_flat)
        self.last_cycle = now
        self._flush_ticks()
        self._latency(now)
        self._mark_and_publish(now, sigs, force_flat)
        return {"ok": True, "minute": hhmm, "ready": len([s for s in sigs.values() if s.get("ready")]),
                "entries": {n: len(a.pending) for n, a in self.accounts.items()},
                "equity": {n: a.equity for n, a in self.accounts.items()}}

    def _freeze_check(self, now):
        """09:25-16:05 is a code freeze. A changed module mid-session is logged and alerted."""
        window = (self.cfg.get("session") or {}).get("code_freeze") or {}
        hhmm = now.strftime("%H:%M")
        if not (window.get("start", "09:25") <= hhmm <= window.get("end", "16:05")):
            return
        current = fingerprint()
        if self.state.get("fingerprint") and current != self.state["fingerprint"]:
            rec = {"event": "code_changed_in_session", "at": stamp(now), "before": self.state["fingerprint"],
                   "after": current, "rule": "in-session changes are emergency only and are logged with the fingerprint before and after"}
            self.chain.append("system.jsonl", rec)
            save_json(os.path.join(self.home, "alert_code_change.json"), rec)

    def _b_runner_exits(self, now, sigs):
        """B's second half: entry-price stop, a one-minute close below EMA9, a close below VWAP.

        SPEC v06 §7: the entry stop triggers on a trade, and EMA9 and VWAP are judged on a one-minute
        candle that CLOSED through them. A tick through either level is not a close through it, and a
        wide bid on a quiet minute is not a trade at the stop. Both readings produced exits on runners
        that were never broken, which is what Friday's META and AVGO were.
        """
        acc = self.accounts.get("B")
        if not acc:
            return []
        rules = self.rules()
        max_age = float((self.cfg.get("data") or {}).get("max_bar_age_sec", 180))
        out = []
        for sym, e in list(acc.entries.items()):
            h2 = (e.get("halves") or {}).get(2)
            if not h2 or not h2.get("at_target"):
                continue
            held = acc.held().get(sym)
            if not held:
                continue
            snap = self.market.snapshot(sym) if self.market else {}
            # S2 (SPEC v10 §7.12): the count of candles an exit has waited on a defective quote is
            # one wait's count. A good quote ends the wait, so a later defect on this runner starts
            # from zero rather than from the old count and is not sold before its own three candles.
            if h2.get("quote_defect_candles") and signals.quote_check(snap, rules, now)[0]:
                self.chain.append("quotes.jsonl", {"account": "B", "symbol": sym,
                                                   "bid": (snap or {}).get("bid"),
                                                   "ask": (snap or {}).get("ask"),
                                                   "waited_candles": h2.get("quote_defect_candles"),
                                                   "action": "the quote is valid again: the wait ends "
                                                             "and its count is reset"})
                h2.pop("quote_defect_candles", None)
            bid = float(snap.get("bid") or 0)
            sig = sigs.get(sym) or {}
            last = float(snap.get("last") or 0)
            close = float(sig.get("bar_c") or 0)
            age = sig.get("bar_age_sec")
            candle_ok = bool(close) and age is not None and 0 <= float(age) <= max_age
            rule, trigger, source = None, None, None
            # His rule, 2026-12-12: the stop is an order at the broker and triggers on a trade print;
            # the engine does not decide it. This branch is a REPAIR PATH only, for a half whose
            # broker stop leg is missing (the move to the entry price was rejected): a naked position
            # with an engine check is better than a naked position with none. It logs every time it
            # fires and it never takes the quote-defect class.
            stop_level = float(h2.get("stop") or 0)
            if last and stop_level and last <= stop_level and not h2.get("stop_leg"):
                rule, trigger, source = "breakeven", last, "last trade at or below the entry stop"
                acc.log("decisions.jsonl", {"kind": "runner_stop_engine_fallback", "account": "B",
                                            "symbol": sym, "level": stop_level, "last": last,
                                            "at": stamp(now),
                                            "rule": "the half has no live broker stop leg, so the engine "
                                                    "watches the level itself; this is a repair path, not "
                                                    "the stop"})
            elif candle_ok and sig.get("ema9") and close < float(sig["ema9"]):
                rule, trigger, source = ("close_below_ema9", close,
                                         "the one-minute candle closed below EMA9")
            elif candle_ok and sig.get("vwap") and close < float(sig["vwap"]):
                rule, trigger, source = ("close_below_vwap", close,
                                         "the one-minute candle closed below VWAP")
            if rule == "breakeven":
                # the repair path triggers on a trade print, exactly as the broker leg would: no
                # quote is needed for it to work, and it never waits for one
                acc.log("decisions.jsonl", {"kind": "b_runner_exit", "account": "B", "symbol": sym,
                                            "rule": "breakeven", "trigger_price": round(float(trigger), 4),
                                            "trigger_source": source, "bid": bid, "last": last,
                                            "bar_c": close, "ema9": sig.get("ema9"), "vwap": sig.get("vwap"),
                                            "stop": stop_level, "at": stamp(now),
                                            "repair_path": True,
                                            "rule_text": "no live broker stop leg: the engine watches the "
                                                         "level itself and sells on the trade print"})
                out.append(acc.exit_position(sym, "B runner: breakeven (repair path)", "breakeven",
                                             qty=h2.get("qty")))
                h2["open"] = False
                h2.pop("quote_defect_candles", None)       # S2: a closed half waits on nothing
                continue
            if rule:
                valid, spread, why = signals.quote_check(snap, rules, now)
                # S1 (SPEC v10 §7.12): a spread wider than 0.30% is a defective quote like a missing,
                # crossed or stale one, so a candle exit waits on it too. It used to be read as valid
                # here, and the runner sold straight into the wide market as an ordinary exit.
                if not valid:
                    # His rule 2, 2026-12-12: a candle exit (EMA9/VWAP) whose quote is defective waits
                    # for a usable quote, bounded at QUOTE_DEFECT_MAX_CANDLES candles or 15:50,
                    # whichever comes first; after the bound it sells at market and the exit is
                    # classified quote_defect. His rule 4: a halt is a different state - nobody
                    # executes - so halted minutes do not count toward the bound.
                    if rule == "breakeven":
                        # the repair path never takes the class: the broker leg is the stop
                        self.chain.append("quotes.jsonl", {"account": "B", "symbol": sym, "bid": bid,
                                                           "ask": snap.get("ask"), "reason": why,
                                                           "action": "repair-path stop waits for a usable quote"})
                        continue
                    halted = bool(getattr(self.market, "is_halted", None) and self.market.is_halted(sym))
                    if halted:
                        self.chain.append("quotes.jsonl", {"account": "B", "symbol": sym, "bid": bid,
                                                           "ask": snap.get("ask"), "reason": why,
                                                           "halted": True,
                                                           "action": "halted: the minute does not count toward "
                                                                     "the quote-defect bound; decide on resume"})
                        self.chain.append("system.jsonl", {"event": "halt_during_quote_defect", "account": "B",
                                                           "symbol": sym, "at": stamp(now),
                                                           "counted": False,
                                                           "rule": "during a halt nobody executes, so the minute "
                                                                   "does not count toward the 3-candle bound"})
                        continue
                    waited = int(h2.get("quote_defect_candles") or 0) + 1
                    h2["quote_defect_candles"] = waited
                    at_close = now.strftime("%H:%M") >= ((self.state or {}).get("flat_by")
                                                         or (self.cfg.get("session") or {}).get("flat_by", "15:50"))
                    if waited < QUOTE_DEFECT_MAX_CANDLES and not at_close:
                        self.chain.append("quotes.jsonl", {"account": "B", "symbol": sym, "bid": bid,
                                                           "ask": snap.get("ask"), "reason": why,
                                                           "waited_candles": waited,
                                                           "action": "engine exit waits for a usable quote"})
                        # v06 §7: the wait is logged in quotes.jsonl, NOT in data_gap, which is for
                        # names that could not be evaluated. This name was evaluated; its exit is
                        # waiting for a quote.
                        continue
                    acc.log("decisions.jsonl", {"kind": "b_runner_exit", "account": "B", "symbol": sym,
                                                "rule": "quote_defect", "trigger_price": round(float(trigger), 4),
                                                "trigger_source": source, "bid": bid, "last": last,
                                                "bar_c": close, "ema9": sig.get("ema9"), "vwap": sig.get("vwap"),
                                                "stop": h2.get("stop"), "at": stamp(now), "quote_reason": why,
                                                "waited_candles": waited, "bound": QUOTE_DEFECT_MAX_CANDLES,
                                                "bound_hit": "candles" if waited >= QUOTE_DEFECT_MAX_CANDLES else "15:50",
                                                "rule_text": "the candle exit fired and the quote stayed defective "
                                                             "past the bound: sold at market, classified quote defect"})
                    out.append(acc.exit_position(sym, "B runner: quote defect", "quote_defect",
                                                 qty=h2.get("qty")))
                    h2["open"] = False
                    h2.pop("quote_defect_candles", None)       # S2: a closed half waits on nothing
                    continue
                acc.log("decisions.jsonl", {"kind": "b_runner_exit", "account": "B", "symbol": sym,
                                            "rule": rule, "trigger_price": round(float(trigger), 4),
                                            "trigger_source": source, "bid": bid, "last": last,
                                            "bar_c": close, "ema9": sig.get("ema9"),
                                            "vwap": sig.get("vwap"), "stop": h2.get("stop"),
                                            "at": stamp(now),
                                            "rule_text": "a stop triggers on a trade, never on a quote; "
                                                         "EMA9 and VWAP are judged on a closed candle"})
                out.append(acc.exit_position(sym, "B runner: " + rule, rule, qty=h2.get("qty")))
                h2["open"] = False
                h2.pop("quote_defect_candles", None)       # S2: a closed half waits on nothing
        return out

    def _windows(self):
        return {r.get("order_id"): r for r in getattr(self.watcher, "records", []) if r.get("order_id")}

    def _flush_ticks(self):
        """Persist the tick record for symbols with a resting order or a recent cancellation."""
        if self.market is None or not hasattr(self.market, "drain_ticks"):
            return 0
        n = 0
        for sym, buf in self.market.drain_ticks().items():
            self.chain.append("window.jsonl", {"kind": "ticks", "symbol": sym,
                                               "quotes": buf["quotes"], "trades": buf["trades"]})
            n += len(buf["quotes"]) + len(buf["trades"])
        return n

    def _inplay_measure(self, now):
        """At 09:35, record the numbers the stocks-in-play threshold will be chosen from.

        For every name in the pool: today's first-five-minute volume, the mean of that window over
        the prior 14 sessions, the ratio, and the opening gap. V1 and V4 read the ratios through
        _inplay_fn; this record is the evidence behind the top twenty, name by name.
        """
        if self.state.get("inplay_measured") or now.strftime("%H:%M") < "09:35":
            return []
        hist = self.state.get("open5_history") or {}
        out = []
        for sym in self.tradeable + self.shadow_names:
            bars = self.market.bars_for(sym) if self.market else []
            today = 0.0
            for b in bars:
                t = signals.bar_dt(b)
                if t and "09:30" <= t.strftime("%H:%M") <= "09:34":
                    today += float(b.get("v") or 0)
            h = hist.get(sym) or {}
            mean = h.get("mean_open5_volume")
            snap = self.market.snapshot(sym) if self.market else {}
            prev = snap.get("prev_close")
            day_open = snap.get("open")
            rec = {"kind": "inplay_measure", "symbol": sym, "rank": self.ranks.get(sym),
                   "open5_volume": today, "open5_mean_14": mean,
                   "open5_ratio": round(today / mean, 3) if mean else None,
                   "gap_pct": round((day_open / prev - 1) * 100, 3) if prev and day_open else None,
                   "sessions_in_mean": h.get("sessions"), "logging_only": True}
            self.chain.append("preopen.jsonl", rec)
            out.append(rec)
        self.state["inplay_measured"] = True
        return out

    def _shadow_cycle(self, now, sigs, force_flat):
        if self.shadow is None:
            # EA-15: the book was built inside the part of the pre-open a restart skips, so after a
            # mid-session restart it was None for the rest of the day: open shadow trades were never
            # marked or closed and the book went quiet, silently. The ranks and the shadow list are in
            # the loaded state, so the book can be rebuilt here, and the record says it was.
            if not self.ranks or not self.shadow_names:
                return []
            self.shadow = shadowbook.ShadowBook(self.ranks, self.cfg, self.chain.append,
                                                self._quote_prices, stamp,
                                                shadow_names=self.shadow_names)
            self.chain.append("system.jsonl", {"event": "shadow_book_restored", "at": stamp(now),
                                               "names": len(self.shadow_names),
                                               "rule": "a restart rebuilds the shadow book from the "
                                                       "loaded ranks instead of running the day "
                                                       "without one"})
        if not self.ranks:
            return []
        # A2B-32: the shadow book opens from the same entry window as the accounts. It is called before
        # `_entries` builds the restricted list, so it used to accept a ready name at 15:31 - an entry
        # after the last permitted minute, in the portfolio that exists to be the counterfactual. Its
        # open trades are still marked and exited outside the window: only the opening is restricted.
        _window = (self.cfg.get("session") or {})
        _end = signals.entry_end_hhmm((self.state or {}).get("flat_by")
                                      or _window.get("flat_by", "15:50"))
        in_window = _window.get("entry_window_start", "09:39") <= now.strftime("%H:%M") <= _end
        real = ([(s["symbol"], s.get("rel_strength") or 0) for s in sigs.values()
                 if s.get("ready") and self._tradeable(s["symbol"]) and not self._halted(s["symbol"])]
                if in_window else [])
        # SPEC v09 §8.5 and §3.6 (A2B-28, A2B-32): the shadow book's OWN names are offered by the same
        # rules as the books' - ready, in its locked list, not halted per the statuses channel, inside
        # the same window. The two checks above used to restrict `real` alone, the list the shadow is
        # compared against, while the shadow opened from `ready` and its lock list: a ready shadow name
        # opened at 15:31, and a halted one opened at any minute. The full signals still go to the
        # book, because its open trades are marked and exited from them whatever the window (A2B-34).
        offered = ({s["symbol"] for s in sigs.values()
                    if s.get("ready") and self.shadow.is_shadow(s["symbol"])
                    and not self._halted(s["symbol"])}
                   if in_window else set())
        a = self.accounts.get("A")
        taken = [(sym, (sigs.get(sym) or {}).get("rel_strength") or 0)
                 for sym in (a.entries.keys() if a else []) if sym in sigs]
        slots_free = max(0, int(self.rules().get("max_positions", 2)) - (len(a.open_symbols()) if a else 2))
        self.shadow.equity = a.equity if a else float(self.cfg["session"]["start_capital"])
        # SH2, SPEC v10 §3.4 and §4.4: the shadow's entries stand on the decision quote - the streamed
        # series at the candle's close plus the same latency the accounts and the books use
        self.shadow.quote_at = getattr(self.market, "quote_at", None) if self.market is not None else None
        # SH3, SPEC v10 §8.2: the shadow's entry rests against the same recorded ask path as the books'
        self.shadow.quote_path = getattr(self.market, "quote_path", None) if self.market is not None else None
        self.shadow.pin_quotes = getattr(self.market, "pin_quotes", None) if self.market is not None else None
        self.shadow.unpin_quotes = getattr(self.market, "unpin_quotes", None) if self.market is not None else None
        self.shadow.latency_s = self.decision_latency()[0]
        snaps = {s: self.market.snapshot(s) for s in self.shadow_names} if self.market else {}
        try:
            return self.shadow.cycle(now, self._shadow_state(now), sigs, snaps, real_candidates=real,
                                     taken=taken, slots_free_before=slots_free,
                                     force_flat=force_flat, halted=bool(a.halted) if a else False,
                                     offered=offered)
        except Exception as e:
            self.chain.append("system.jsonl", {"event": "shadow_book_failed", "error": str(e),
                                               "trace": traceback.format_exc()[-400:]})
            return []

    def _inplay_fn(self, now=None):
        """The declared stocks-in-play filter: the top twenty names by relative volume at 09:35.

        Relative volume is today's first-five-minute volume over the mean of the same window on the
        prior fourteen sessions, and the mean is built only from sessions before the day. Names
        outside the top twenty are not tradeable in V1 or V4.

        L4: the set used to be built on the first call, which is the 09:25 cycle, before a single bar
        of the day exists. Every name's first-five-minute volume was then zero, the "top twenty by
        relative volume" was whatever the tie-break produced, and it was frozen for the rest of the
        session because the ranking is computed once. It is declared at 09:35, when the window it
        ranks has closed, and nothing is in play before then.
        """
        top_n = int((self.cfg.get("books", {}).get("V1") or {}).get("top_n_relative_volume", 20))
        hist = self.state.get("open5_history") or {}
        if self._inplay_top is None:
            now = now if now is not None else self.clock()
            if now.strftime("%H:%M") < "09:35":
                return lambda sym: False        # the window this ranks does not exist yet
            # the ranking is computed once, over the whole pool, so it does not depend on which name
            # a book asks about first. A name with no prior-session mean has no ratio and is out.
            ratios, with_bars = {}, 0
            for sym in list(self.tradeable) + list(self.shadow_names):
                bars = self.market.bars_for(sym) if self.market else []
                today = 0.0
                for b in bars:
                    t = signals.bar_dt(b)
                    if t and "09:30" <= t.strftime("%H:%M") <= "09:34":
                        today += float(b.get("v") or 0)
                if today:
                    with_bars += 1
                mean = (hist.get(sym) or {}).get("mean_open5_volume")
                if mean:
                    ratios[sym] = today / mean
            if not with_bars:
                # no bar of the window exists yet (a late feed, or a market with nothing traded):
                # declaring now would freeze an empty set for the whole session
                if not self.state.get("inplay_deferred"):
                    self.state["inplay_deferred"] = stamp(now)
                    self.chain.append("preopen.jsonl", {
                        "kind": "inplay_deferred", "at": stamp(now),
                        "rule": "the top twenty by relative volume is declared at 09:35 from the "
                                "first five minutes; with no bar of that window there is nothing to "
                                "rank, and an empty set is not declared"})
                # EA-64 row 11: the deferral left no trace in the file the evidence reports read. The
                # names it could not rank are data gaps - each one is a name that could not be
                # evaluated this minute - so they are written there, once per name, by the same
                # helper every other gap goes through.
                for sym in list(ratios):
                    if not (hist.get(sym) or {}).get("mean_open5_volume"):
                        continue
                    self._data_gap(sym, now, "no_open5_bar",
                                   "no bar in the 09:30-09:34 window, so the in-play set is deferred")
                return lambda sym: False
            ranked = sorted(ratios.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
            self._ratios = ratios
            self._inplay_top = {k for k, _ in ranked}
            self.chain.append("preopen.jsonl", {
                "kind": "inplay_declared", "rule": "top %d by relative volume at 09:35" % top_n,
                "top_n": top_n, "sessions_in_mean": 14,
                "ranked": [{"symbol": s, "ratio": round(ratios[s], 3)} for s, _ in ranked],
                "pool_with_ratio": len(ratios), "pool": len(self.tradeable) + len(self.shadow_names)})
        top = self._inplay_top
        return lambda sym: sym in top

    # ---------------------------------------------------------------- entries
    def _tradeable(self, sym):
        """A2B-16: membership of the locked tradable set, not the rank NUMBER.

        `self.ranks` carries a liquidity rank for every name in the pool, the shadow ones included. On a
        day that cannot fill 100 qualified names the shadow names' numbers start right after the
        qualified ones - with a single measured name the shadow begins at rank 2 - so comparing the
        number with 100 let a name the lock had excluded into the entry path, the books' candidate list
        and the shadow book's "real" list. §3 excludes a name without the full history, and the lock's
        own `tradeable` list is the record of which names those are.

        The rank rule survives as a fallback for a caller that has not locked a universe (a unit test
        driving `_entries` directly, or a process before preopen), where the locked list does not exist
        to consult.
        """
        locked = getattr(self, "tradeable", None)
        if locked:
            return sym in locked
        return (self.ranks.get(sym) or 999) <= 100

    def _entries(self, now, sigs):
        rules = self.rules()
        window = (self.cfg.get("session") or {})
        hhmm = now.strftime("%H:%M")
        # GR-1: the window ends twenty minutes before THIS session's sale, from the calendar's flat_by,
        # not at a fixed 15:30 - which was 12:30 on a 13:00 session and let entries run to 12:49
        entry_end = signals.entry_end_hhmm((self.state or {}).get("flat_by")
                                           or window.get("flat_by", "15:50"))
        if not (window.get("entry_window_start", "09:39") <= hhmm <= entry_end):
            return {}
        # HALT-1 (SPEC v17 §7.17): the owner's switch. A file named HALT_ENTRIES in the engine's home
        # stops every new entry from the next cycle, and exits, stops, the flatten and the
        # confirmation run as before. It is read every cycle, so creating or deleting it needs no
        # restart. On 18 Dec 2026 the box had no such switch and froze the process with SIGSTOP to keep
        # entries out while it sold a position by hand - a frozen engine also stops its own exits.
        halt = halt_reason(self.home)
        if halt is not None:
            day = str((self.state or {}).get("session_date") or now.strftime("%Y-%m-%d"))
            if (self.state or {}).get("entries_halted") != day:
                self.state["entries_halted"] = day
                self.chain.append("decisions.jsonl", {
                    "kind": "entries_halted", "date": day, "file": HALT_FILE, "reason": halt,
                    "note": "no new entry while %s exists in the engine's home; exits, the flatten and "
                            "the confirmation still run" % HALT_FILE,
                    "ts_et": stamp(now), "at": stamp(now)})
            return {}
        # the readiness gate, before any candidate is considered: no entry today unless today's
        # paper-account check passed. A refusal here is a logged reason, once per session, not a
        # silent skip - a silent skip is indistinguishable from "no signal today", which is how every
        # other guard in this file failed.
        day = str((self.state or {}).get("session_date") or now.strftime("%Y-%m-%d"))
        ready, why, marker = read_readiness(self.home, day)
        if not ready:
            # One pass says why, in both places refusals already live, and then the session is quiet:
            # `_entries` runs every minute and a blocked session runs 6.5 hours, so rejecting every
            # candidate every minute would turn one refusal into hundreds of duplicate lines and bury
            # the reason it exists to surface.
            if (self.state or {}).get("readiness_refused") != day:
                self.state["readiness_refused"] = day
                self.chain.append("decisions.jsonl", {
                    "kind": "entries_blocked", "reason": why, "date": day,
                    "marker": READINESS_MARKER % day,
                    "tree_hash": (marker or {}).get("tree_hash"),
                    "account_id": (marker or {}).get("account_id"),
                    "checked_at": (marker or {}).get("checked_at"),
                    "note": "no entry until this session's paper-account check has passed; the marker "
                            "is written on pass only, so absence is the refusal",
                    "at": stamp(now)})
                # and one rejection per candidate on the same first pass, so rejections.jsonl - where
                # every other refusal in this engine is recorded - names the reason too
                for sig in (sigs or {}).values():
                    if sig.get("ready") and self._tradeable(sig.get("symbol")):
                        for acc in self.accounts.values():
                            self._reject(acc, sig, [why])
            return {}
        if (self.state or {}).get("readiness_refused") == day and self.state.get("readiness_opened") != day:
            # SPEC v11 §7.15: the check retries by itself, so a gate that refused at 09:39 can open
            # later the same day. Said once, so the log shows the minute entries became possible.
            self.state["readiness_opened"] = day
            self.chain.append("decisions.jsonl", {
                "kind": "entries_unblocked", "date": day, "marker": READINESS_MARKER % day,
                "checked_at": (marker or {}).get("checked_at"),
                "note": "today's paper-account check passed after the gate had refused; entries "
                        "are allowed from this minute",
                "at": stamp(now)})
        self.state["readiness"] = {"date": day, "tree_hash": (marker or {}).get("tree_hash"),
                                   "account_id": (marker or {}).get("account_id"),
                                   "checked_at": (marker or {}).get("checked_at"),
                                   "note": "tree_hash recorded, not compared: the check and the "
                                           "engine do not share a recipe for it yet"}
        cands = [s for s in sigs.values()
                 if s.get("ready") and self._tradeable(s["symbol"])]
        cands.sort(key=lambda s: -(s.get("rel_strength") or 0))
        entered = {}
        for name, acc in self.accounts.items():
            if acc.halted:
                continue
            for sig in cands:
                sym = sig["symbol"]
                if sym in acc.open_symbols():
                    continue
                ok, why = self._assets_ok(sym)
                if not ok:
                    self._reject(acc, sig, [why])
                    continue
                if sym in acc.stopped and rules.get("no_reentry_after_stop", True):
                    self._reject(acc, sig, ["no_reentry_after_stop"])
                    continue
                if acc.blocked.get(sym) and self._mins_since(acc.blocked[sym], now) < int(rules.get("cooldown_minutes", 30)):
                    self._reject(acc, sig, ["cooldown_30m"])
                    continue
                if len(acc.open_symbols()) >= int(rules.get("max_positions", 2)):
                    self._reject(acc, sig, ["max_positions"])
                    continue
                # the decision quote (SPEC v06 §4, CL-10): the last quote at or before the candle's
                # close plus the latency from that close to the order being sent, through the strict
                # door (no quote, crossed, older than 5 s on the exchange timestamp)
                dq = self._decision_quote(sym, sig, now)
                if dq.get("refused"):
                    self._reject(acc, sig, [dq["reason"]])
                    continue
                ask = dq["ask"]
                # A2B-17: condition 1's execution half is judged on the quote that BUYS. `compute_signal`
                # tests the latest snapshot; the order is priced from the decision quote, which can be
                # seconds older - and a name whose decision ask was below the opening range was bought
                # anyway, at a limit under the breakout the rule is about. SPEC v06 §4 puts both
                # execution conditions on the decision quote.
                orh = sig.get("orh")
                if orh is not None and float(ask) <= float(orh):
                    self._reject(acc, sig, ["decision_ask_below_opening_range"])
                    continue
                qty, notional = acc.size_for(ask)
                if qty < 1:
                    self._reject(acc, sig, ["deployment_cap"])
                    continue
                sig["decision_quote"] = dq
                res = acc.enter(sym, ask, sig, qty)
                self.chain.append("decisions.jsonl", {
                    "kind": "entry_decision", "account": name, "symbol": sym, "qty": qty,
                    "decision_ask": ask, "limit_price": limit_price(ask, rules), "rank": sig.get("rank"),
                    "rel_strength": sig.get("rel_strength"), "conditions": sig.get("cond"),
                    "stop": res.get("stop"), "target": res.get("target"), "notional": round(notional, 2),
                    "ok": res.get("ok"), "reason": "opening-range breakout, 7/7 on a completed candle",
                    "decision_quote_ts": dq.get("quote_ts"), "decision_quote_age_sec": dq.get("age_sec"),
                    "decision_latency_sec": dq.get("latency_sec"),
                    "decision_latency_source": dq.get("latency_source")})
                if not res.get("ok") and res.get("reason") == "quote_stale_at_send":
                    self._reject(acc, sig, ["quote_stale_at_send"])
                if res.get("ok"):
                    e = acc.entries.setdefault(sym, {})
                    e.setdefault("decision_ask", ask)
                    e.setdefault("stop", res["stop"])     # the fill's levels replace these on the fill
                    e.setdefault("target", res["target"])
                    e.update({"qty": qty, "rank": sig.get("rank")})
                    if any(p.get("order_id") == res.get("order_id") for p in acc.pending):
                        if self.market is not None and hasattr(self.market, "start_tick_record"):
                            self.market.start_tick_record(sym, self.clock().timestamp() + float(
                                self.rules().get("entry_window_sec", 10)) + float(
                                self.rules().get("entry_post_window_sec", 60)) + 5)
                        accepted_at, minute_end = self._watcher_window(res.get("accepted_ts"), now)
                        self.watcher.watch(
                            res["order_id"], sym, res["limit_price"], ask,
                            accepted_at=accepted_at, minute_end=minute_end,
                            status=lambda oid, c=acc: c.read_order(oid)[0],
                            cancel=lambda oid, c=acc: c.client.delete("/v2/orders/%s" % oid),
                            market=self.market, minute=now.strftime("%H:%M"))
                        second = res.get("second")
                        if second and any(p.get("order_id") == second["order_id"] for p in acc.pending):
                            # B's second half is its own order and gets its own ten seconds from its own
                            # acceptance; without this it rests with time_in_force day until 15:50 and
                            # can fill at 11:00 at a limit derived from the 09:39 ask
                            s_accepted, s_minute_end = self._watcher_window(second.get("accepted_ts"), now)
                            self.watcher.watch(
                                second["order_id"], sym, second["limit_price"], ask,
                                accepted_at=s_accepted, minute_end=s_minute_end,
                                status=lambda oid, c=acc: c.read_order(oid)[0],
                                cancel=lambda oid, c=acc: c.client.delete("/v2/orders/%s" % oid),
                                market=self.market, tag={"account": name, "half": 2},
                                minute=now.strftime("%H:%M"))
                    entered.setdefault(name, []).append(sym)
        # divergence: A took a trade B could not, because B's runner holds a slot
        a, b = self.accounts.get("A"), self.accounts.get("B")
        if a and b:
            for sym in entered.get("A", []):
                if sym not in entered.get("B", []):
                    d = {"symbol": sym, "t": stamp(now), "account_with": "A", "account_without": "B",
                         "reason": "B had no free slot (its second half holds one)" if len(b.open_symbols()) >= 2 else "B could not enter",
                         "rule": "logged as a divergence whenever B is holding a second half and A can take a signal B cannot"}
                    a.divergences.append(d)
                    self.chain.append("decisions.jsonl", dict(d, kind="divergence"))
        return entered

    def _register_missed(self, now, sigs, entered=None):
        """A2B-24: every account's cancelled-unfilled entries join the missed-order book.

        Called from the cycle, not from `_entries`: that function returns early when the entry window is
        closed or the readiness gate refuses, and a cancellation first visible at 15:31 was therefore
        never registered. A miss is a fact about the day whether or not the engine was still allowed to
        enter when it was noticed.
        """
        a_taken = (entered or {}).get("A") or []
        registered = 0
        for acc in self.accounts.values():
            for rec in list(getattr(acc, "missed", []) or []):
                # a wider limit would have taken a slot, so the trade that took it is displaced
                if a_taken:
                    weakest = min(a_taken, key=lambda x: (sigs.get(x) or {}).get("rel_strength") or 0)
                    rec["displaced"] = weakest
                self.missed.register(rec, now, self.market, self._windows())
                registered += 1
            acc.missed = []
        return registered

    def _reject(self, acc, sig, why):
        self.chain.append("rejections.jsonl", {"account": acc.name, "symbol": sig["symbol"],
                                               "rank": sig.get("rank"), "score": sig.get("score"),
                                               "failed": why, "ask": sig.get("ask"),
                                               "spread_pct": sig.get("spread_pct"),
                                               "stock_gain": sig.get("stock_gain"),
                                               "qqq_gain": sig.get("qqq_gain")})

    def _mins_since(self, value, now):
        """Minutes since the cooldown stamp, seconds included when the stamp carries them.

        EA-50: the stamp was "%H:%M" and this subtracted whole minutes, so an exit at 10:00:59 blocked
        until 10:30:00 - 29m01s - and a cooldown that is 29 seconds short is not the 30 minutes the
        rule states. Old "%H:%M" stamps still in a state file are read the old way.
        """
        try:
            ts = marketdata.parse_iso(value)
        except Exception:
            ts = None
        if ts is not None:
            try:
                return (now - ts).total_seconds() / 60.0
            except Exception:
                return 10 ** 6
        try:
            h, m = [int(x) for x in str(value).split(":")]
            return (now.hour * 60 + now.minute) - (h * 60 + m)
        except Exception:
            return 10 ** 6

    # ---------------------------------------------------------------- paired ledger
    def _ledger_observe(self, now, sigs, force_flat):
        a, b = self.accounts.get("A"), self.accounts.get("B")
        if a:
            for sym, e in list(a.entries.items()):
                if not e.get("decision_ask") or not e.get("qty"):
                    continue
                # A2B-35: a pair is one REAL entry, and `entries[sym]` exists from the decision - the
                # order is accepted, nothing has filled. Registering there gave a pair to an order
                # that then cancelled unfilled: zero pending orders, one open pair, and a missed order
                # contributing a modelled result. `entry` is written by the fill, so this waits for it.
                if not e.get("entry"):
                    continue
                key = "%s-%s" % (sym, stamp(now).replace(":", "").replace(" ", "-"))
                if any(v["symbol"] == sym for v in self.ledger.open.values()):
                    continue
                reg_bars = self.market.bars_for(sym) if self.market else []
                reg_bar = next((x for x in reversed(reg_bars) if x), {}) or {}
                self.ledger.register(sym, e["decision_ask"], e["qty"], e.get("rank"), stamp(now),
                                     e.get("stop") or entry_levels(e["decision_ask"], self.rules())[0],
                                     e.get("target") or entry_levels(e["decision_ask"], self.rules())[1],
                                     fill_a=e.get("entry"),
                                     fill_b=((b.entries.get(sym) or {}).get("entry") if b else None),
                                     # A2B-36: this bar closed before the order was sent
                                     entry_bar_ts=reg_bar.get("t"))
        for sym in {v["symbol"] for v in list(self.ledger.open.values())}:
            snap = self.market.snapshot(sym) if self.market else {}
            sig = sigs.get(sym) or {}
            age = sig.get("bar_age_sec")
            close = sig.get("bar_c") if (age is not None and 0 <= float(age) <= 180) else None
            # the completed minute bar itself: its open is the gap fill and its low and high are the
            # prints that decide a trigger (SPEC v06 §7, CL-15). The snapshot's last trade is one
            # print at the moment of evaluation and would miss a stop the minute touched.
            bars = self.market.bars_for(sym) if self.market else []
            last_bar = bars[-1] if bars else {}
            self.ledger.observe(sym, now.strftime("%H:%M"), snap.get("bid"), snap.get("last"),
                                sig.get("ema9"), sig.get("vwap"), force_flat=force_flat, close=close,
                                bar_open=last_bar.get("o"), bar_low=last_bar.get("l"),
                                bar_high=last_bar.get("h"),
                                # A2B-36: which minute this bar is, so the ledger can refuse one that
                                # closed before the trade was registered
                                bar_ts=last_bar.get("t"))
        if force_flat:
            self.ledger.force_close_all(now.strftime("%H:%M"))

    # ---------------------------------------------------------------- mark and publish
    def _latency(self, now):
        """p50, p95 and max per minute. Only entry-window minutes can make a minute untrustworthy.

        SPEC v06 §10: p95 above 500 ms marks a minute untrustworthy, and only minutes inside the real
        entry window decide anything. Pre-market minutes are recorded and never used to decide.
        """
        if self.market is None or not hasattr(self.market, "latency"):
            return None
        data = self.cfg.get("data") or {}
        session = self.cfg.get("session") or {}
        warn = float(data.get("latency_p95_warn_ms", 500))
        start = session.get("entry_window_start", "09:39")
        end = signals.entry_end_hhmm((self.state or {}).get("flat_by")
                                     or session.get("flat_by", "15:50"))
        rep = marketdata.latency_report(self.market.latency, warn)
        entry_minutes = [m for m in rep["per_minute"] if start <= m <= end]
        rep["entry_window_minutes"] = sorted(entry_minutes)
        rep["untrustworthy_minutes"] = [m for m in entry_minutes
                                        if (rep["per_minute"][m].get("p95") or 0) > warn]
        rep["premarket_minutes"] = sorted(m for m in rep["per_minute"] if m < "09:30")
        rep["decides"] = "only entry-window minutes; pre-market figures are a check"
        cur = rep["per_minute"].get(now.strftime("%H:%M")) or {}
        phase = "premarket" if now.strftime("%H:%M") < "09:30" else (
            "entry_window" if start <= now.strftime("%H:%M") <= end else "outside_entry_window")
        self.chain.append("system.jsonl", {"event": "latency", "minute": now.strftime("%H:%M"),
                                           "p50_ms": cur.get("p50"), "p95_ms": cur.get("p95"),
                                           "max_ms": cur.get("max"), "n": cur.get("n"),
                                           "warn_ms": warn, "phase": phase,
                                           "counts_for_judgement": phase == "entry_window",
                                           "over_warn": rep["untrustworthy_minutes"]})
        self.state["latency"] = rep
        return rep

    def premarket_check(self, now=None):
        """The 07:00 ET start: a connectivity and clock check whose figures decide nothing.

        Pre-market trading is far thinner than the open, so its latency looks good and would mislead.
        This records that the stream connects, that the clock agrees with the exchange timestamps, and
        that messages flow, and it marks every figure it produces as not deciding anything.
        """
        now = now or self.clock()
        market = self.market
        rep = {"event": "premarket_check", "at": stamp(now), "start": (self.cfg.get("session") or {}).get(
            "premarket_check_at", "07:00"), "connected": bool(getattr(market, "last_message_at", None)),
            "messages": {"trades": getattr(market, "trades_seen", 0),
                         "quotes": getattr(market, "quotes_seen", 0)},
            "first_quote_ts": getattr(market, "first_quote_ts", None),
            "clock_skew_s": None, "figures_decide_nothing": True,
            "rule": "the pre-market run is a connectivity and clock check; its latency is logged and "
                    "never used to decide anything"}
        if getattr(market, "first_quote_ts", None) and getattr(market, "now_fn", None):
            try:
                rep["clock_skew_s"] = round((market.now_fn() - marketdata.parse_iso(market.first_quote_ts)
                                             ).total_seconds(), 3)
            except Exception:
                pass
        self.chain.append("system.jsonl", rep)
        return rep

    # ---------------------------------------------------------------- the post-close payload
    def _close_confirmation(self, now):
        """What the record says about this session's close, and nothing inferred from the clock.

        A2B-51: the page's market word was `force_flat` alone, so it said CLOSING from 15:50 whether or
        not anything had been closed, and it never said the day was over even when the confirmation
        verified it. The only evidence that a session ended is the confirmation's own record, written by
        `confirm()` into `close_confirmation.json` for the session it belongs to. That file is its own
        record, not a field on the session state: the engine process rewrites state.json from memory
        every minute and would drop the field on its next write.
        """
        doc = load_json(os.path.join(self.home, "close_confirmation.json"), {}) or {}
        session_date = (self.state or {}).get("session_date")
        if not isinstance(doc, dict) or not doc:
            return {"state": "not_confirmed",
                    "reason": "the confirmation has not run for this session, so nothing says the "
                              "day is over"}
        if doc.get("session_date") and session_date and doc.get("session_date") != session_date:
            return {"state": "not_confirmed",
                    "reason": "the confirmation on record belongs to session %s, not %s"
                              % (doc.get("session_date"), session_date)}
        if doc.get("verified_flat"):
            return {"state": "confirmed", "reason": None, "at": doc.get("at"), "problems": []}
        problems = [p for p in (doc.get("problems") or []) if isinstance(p, dict)]
        first = problems[0] if problems else {}
        return {"state": "failed", "at": doc.get("at"), "problems": problems,
                "reason": "the confirmation did not verify flat: %s" % _problem_name(first)}

    def _market_word(self, now, force_flat=False):
        """The word both files carry, and the reason it is that word."""
        if not force_flat:
            return "OPEN", None
        conf = self._close_confirmation(now)
        if conf.get("state") == "confirmed":
            return "CLOSED", None
        return "CLOSING", conf.get("reason")

    def _signals_block(self, now, sigs, force_flat):
        """The page's signal list and where it came from.

        A2B-51: `close()` publishes with no signals, so the terminal payload blanked the list and the
        page lost the session's own last screen at the moment the day ended. A post-close publish now
        carries that screen with the asof it was published at and never recomputes it; a session that
        published nothing at all says so, instead of an empty list that reads like "nothing was ready".
        The rows are only ever the ones a cycle published - never a rejection row, never a near miss.
        """
        rows = [{k: sigs[s].get(k) for k in ("symbol", "rank", "score", "ready", "fail", "ask", "bid")}
                for s in sorted(sigs, key=lambda x: (self.ranks.get(x) or 999))[:120]]
        session_date = (self.state or {}).get("session_date")
        if rows:
            try:
                save_json(os.path.join(self.home, "signals_last.json"),
                          {"asof": stamp(now), "session_date": session_date, "rows": rows})
            except OSError as e:
                self.chain.append("system.jsonl", {"event": "signals_last_not_written",
                                                   "error": str(e)[:200]})
            return rows, {"signals_asof": stamp(now), "signals_state": "live",
                          "signals_recomputed": True, "signals_session_date": session_date}
        if not force_flat:
            # a mid-session cycle with nothing to show is this cycle's own answer, not something to
            # dress up with an older screen
            return [], {"signals_asof": stamp(now), "signals_state": "live_empty",
                        "signals_recomputed": True, "signals_session_date": session_date}
        last = load_json(os.path.join(self.home, "signals_last.json"), {}) or {}
        if isinstance(last, dict) and last.get("rows") and last.get("session_date") == session_date:
            return last["rows"], {
                "signals_asof": last.get("asof"), "signals_state": "carried",
                "signals_carried_from": last.get("asof"), "signals_recomputed": False,
                "signals_session_date": session_date,
                "signals_note": "the session's own last non-empty screen, carried with the asof it was "
                                "published at; nothing was recomputed after the close"}
        return [], {"signals_asof": None, "signals_state": "never_published",
                    "signals_recomputed": False, "signals_session_date": session_date,
                    "signals_note": "this session published no signals at all"}

    def publish_post_close(self, now=None):
        """The terminal payload, written by the confirmation.

        The engine's own cycle publishes the last minute it trades; the confirmation is the only thing
        that knows the day is over, so it is the thing that writes the terminal state. The heartbeat is
        updated in place rather than rewritten: its `pid` and `at` belong to the process that is alive,
        and a confirmation process writing its own would make the watchdog read a dead pid.
        """
        now = now or self.clock()
        word, why = self._market_word(now, True)
        hb_path = os.path.join(self.home, "heartbeat.json")
        hb = load_json(hb_path, {}) or {}
        if isinstance(hb, dict) and hb.get("at"):
            hb.update({"market": word, "market_reason": why, "close_confirmed": word == "CLOSED"})
            save_json(hb_path, hb)
        rep = self.chain.report(tail=True)
        payload = portal.build_payload(self.home, files=self.cfg.get("log_files") or [], report=rep)
        rows, meta = self._signals_block(now, {}, True)
        payload["signals"] = rows
        payload.update(meta)
        payload["market"] = word
        payload["market_reason"] = why
        payload["close_confirmed"] = word == "CLOSED"
        save_json(os.path.join(self.home, "portal_live.json"), payload)
        return payload

    def _mark_and_publish(self, now, sigs, force_flat):
        for acc in self.accounts.values():
            acc.refresh()
        # L28: the cycle verifies what it wrote since the last one, not the whole day. At 74,700
        # records a full report took ~30 s on the box, which is past the cycle's own minute; the full
        # verification stays at pre-open, at the 15:52 confirmation and in `monday.engine verify`.
        rep = self.chain.report(tail=True)
        if not rep["ok"]:
            self.chain.append("system.jsonl", {"event": "chain_broken", "detail": rep.get("error"),
                                               "action": "the cycle continues and the portal reports verified false"})
        feed_age = None
        if self.market is not None and self.market.last_message_at:
            feed_age = round((now - self.market.last_message_at).total_seconds(), 1)
        last_quote = None
        last_bar = None
        self.write_heartbeat(now, rep=rep, force_flat=force_flat)
        # A2B-40: the state file is written BEFORE the page payload is built. `portal.build_payload`
        # reads state.json from disk, and it used to run one line above this cycle's save, so the page
        # described the previous cycle: a heartbeat and a portal file that both looked current could
        # disagree about whether an account had halted, and the account projection was a minute old.
        self.save_state(now)
        # GR-20: the cycle's own tail report, not a second full verification inside the loop
        payload = portal.build_payload(self.home, files=self.cfg.get("log_files") or [], report=rep)
        rows, meta = self._signals_block(now, sigs, force_flat)
        payload["signals"] = rows
        payload.update(meta)
        # the page's word is the heartbeat's word, from the same call, so the two files cannot disagree
        word, why = self._market_word(now, force_flat)
        payload["market"] = word
        payload["market_reason"] = why
        payload["close_confirmed"] = word == "CLOSED"
        save_json(os.path.join(self.home, "portal_live.json"), payload)
        for name, acc in self.accounts.items():
            self.chain.append("equity.jsonl", {"account": name, "equity": round(acc.equity, 2),
                                               "cash": round(acc.cash, 2), "realized": round(acc.realized, 2),
                                               "positions": len(acc.positions), "minute": now.strftime("%H:%M")})

    # ---------------------------------------------------------------- the close
    def close(self, now=None):
        """15:50: cancel every order, wait for confirmation, close every position in both accounts."""
        now = now or self.clock()
        self._measure_decision_latency(now)
        out = {}
        for name, acc in self.accounts.items():
            # EA-14: adopt BEFORE the cancel. A close is usually a process of its own, and it starts
            # with an empty `pending`, so without this the cancel cancels nothing, the exit cannot see
            # a buy that may still fill, and the sell goes out around it recording nothing - a clean
            # record that only looks clean.
            acc.adopt_open_orders()
            out[name] = acc.flatten_all("flat_by_1550")
        self.books.on_minute(now, [], self.market, force_flat=True)
        self.missed.on_minute(now, self.market, force_flat=True, signals={}, windows=self._windows())
        self._shadow_cycle(now, {}, True)
        self.ledger.force_close_all(now.strftime("%H:%M"))
        # GR-7's backstop reads these records by the day their `ts_et` names, and these two were the
        # only records in decisions.jsonl that carried none: `chain.append` fills `ts_et` from `ts`,
        # and this record had neither, so it was stamped with an empty string. Every close_1550 ever
        # written therefore looked like today's, and the backstop - the last guard between a failed
        # flatten and a position held overnight - went quiet from the second session on.
        self.chain.append("decisions.jsonl", {"kind": "close_1550",
                                              "ts_et": stamp(now), "ts": stamp(now),
                                              "flat_by": (self.state or {}).get("flat_by")
                                              or (self.cfg.get("session") or {}).get("flat_by", "15:50"),
                                              "session_hours": (self.state or {}).get("session_hours"),
                                              "at": now.strftime("%H:%M"), "accounts": {
            # `positions_left` is what the last SUCCESSFUL read left, and an empty list is
            # indistinguishable from "never read": with every broker call answering 500 the record
            # said {"positions_left": 0} and the backstop's payload check was satisfied by exactly
            # the failure it exists to catch. The record now says whether it could see the broker.
            n: {"closed": len(v), "positions_left": len(a.positions), "pending_left": len(a.pending),
                "positions_ok": bool(getattr(a, "positions_ok", False)),
                "read_ok": bool(getattr(a, "positions_ok", False))}
            for (n, v), a in zip(out.items(), self.accounts.values())}})
        self._flush_ticks()
        self._mark_and_publish(now, {}, True)
        return out

    def confirm(self, now=None):
        """15:52: is the day actually over? Broker flatness and the ledger are two different answers.

        The engine's own memory is not evidence: `pending` is what it believes, and an order it has
        forgotten cannot appear in it. So the broker is asked for every order it still considers live.
        But the book is not thrown away either: a pending order that the broker no longer lists may
        have FILLED, and dropping it on a flat snapshot loses that trade from the books for good.

        So this reads first, decides nothing while any read is incomplete, and only then reconciles:
          1. every account is read - positions, the broker's live orders, and each pending order by
             its own id - with nothing changed;
          2. if any of those reads failed, the confirmation fails and NOTHING is mutated, so one
             unreadable account cannot leave the other one half-reconciled;
          3. with complete reads, each account reconciles its book from those reads, with no cancels:
             a pending order the broker reports terminal is booked as the trade it is, and one the
             broker cannot answer for stays pending and is named as unresolved.
        `broker_flat` and `ledger_clean` are reported separately; the confirmation passes only when
        both hold for every account.
        """
        now = now or self.clock()
        ev = {}
        for name, acc in self.accounts.items():
            acc.refresh()
            e = {"positions_ok": bool(getattr(acc, "positions_ok", True)),
                 "positions": [p.get("symbol") for p in (acc.positions or [])],
                 "orders_ok": None, "orders": [], "orders_error": None,
                 "pending": [p.get("order_id") for p in acc.pending], "reads": {}}
            ok, rows, err = accounts_mod.broker_open_orders(acc.client)
            e["orders_ok"] = bool(ok)
            if not ok:
                e["orders_error"] = err
            else:
                e["orders"] = [{"id": o.get("id"), "symbol": o.get("symbol"), "side": o.get("side"),
                                "type": o.get("type"), "status": o.get("status")} for o in rows]
            for p in list(acc.pending):
                o, code = acc.read_order(p.get("order_id"))
                e["reads"][p.get("order_id")] = {"status": (o or {}).get("status"), "http": code}
            ev[name] = e

        problems = []
        for name, e in ev.items():
            if not e["positions_ok"]:
                problems.append({"account": name, "error": "positions_unreadable",
                                 "detail": "the /v2/positions read failed, so an empty list here would "
                                           "be the engine's last memory, not the broker's answer"})
            if e["positions"]:
                problems.append({"account": name, "positions": e["positions"]})
            if not e["orders_ok"]:
                problems.append({"account": name, "error": "orders_unreadable", "detail": e["orders_error"]})
            elif e["orders"]:
                problems.append({"account": name, "class": "unresolved_broker_orders",
                                 "broker_orders": e["orders"]})
        complete = all(e["positions_ok"] and e["orders_ok"] for e in ev.values())
        broker_flat = {name: bool(e["positions_ok"] and not e["positions"]
                                  and e["orders_ok"] and not e["orders"]) for name, e in ev.items()}

        if complete:
            for name, acc in self.accounts.items():
                acc.confirming = True                # a confirmation books what is there, posts nothing
                acc.suppressed_protection = []       # this run's exposure only, not last run's
                try:
                    acc.reconcile(cancel=False)      # books the fills it can see, cancels nothing
                finally:
                    acc.confirming = False
            ledger = {name: [p.get("order_id") for p in acc.pending] for name, acc in self.accounts.items()}
        else:
            # a partial view is not a reason to change the book: it is a reason to say so and stop
            ledger = {name: e["pending"] for name, e in ev.items()}
        for name, ids in ledger.items():
            if ids:
                problems.append({"account": name, "class": "unresolved_ledger_orders", "pending": ids})

        rec = {"kind": "close_confirmed" if not problems else "close_confirmation_failed",
               "ts_et": stamp(now), "ts": stamp(now), "at": stamp(now),
               "session_date": (self.state or {}).get("session_date"),
               "verified_flat": not problems,
               "broker_flat": broker_flat, "ledger_clean": {n: not ids for n, ids in ledger.items()},
               "reads_complete": complete, "ledger": ledger,
               "order_reads": {name: e["reads"] for name, e in ev.items()},
               "problems": problems,
               "positions": {n: len(a.positions) for n, a in self.accounts.items()},
               "pending": {n: len(a.pending) for n, a in self.accounts.items()}}
        rec["exposure"] = {name: list(getattr(acc, "suppressed_protection", []) or [])
                           for name, acc in self.accounts.items()}
        rec["exposure"] = {k: v for k, v in rec["exposure"].items() if v}
        for name, items in rec["exposure"].items():
            for it in items:
                problems.append({"account": name, "class": "position_unprotected_no_order_posted",
                                 "symbol": it.get("symbol"), "qty": it.get("qty"),
                                 "watched_legs": it.get("watched"),
                                 "detail": "the confirmation found this position without a protective "
                                           "order and did not post one; nothing else may run before the "
                                           "next session, so this is exposure, not a tidy-up"})
        if rec["exposure"]:
            rec["kind"] = "close_confirmation_failed"
            rec["verified_flat"] = False
        removal_failed = False
        if problems:
            # A sidecar from an earlier pass must never outlive a new failure: two records can carry
            # the same second, so the stamp comparison alone cannot tell them apart. If it cannot be
            # removed - a refused unlink, a permission, a race - the fact goes to its own marker file,
            # because the reader must refuse to clear on it and system.jsonl is not what a person acts
            # on. The marker is written only after this failure's own record and alert are on disk: a
            # home that is read-only, full or permission-broken is what makes these writes fail
            # together, and the alert is the one write that must not lose.
            sidecar = os.path.join(self.home, "alert_1552.superseded.json")
            if os.path.exists(sidecar):
                try:
                    os.remove(sidecar)
                except OSError as e:
                    self.chain.append("system.jsonl", {"event": "superseded_sidecar_not_removed",
                                                       "error": str(e)[:200], "alert": True})
            removal_failed = os.path.exists(sidecar)
        self.chain.append("decisions.jsonl", rec)
        if problems:
            save_json(os.path.join(self.home, "alert_1552.json"), rec)
            if removal_failed:
                # The sidecar survived the attempt. This write is last and guarded, so a home that
                # cannot take it still keeps the alert above. The fact cannot live on the alert: it is
                # an audit record, and a flag written into it could never be taken off again, which
                # makes an alert that can never clear - noise a person learns to ignore.
                try:
                    save_json(os.path.join(self.home, "alert_1552.removal_failed.json"),
                              {"event": "superseded_sidecar_removal_failed", "at": stamp(now),
                               "sidecar": "alert_1552.superseded.json",
                               "alert_ts": rec.get("ts"), "session_date": rec.get("session_date")})
                except OSError as e:
                    try:
                        self.chain.append("system.jsonl", {
                            "event": "removal_failed_marker_not_written", "error": str(e)[:200],
                            "alert": True})
                    except OSError:
                        pass                 # the alert is on disk; nothing here may cost it
        else:
            # Only a later confirmation that VERIFIES FLAT can clear an earlier failure, and it says
            # which alert it clears - the session it belongs to and the stamp of the alert it read.
            # A later failure writes its own alert, so an old supersession cannot silence it: the
            # sidecar's stamp no longer matches the alert on disk.
            prior = os.path.join(self.home, "alert_1552.json")
            if os.path.exists(prior):
                try:
                    prior_doc = load_json(prior, {}) or {}
                except Exception:
                    prior_doc = {}
                sup = {"ts_et": stamp(now), "ts": stamp(now), "at": stamp(now),
                       "supersedes": "alert_1552.json",
                       "superseded_alert_ts": prior_doc.get("ts") or prior_doc.get("ts_et"),
                       "superseded_session_date": prior_doc.get("session_date"),
                       "session_date": (self.state or {}).get("session_date"),
                       "verified_flat": True}
                a_session = prior_doc.get("session_date")
                s_session = (self.state or {}).get("session_date")
                if a_session and s_session and a_session != s_session:
                    self.chain.append("decisions.jsonl", dict(
                        sup, kind="close_confirmation_cross_session",
                        rule="this run verified flat in a different session from the alert it found: no "
                             "supersession is written, and the earlier alert stands until its own "
                             "session clears it"))
                else:
                    # this pass can now clear the alert: the marker that made the reader refuse goes
                    marker = os.path.join(self.home, "alert_1552.removal_failed.json")
                    if os.path.exists(marker):
                        try:
                            os.remove(marker)
                        except OSError as e:
                            self.chain.append("system.jsonl", {
                                "event": "removal_failed_marker_not_cleared", "error": str(e)[:200],
                                "alert": True})
                    sup["kind"] = "close_confirmation_supersedes"
                    sup["rule"] = ("a newer confirmation for the same session that verifies flat clears "
                                   "the earlier failure for a reader, and the earlier record is left in "
                                   "place")
                    self.chain.append("decisions.jsonl", sup)
                    save_json(os.path.join(self.home, "alert_1552.superseded.json"), sup)
        # A2B-51: the terminal state is this record. The confirmation writes what it found, in its own
        # file, and republishes: the page then says CLOSED only when the day is actually over, and a
        # failed confirmation says CLOSING with the reason instead of falling silent.
        try:
            save_json(os.path.join(self.home, "close_confirmation.json"),
                      {"session_date": rec.get("session_date"), "kind": rec.get("kind"),
                       "verified_flat": bool(rec.get("verified_flat")), "at": rec.get("ts"),
                       "problems": [{k: p.get(k) for k in ("class", "error", "account", "symbol",
                                                          "positions", "pending", "broker_orders",
                                                          "detail")
                                     if p.get(k) is not None}
                                    for p in (rec.get("problems") or [])][:20]})
        except OSError as e:
            self.chain.append("system.jsonl", {"event": "close_confirmation_not_written",
                                               "error": str(e)[:200], "alert": True})
        try:
            self.publish_post_close(now)
        except Exception as e:
            # the record above is the evidence; a page that could not be written is not a reason to
            # lose the confirmation
            self.chain.append("system.jsonl", {"event": "post_close_publish_failed",
                                               "error": str(e)[:200], "alert": True})
        # PS1: the day's record outlives PT_HOME. `current` is one directory every session overwrites,
        # and the performance view reads one directory per day under the sessions root, so the
        # confirmation - the step that ends the day - files the day's payload there.
        self.last_archive = self.archive_session(rec.get("session_date"))
        return rec

    def archive_session(self, day):
        """File the day's record under `<sessions root>/<day>/` (monday/archive.py). Never raises:
        a failed archive is recorded, and it is not a reason to lose the confirmation."""
        if getattr(self, "state_write_ok", True) is False:
            res = {"day": day, "archived": False,
                   "reason": "this process could not load the session's state, so its payload is not "
                             "the day's record"}
        else:
            try:
                res = archive.archive_session(self.home, day)
            except Exception as e:                           # noqa: BLE001 - recorded, never raised
                res = {"day": day, "archived": False, "error": "%s: %s" % (type(e).__name__, e)}
        event = ("session_archived" if res.get("archived")
                 else "session_archive_failed" if res.get("error") else "session_archive_skipped")
        rec = dict(res, event=event)
        if res.get("error"):
            rec["alert"] = True
        try:
            self.chain.append("system.jsonl", rec)
        except Exception:                                    # noqa: BLE001
            pass
        return res

    # ---------------------------------------------------------------- volume baseline
    def _ranking_minutes(self, client, tickers, now, spec):
        """The pre-open's read of the pool's prior-session minutes, for the ranking and the baseline.

        RK: one read feeds both, so a read that fails is refused exactly as the volume baseline's
        own read is refused: the same `vol_baseline_failed` record, the same state keys, the same
        refusal. A session never ranks on part of the pool.
        """
        if client is None:
            self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "no_data_client",
                                               "alert": True,
                                               "error": "no data client is attached, so the prior "
                                                        "sessions' minutes cannot be read",
                                               "rule": "a baseline that cannot be read refuses the "
                                                       "session; it is never an empty baseline"})
            self.state["vol_base"] = {}
            self.state["vol_baseline_refused"] = "no_data_client"
            self._mark_refused("vol_baseline_incomplete: no data client")
            raise marketdata.BaselineUnavailable("no data client for the ranking and the baseline")
        try:
            return self._read_session_minutes(client, tickers, now, self._minute_window_days(),
                                              max(1, int(spec.get("symbol_batch", 25))))
        except marketdata.BarsTruncated as e:
            self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "incomplete_read",
                                               "error": str(e), "pages": getattr(e, "pages", None),
                                               "collected": len(getattr(e, "collected", {}) or {}),
                                               "alert": True,
                                               "rule": "a read that does not finish is a failure: no "
                                                       "ranking and no baseline on part of the pool"})
            self.state["vol_base"] = {}
            self.state["vol_baseline_refused"] = str(e)
            self._mark_refused("vol_baseline_incomplete: %s" % e)
            raise marketdata.BaselineUnavailable(str(e))
        except Exception as e:                      # noqa: BLE001 - every failure refuses the session
            self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "unreadable",
                                               "error": str(e), "alert": True,
                                               "rule": "no prior-session minutes, no ranking and no "
                                                       "baseline: the session is refused"})
            self.state["vol_base"] = {}
            self.state["vol_baseline_refused"] = str(e)
            self._mark_refused("vol_baseline_unreadable: %s" % e)
            raise marketdata.BaselineUnavailable(str(e))

    def _minute_window_days(self):
        """Calendar days the pre-open's minute read covers: enough for the volume baseline's sessions."""
        spec = self.cfg.get("vol_baseline") or {}
        sessions_needed = max(int((self.rules()).get("vol_lookback_days", 20)),
                              int((self.cfg.get("universe") or {}).get("liquidity_lookback_sessions", 20)))
        margin = int(spec.get("session_margin", 5))
        days = int(spec.get("days") or 0)
        if days <= 0:
            days = int(math.ceil((sessions_needed + margin) * 7.0 / 5.0)) + 2
        return days

    def _read_session_minutes(self, client, names, now, days, batch):
        """The prior sessions' one-minute bars for `names`, cut to each session's own hours (B4).

        Read in symbol batches (GR-5) with `strict`, so a page that fails is a failure and never a
        partial read. The result is kept for the day: the 09:20 ranking (RK) and the volume baseline
        read the same minutes once. Returns (rows by symbol, {session date: close}).
        """
        day = now.strftime("%Y-%m-%d")
        cache = getattr(self, "_session_minutes", None)
        if cache and cache.get("day") == day and cache.get("days") == days \
                and cache.get("client") is client and set(names) <= set(cache["rows"]):
            return {k: cache["rows"][k] for k in names}, cache["closes"]
        start = (now - timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        rows = {sym: [] for sym in names}
        for i in range(0, len(names), batch):
            part = names[i:i + batch]
            # PAGECAP: the cap is sized from this read's own window, not the fixed 50 pages, which a
            # 25-name batch of extended-hours minutes outgrew on a 26-session window (16 Dec 2026)
            got = marketdata.fetch_bars(client, part, start,
                                        feed=(self.cfg.get("data") or {}).get("feed", "sip"),
                                        log=self.chain.append, adjustment="split", strict=True,
                                        max_pages=marketdata.pages_for_window(len(part), days))
            for sym, rs in got.items():
                rows.setdefault(sym, []).extend(rs)
        # B4 (§2.7): only minutes inside each session's own calendar hours feed the ranking, the
        # baseline and k. A half day's tape runs on past 13:00 on post-close prints. A calendar that
        # cannot be read refuses like any other read that fails: guessing 16:00 is exactly wrong on
        # the days it matters.
        closes = marketdata.session_closes(client, (now - timedelta(days=days)).strftime("%Y-%m-%d"),
                                           now.strftime("%Y-%m-%d"))
        rows = signals.within_sessions(rows, closes)
        self._session_minutes = {"day": day, "days": days, "rows": rows, "closes": closes,
                                 "client": client}
        return {k: rows.get(k, []) for k in names}, closes

    def _build_vol_baseline(self, now):
        """Same-minute 20-session average volume, built once per session and cached.

        At 190 names this is the heaviest read of the day (about 1.5 million one-minute bars at 20
        sessions), which is why it runs before the open and why the result is written to state.json.
        A failure is logged and leaves the baseline empty: c5 then cannot hold, so no name trades on
        a volume reference that was never built.
        """
        spec = self.cfg.get("vol_baseline") or {}
        if spec.get("build") is False:
            self.state["vol_base"] = self.state.get("vol_base") or {}
            return self.state["vol_base"]
        if spec.get("provided"):
            self.state["vol_base"] = spec["provided"]
            return self.state["vol_base"]
        if self.state.get("vol_base"):
            return self.state["vol_base"]
        client = self._data_client()
        if client is None:
            # GR-5: no data client is a refusal with an alert, not a quiet empty baseline. An empty
            # baseline makes condition 5 impossible for every name, so the session trades nothing and
            # says nothing - the same silent partial baseline this finding is about.
            self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "no_data_client",
                                               "alert": True,
                                               "error": "no data client is attached, so the baseline "
                                                        "cannot be read",
                                               "rule": "a baseline that cannot be read refuses the "
                                                       "session; it is never an empty baseline"})
            self.state["vol_base"] = {}
            self.state["vol_baseline_refused"] = "no_data_client"
            self._mark_refused("vol_baseline_incomplete: no data client")
            raise marketdata.BaselineUnavailable("no data client for the volume baseline")
        # A calendar count that happens to equal the session requirement is a coincidence, not a rule.
        # `days: 30` was the default and `vol_lookback_days` is 20, and 30 calendar days hold 19
        # sessions when the window opens on a Monday after a holiday - so `baseline_over_sessions`
        # returned None for every minute of every name, condition 5 could never hold, and the session
        # traded nothing while logging `names_with_full_baseline: 0` and no alert.
        sessions_needed = int((self.rules()).get("vol_lookback_days", 20))
        margin = int(spec.get("session_margin", 5))
        # five sessions per seven calendar days, plus a weekend of slack for a holiday inside it; one
        # window for the ranking's read and this one, so the pre-open's minutes are reused (RK)
        days = self._minute_window_days()
        start = (now - timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        # GR-5: the read is done in symbol batches small enough to finish. One request for 190 names
        # over 30 days is about 1.5 million one-minute bars; Alpaca applies `limit` across the whole
        # request and sorts by symbol, so a single read ended on its page cap after about a third of
        # the pool, and every name after the cut had no baseline at all - condition 5 could never
        # pass for it, so it never traded, and the name at the cut was judged against a partial
        # window. A batch that cannot finish is a failure, never a partial baseline.
        names = list(self.tradeable) + list(self.shadow_names)
        batch = max(1, int(spec.get("symbol_batch", 25)))
        rows = {}
        try:
            # RK: the pre-open already read these minutes to rank the pool; the same read is used here
            # rather than a second one, so the ranking and the baseline see the same tape.
            rows, closes = self._read_session_minutes(client, names, now, days, batch)
            self.state["vol_baseline_half_days"] = sorted(d for d, c in closes.items() if c < "16:00")
            lookback = int((self.rules()).get("vol_lookback_days", 20))
            sessions_seen = {}
            for sym, rs in rows.items():
                dayset = set()
                for b in rs:
                    t = signals.bar_dt(b)
                    if t is not None:
                        dayset.add(t.strftime("%Y-%m-%d"))
                sessions_seen[sym] = len(dayset)
            self.state["vol_baseline_sessions"] = sessions_seen
            self.state["vol_baseline_lookback"] = lookback
            self.state["vol_baseline_names_full"] = sorted(
                s for s, n in sessions_seen.items() if n >= lookback)
            base = signals.build_vol_baseline(rows, lookback)
            # `base` is per symbol, so it is truthy even when every symbol's minute map is empty: the
            # empty case is no minute with a value anywhere.
            if not any(base.values()):
                # Fix 4 refuses when the baseline read THROWS. An empty RESULT is not an exception and
                # sailed through: the state carried an empty baseline, the session ran, condition 5
                # could not hold for any name, and nothing said why. A guard satisfied by the failure
                # it exists to catch.
                self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "empty",
                                                   "days": days, "lookback": lookback,
                                                   "symbols": len(names), "alert": True,
                                                   "rule": "an empty baseline is no baseline: the "
                                                           "window held fewer sessions than the "
                                                           "lookback needs"})
                self.state["vol_base"] = {}
                self.state["vol_baseline_refused"] = "empty: %d calendar days, %d needed sessions" % (
                    days, lookback)
                self._mark_refused("vol_baseline_empty: %d calendar days hold fewer than "
                                   "%d sessions" % (days, lookback))
                raise marketdata.BaselineUnavailable(
                    "the volume baseline is empty: %d calendar days hold fewer than %d sessions, so "
                    "condition 5 cannot hold for any name" % (days, lookback))
            self.state["vol_base"] = base
            self.state["open5_history"] = signals.open5_volumes(rows)
            # v06 §8: k is set so that the median of k x ATR% across the 100 TRADABLE names, at the
            # previous session's close, equals 0.65%. Calibrating on all 190 (including the shadow
            # names) would set the stop width for the traded book from names it never trades.
            tradable_rows = {k: v for k, v in rows.items() if k in set(self.tradeable)}
            cal = signals.calibrate_atr(tradable_rows, exclude_day=now.strftime("%Y-%m-%d"))
            cal["calibrated_on"] = "the 100 tradable names"
            cal["calibrated_symbols"] = len(tradable_rows)
            self.state["atr_calibration"] = cal
            if self.apply_atr_calibration(cal, why="baseline build"):
                self.chain.append("books.jsonl", {"kind": "book_parameter_calibrated", "book": "V2",
                                                  "parameter": "atr_mult", "value": cal["k"],
                                                  "source": cal["source"], "n": cal["n"],
                                                  "stop_width_pct": cal.get("stop_width_pct")})
            self.chain.append("system.jsonl", {"event": "vol_baseline_built", "symbols": len(base),
                                               "days": days, "source": (self.cfg.get("data") or {}).get("feed"),
                                               "symbol_batch": batch, "requests": (len(names) + batch - 1) // batch,
                                               # GR-5: the count the reviewer asked for - names with a full
                                               # lookback of sessions behind the baseline, out of the pool
                                               "lookback_sessions": lookback,
                                               "names_with_full_baseline": len(self.state["vol_baseline_names_full"]),
                                               "names_in_pool": len(names),
                                               "half_days_cut_at_close": self.state.get("vol_baseline_half_days"),
                                               "atr_k": cal.get("k"),
                                               "atr_stop_width_pct": cal.get("stop_width_pct"),
                                               "atr_wider_than_daily_stop": cal.get("wider_than_daily_stop")})
        except marketdata.BarsTruncated as e:
            # a read that did not finish is a failure, and the session is refused: condition 5 needs
            # a twenty-session baseline for the name it is judging, and half a pool has none
            self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "incomplete_read",
                                               "error": str(e), "pages": getattr(e, "pages", None),
                                               "collected": len(getattr(e, "collected", {}) or {}),
                                               "alert": True,
                                               "rule": "a baseline read that does not finish is a failure: "
                                                       "no partial baseline, and the session is refused"})
            self.state["vol_base"] = {}
            self.state["vol_baseline_refused"] = str(e)
            self._mark_refused("vol_baseline_incomplete: %s" % e)
            raise marketdata.BaselineUnavailable(str(e))
        except marketdata.BaselineUnavailable:
            raise                          # this function's own refusal, not a read that failed
        except Exception as e:
            # FIX 4: the three branches of this function now agree. The page cap refused and the
            # missing data client refused; this one set an empty baseline, logged one alert line and
            # returned normally - a full session, preopen_done true, zero entries for the day, and no
            # refusal. An empty baseline means condition 5 cannot hold for any name, so a day that
            # cannot compute its baseline is a day that must not trade.
            self.chain.append("system.jsonl", {"event": "vol_baseline_failed", "code": "unreadable",
                                               "error": str(e), "alert": True,
                                               "rule": "no baseline, no session: the same consequence "
                                                       "as a page-capped read"})
            self.state["vol_base"] = {}
            self.state["vol_baseline_refused"] = str(e)
            self._mark_refused("vol_baseline_unreadable: %s" % e)
            raise marketdata.BaselineUnavailable(str(e))
        return self.state["vol_base"]


    # ---------------------------------------------------------------- the feed gate
    def verify_feed(self, probe=None):
        """The one startup line, and the hard refusal behind it.

        The SIP subscription has no readable REST surface: the key page shows a key, not a
        subscription. The socket is the only place the entitlement is observable, so the engine
        connects with feed=sip, reads the first quote, prints one line with what it asked for, what
        came back, when, and whether auth was refused, and then refuses to run if the answer is not
        SIP. A session on IEX while the declarations say SIP would invalidate every number in the
        report, so the refusal is an exit, not a warning.
        """
        data = self.cfg.get("data") or {}
        feed = (data.get("feed") or "sip").lower()
        url = data.get("stream_url") or marketdata.FEED_URLS.get(feed)
        key_id, secret = self._keys_for_stream()
        obs = (probe or marketdata.probe_feed)(key_id, secret, url, feed=feed)
        obs["at"] = stamp(self.clock())
        line = marketdata.describe_feed(obs)
        print(line, flush=True)
        obs["line"] = line
        try:
            verdict = marketdata.check_feed(feed, url, obs.get("tape"), auth_refused=obs.get("auth_refused"))
        except marketdata.FeedRefused as e:
            obs["refused"] = str(e)
            self._log_startup("feed_refused", obs)
            raise
        obs["verdict"] = verdict
        self.state["feed"] = obs
        self._log_startup("feed_verified", obs)
        return obs

    def _log_startup(self, event, obs):
        """Log the startup record, before or after the session is linked, and never lose it."""
        rec = {"event": event, "line": obs.get("line"), "observation": obs}
        try:
            self.chain.append("system.jsonl", rec)
        except Exception:
            path = os.path.join(self.log_dir, "startup_feed.log")
            os.makedirs(self.log_dir, exist_ok=True)
            with open(path, "a") as f:
                f.write(json.dumps(rec, sort_keys=True) + "\n")


def _halves_as_ints(entries):
    """B's halves are keyed by the integers 1 and 2, which JSON writes back as strings. GR-10."""
    for e in (entries or {}).values():
        h = e.get("halves") if isinstance(e, dict) else None
        if isinstance(h, dict):
            e["halves"] = {(int(k) if str(k).strip().lstrip("-").isdigit() else k): v
                           for k, v in h.items()}
    return entries


def session_start(engine):
    return (engine.cfg.get("session") or {}).get("preopen_at", "09:25")


# ---------------------------------------------------------------- single instance
def acquire_lock(home):
    """One engine at a time. A second instance exits without touching state, orders or the chain."""
    import fcntl
    path = os.path.join(home, "engine.lock")
    f = open(path, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


def note_lock_skip(home):
    holder = ""
    try:
        holder = open(os.path.join(home, "engine.lock")).read().strip()
    except Exception:
        pass
    with open(os.path.join(home, "lock_skips.log"), "a") as f:
        f.write("%s pid %s skipped: another engine instance holds the lock (holder %s)\n"
                % (stamp(), os.getpid(), holder))


# ---------------------------------------------------------------- the stream's own health, on record
# SPEC v11 §2.10, §0.F RD. SipStream reports its health only through `on_event`: subscribed,
# disconnected, auth refused, a quote subscription that failed, and a frame it could not read. Without
# a callback the class falls back to a no-op, so a frame that raised lost its quote and left no trace,
# and `report.py` counted connection drops from system.jsonl records nobody ever wrote. Found on the
# box on 15 Dec 2026, where the line had been added by hand and the next deploy would have removed it.
STREAM_ERRORS_IN_FULL = 20          # the first frame errors of a session are written whole
STREAM_ERRORS_EVERY = 1000          # after that, one summary record per this many
STREAM_MSG_CHARS = 500              # a frame is cut to this many characters in a record


def stream_event_sink(engine):
    """A callable(event, payload) that writes the stream's events to system.jsonl.

    It runs on the stream's own thread. It never raises: SipStream calls it inside its own `except`
    blocks, and an exception here would turn one unreadable frame into a reconnect, or end the
    stream thread when it came from the disconnect branch. A frame error that repeats on every frame
    would write a hash-chained, fsynced record per frame, so after the first STREAM_ERRORS_IN_FULL
    only every STREAM_ERRORS_EVERY-th is written, carrying the running count.
    """
    seen = {"stream_message_error": 0}

    def sink(event, payload):
        try:
            detail = dict(payload or {}) if isinstance(payload, dict) else {"detail": payload}
            if event == "stream_message_error":
                seen[event] += 1
                n = seen[event]
                if n > STREAM_ERRORS_IN_FULL and n % STREAM_ERRORS_EVERY:
                    return
                detail["count"] = n
            if "msg" in detail:
                detail["msg"] = str(detail["msg"])[:STREAM_MSG_CHARS]
            rec = {"event": str(event), "at": stamp(engine.clock())}
            for k, v in detail.items():
                if k not in rec:
                    rec[k] = v
            engine.chain.append("system.jsonl", rec)
        except Exception:                       # noqa: BLE001 - the stream thread must outlive its log
            pass

    return sink


def build_stream(engine):
    """The live SIP stream, with its health events written to the day's system.jsonl."""
    data = engine.cfg.get("data") or {}
    return marketdata.SipStream(
        *engine._keys_for_stream(), engine.market, data.get("stream_url"),
        feed=data.get("feed", "sip"), on_event=stream_event_sink(engine))


# ---------------------------------------------------------------- the live session loop
def run_session(home, stream=None, stop_after=None, engine=None, probe=None):
    """One session's process: stream in, one cycle per closed minute, close, confirm, end.

    The timer is the wall clock, not the stream: a minute with no trades still closes, and a minute
    whose stream died is still evaluated with what is known (and refused by the staleness gate).

    It is one session, not a daemon (GR-7). At the confirmation it writes the day's end and returns,
    and systemd starts the next day's process: a process that outlives its session carries a day's
    state into the next one, and the units that are meant to act the next morning cannot, because it
    holds the lock.
    """
    engine = engine or MondayEngine(home)
    engine.attach_accounts()
    lock = acquire_lock(home)
    if lock is None:
        note_lock_skip(home)
        return {"ok": True, "skipped": "another engine instance holds the lock"}
    if stream is None:
        # live run: the feed gate comes before anything else, and a refusal ends the process
        try:
            engine.verify_feed(probe=probe)
        except marketdata.FeedRefused as e:
            print("REFUSED: %s" % e, file=sys.stderr, flush=True)
            return {"ok": False, "refused": str(e), "feed": engine.state.get("feed")}
    try:
        engine.preopen()
    except (AssetsUnavailable, OpeningEquityUnavailable, marketdata.BaselineUnavailable,
            marketdata.SessionHoursUnavailable, universe.UniverseError) as e:
        # A refusal is not a crash. These three used to propagate to the top of the process: no
        # REFUSED line, no {"ok": false} object, no `session_refused` in state.json - so at 09:26 the
        # only thing a person or a timer saw was a traceback and exit 1, on a day whose whole point is
        # telling "refused" from "crashed". Same shape as the feed gate ten lines above.
        return _refusal(engine, e)
    if engine.market is None:
        # A2B-01: the benchmark rides beside the pool, or condition 6 can never be satisfied
        engine.market = engine.live_market()
        engine.market.on_bar = engine.record_bar
    elif getattr(engine.market, "on_bar", None) is None:
        engine.market.on_bar = engine.record_bar
    # GR-15: `attach_accounts` runs before the market exists, so every account's `market` was None for
    # the whole session: `exit_position` could not classify a quote defect, and `_unprotected` and
    # `_replace_leg` logged no bid, ask or last. An evidence defect, not a trading one, and it hid
    # exactly the prices that a refused exit is judged on afterwards.
    for acc in engine.accounts.values():
        acc.market = engine.market
    # A2B-25: the prior session's window, on every day and not only on a restart
    engine.begin_live_session()
    # EA-15: a process that started after the open has no bars from before it started, so VWAP begins
    # at the restart and EMA9 needs nine bars. One attempt at the REST source, and a failure is
    # recorded and the session carries on with what it has.
    try:
        # 2026-12-14: this used to also require that the state carried no `bars_backfilled` record.
        # That record is a log of the last backfill, not evidence that THIS process holds those bars,
        # and the morning's 09:52:46 backfill made the 12:44 restart skip the recovery entirely: the
        # new process started with no bars from before 12:44, every name lost its 09:30-09:34 candles,
        # `opening_range` returned None and condition 1 could not hold for the rest of the session.
        # The question is whether this process has the session's bars, and `needs_session_backfill`
        # asks that instead.
        engine.recover_session(engine.clock())
    except Exception as e:                              # noqa: BLE001 - a backfill never stops a session
        engine.chain.append("system.jsonl", {"event": "bars_backfill_failed", "at": stamp(engine.clock()),
                                             "error": "%s: %s" % (type(e).__name__, e)})
    stream = stream or build_stream(engine)
    marketdata.start_stream_thread(stream)
    if engine.clock().strftime("%H:%M") < session_start(engine):
        # the 07:00 check: connectivity and clock only, its figures decide nothing
        engine.premarket_check(engine.clock())
    session = engine.cfg.get("session") or {}
    # the day's own hours, read from the exchange calendar at the pre-open; the config values are
    # only the fallback for a run that never reached a pre-open (tests, a dry replay)
    flat_by = (engine.state or {}).get("flat_by") or session.get("flat_by", "15:50")
    confirm_by = (engine.state or {}).get("confirm_by") or session.get("confirm_by", "15:52")
    closed = confirmed = False
    ended = None
    try:
        # GR-7: a process that starts after this day's confirmation has nothing left to do. The day
        # ended and the end is on record; re-running the loop would confirm a second time against a
        # broker that has already closed, and systemd would start it again a few seconds later to do
        # it again.
        done = (engine.state or {}).get("session_end") or {}
        if done.get("day") == engine.clock().strftime("%Y-%m-%d"):
            return {"ok": True, "skipped": "session already ended", "session_end": done}
        while True:
            now = engine.clock()
            hhmm = now.strftime("%H:%M")
            nxt = (now.replace(second=0, microsecond=0) + timedelta(minutes=1))
            engine.sleep(max(0.5, (nxt - now).total_seconds() + 1.0))
            now = engine.clock()
            hhmm = now.strftime("%H:%M")
            if hhmm >= confirm_by and not confirmed:
                if not closed:
                    # EA-4: this branch used to test the confirmation BEFORE the flatten, and end in
                    # `break`. A process that reached the confirmation minute first - a restart at or
                    # after 15:52 - wrote the confirmation, recorded the failure, wrote session_end and
                    # exited 0 without ever calling close(). The flatten comes first, always.
                    try:
                        engine.close(now)
                    except Exception as e:                 # noqa: BLE001 - recorded, then confirmed
                        engine.chain.append("system.jsonl", {"event": "close_failed", "error": str(e),
                                                             "alert": True,
                                                             "rule": "a flatten that raised is recorded; "
                                                                     "the confirmation still runs"})
                    closed = True
                rec = engine.confirm(now)
                # A2B-13: `confirmed` said the confirmation RAN, not that it passed. A process whose
                # four reads all failed recorded the failure, wrote alert_1552.json and reported the day
                # confirmed - so a service consumer reading the exit status or session_end could not
                # tell a flat account from a verification that never happened.
                confirmed = (rec or {}).get("kind") == "close_confirmed"
                if stop_after and hhmm >= stop_after:
                    break
                # GR-7: the day ends here. The loop writes the day's end and returns, so systemd
                # starts a fresh process for the next session. The process used to run forever: on
                # day 2 `preopen_done` was still day 1's, `on_minute` raised "session rolled over
                # without a pre-open" every minute, and the 09:20 pre-open and the close and confirm
                # units found the lock held by the running engine and exited. Tuesday traded nothing
                # and the only trace was a cycle_error a minute.
                ended = {"day": now.strftime("%Y-%m-%d"), "at": stamp(now),
                         "flat_by": flat_by, "confirm_by": confirm_by,
                         "closed": closed, "confirmed": confirmed,
                         "confirmation": (rec or {}).get("kind"),
                         "problems": (rec or {}).get("problems") or [],
                         "archive": getattr(engine, "last_archive", None),
                         "rule": "the session's process ends at the confirmation and systemd starts "
                                 "the next day's process: no day's state is carried into the next day"}
                engine.state["session_end"] = ended
                engine.save_state(now)
                engine.chain.append("system.jsonl", dict(ended, event="session_end"))
                break
            if hhmm >= flat_by and not closed:
                try:
                    engine.close(now)
                except Exception as e:                     # noqa: BLE001 - the confirmation still runs
                    engine.chain.append("system.jsonl", {"event": "close_failed", "error": str(e),
                                                         "alert": True})
                closed = True
                continue
            if hhmm < session_start(engine):
                engine._latency(now)          # pre-market: logged, marked as not deciding
                continue
            if "09:25" <= hhmm < flat_by:
                try:
                    engine.on_minute(now)
                except Exception as e:
                    engine.chain.append("system.jsonl", {"event": "cycle_error", "error": str(e),
                                                         "trace": traceback.format_exc()[-800:]})
            if stop_after and hhmm >= stop_after:
                break
    finally:
        try:
            stream.close()
        except Exception:
            pass
        lock.close()
    return {"ok": True, "closed": closed, "confirmed": confirmed,
            "exit": "confirmed" if ended else "stopped", "session_end": ended}


def _keys_for_stream(self):
    creds = load_json(os.path.join(self.home, "creds_data.json"), {})
    if creds:
        return creds.get("key_id") or creds.get("username", ""), creds.get("secret") or creds.get("password", "")
    first = next(iter(self.accounts.values()), None)
    if first is not None:
        return first.client.key_id, first.client.secret
    return "", ""


MondayEngine._keys_for_stream = _keys_for_stream


# ---------------------------------------------------------------- offline replay
def replay(home, script, engine=None):
    """Drive the engine from a script instead of the stream: pre-open, every minute, the close.

    This is the VPS acceptance run and the harness for every new path. The script is JSON:
      {"day": "2026-12-14", "preopen_at": "09:25", "minutes": [{"at": "09:39", "quotes": {...},
        "bars": {...}}, ...], "close_at": "15:50"}
    """
    engine = engine or MondayEngine(home, market=marketdata.ReplayMarket(script.get("symbols") or []))
    if not engine.accounts:
        # L34: `main` attached the accounts to an engine it then discarded, and this one never
        # attached at all, so the acceptance run drove a day with zero accounts - no entry, no fill,
        # no exit - and `close` and `confirm` then succeeded over nothing. A run in which nothing can
        # happen and everything succeeds is worse than a failing run, because a failing run tells you
        # to stop.
        engine.attach_accounts()
    day = script.get("day") or "2026-12-14"
    from datetime import datetime as _dt
    pre = _dt.fromisoformat("%sT%s:00" % (day, script.get("preopen_at", "09:25"))).replace(tzinfo=ET)
    engine.preopen(pre)
    out = []
    for m in script.get("minutes") or []:
        at = _dt.fromisoformat("%sT%s:00" % (day, m["at"])).replace(tzinfo=ET)
        engine.market.load(m.get("bars") or {}, m.get("quotes") or {}, minute=at)
        out.append(engine.on_minute(at))
    close_at = _dt.fromisoformat("%sT%s:00" % (day, script.get("close_at", "15:50"))).replace(tzinfo=ET)
    engine.close(close_at)
    confirm_at = _dt.fromisoformat("%sT%s:00" % (day, script.get("confirm_at", "15:52"))).replace(tzinfo=ET)
    out.append(engine.confirm(confirm_at))
    return out


# ---------------------------------------------------------------- command line
# commands that write state, orders or the chain, and so must hold the one lock
WRITING_COMMANDS = frozenset({"preopen", "minute", "close", "confirm", "replay", "history"})


def _refusal(eng, exc):
    """A refusal is not a crash: save the reason, say REFUSED, and return the object main exits 2 on."""
    why = "%s: %s" % (type(exc).__name__, exc)
    eng._mark_refused(why)
    try:
        eng.save_state(eng.clock())
    except Exception:                                  # noqa: BLE001 - the refusal outranks the save
        pass
    print("REFUSED: %s" % why, file=sys.stderr, flush=True)
    return {"ok": False, "refused": why}


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    cmd = argv[0] if argv else "run"
    home = "."
    if "--home" in argv:
        home = argv[argv.index("--home") + 1]
    if cmd == "verify":
        ch = Chain(os.path.join(home, "log"), (load_json(os.path.join(home, "config.json"), {}) or {}).get("log_files") or [])
        rep = ch.report()
        print("chain %s" % ("VERIFIED" if rep["ok"] else "BROKEN"))
        for k, v in rep["files"].items():
            print("  %-20s %4d records  %s .. %s" % (k, v["records"], v["first"], v["last"]))
        if not rep["ok"]:
            print("  FIRST FAILURE %s" % rep["error"])
        return 0 if rep["ok"] else 2
    # L15: every command that writes takes the same lock as the session loop. The timer units
    # (preopen, close, confirm) run in their own processes, and without this they cancel and flatten
    # the same accounts as the engine's own loop at 15:50, each with its own refresh. When the engine
    # holds the lock the command exits quietly: the engine's loop already performs the close, so the
    # timer has nothing to do and must not touch state, orders or the chain.
    if cmd in WRITING_COMMANDS:
        lock = acquire_lock(home)
        if lock is None:
            note_lock_skip(home)
            print(json.dumps({"ok": True, "skipped": "another engine instance holds the lock"}, indent=1))
            return 0
    eng = MondayEngine(home)
    eng.attach_accounts()
    if cmd in ("close", "confirm", "minute"):
        # the timer's own path: the day's state has to be on the engine before it writes anything
        today = now_et().strftime("%Y-%m-%d")
        if not eng.load_state(today):
            eng.state_write_ok = False
            eng.chain.append("system.jsonl", {"event": "state_not_loaded", "day": today,
                                              "alert": True,
                                              "rule": "a close or confirm process that cannot load the "
                                                      "session's state does not write over it"})
    if cmd in ("run", ""):
        # `run` is the default command and it must reach run_session. This branch used to be
        # `pass` with a comment saying "handled below" - and nothing below handled it, because the
        # call lives in the else of the same if/elif chain: `main(["run"])` returned 0 with
        # run_session never called. A session that exits 0 and trades nothing, in the one place where
        # it costs the whole day. No test called main(["run"]) or main([]), so 973 green tests could
        # not see it.
        try:
            res = run_session(home)
        except (AssetsUnavailable, OpeningEquityUnavailable, marketdata.BaselineUnavailable,
                marketdata.SessionHoursUnavailable, universe.UniverseError) as e:
            res = _refusal(eng, e)
        print(json.dumps(res, indent=1))
        if res.get("refused"):
            return 2
    elif cmd == "preopen":
        try:
            print(json.dumps(eng.preopen(), indent=1))
        except (AssetsUnavailable, OpeningEquityUnavailable, marketdata.BaselineUnavailable,
                marketdata.SessionHoursUnavailable, universe.UniverseError) as e:
            print(json.dumps(_refusal(eng, e), indent=1))
            return 2
    elif cmd == "minute":
        print(json.dumps(eng.on_minute(), indent=1))
    elif cmd == "close":
        # EA-14, the manual path. `close` force-sells around a buy it could not confirm cancelled,
        # which is right at or after the day's flat time and wrong before it: run by hand at 10:00 it
        # would liquidate around a buy that may still fill. The automatic callers already gate on
        # `hhmm >= flat_by`; this one had no time check at all. It refuses by name, the way it refuses
        # without a loaded state, and it does not mark the session refused: an early manual close owes
        # the day nothing, and `session_refused` is what tells the backstop the day owed nothing.
        flat_by = (eng.state or {}).get("flat_by") or (eng.cfg.get("session") or {}).get("flat_by", "15:50")
        hhmm = eng.clock().strftime("%H:%M")
        if hhmm < str(flat_by):
            why = ("close at %s, before this session's flat time %s: the flatten sells around a buy "
                   "it could not confirm cancelled, so it does not run before the deadline" % (hhmm, flat_by))
            print("REFUSED: %s" % why, file=sys.stderr, flush=True)
            print(json.dumps({"ok": False, "refused": why}, indent=1))
            return 2
        print(json.dumps(eng.close(), indent=1))
    elif cmd == "confirm":
        # A2B-13: the exit status has to distinguish a flat account from a failed verification. The
        # alert file and the decision record already said which it was; the process said success either
        # way, so anything watching the exit status saw a clean close over four unreadable reads.
        rec = eng.confirm()
        print(json.dumps(rec, indent=1))
        if (rec or {}).get("kind") == "close_confirmation_failed":
            return 3
    elif cmd == "replay":
        script = load_json(argv[argv.index("--script") + 1], {})
        print(json.dumps(replay(home, script), indent=1))
    elif cmd == "history":
        from . import history as history_mod
        blob = load_json(argv[argv.index("--history") + 1], {}) or {}
        days = blob.get("days") or blob
        start = argv[argv.index("--start") + 1]
        end = argv[argv.index("--end") + 1]
        holdout = argv[argv.index("--holdout") + 1] if "--holdout" in argv else None
        res = history_mod.run_years(home, eng.cfg, (eng.cfg.get("universe") or {}).get("pool_csv"),
                                    days, start, end, holdout_start=holdout,
                                    allow_holdout="--allow-holdout" in argv,
                                    report_path=os.path.join(home, "reports", "history.md"),
                                    log=eng.chain.append)
        print(json.dumps({"sessions": len(res), "first": res[0]["day"] if res else None,
                          "last": res[-1]["day"] if res else None}, indent=1))
    elif cmd == "watchdog":
        print(json.dumps(watchdog.run(home, once=True), indent=1))
    else:
        res = run_session(home)
        print(json.dumps(res, indent=1))
        if res.get("refused"):
            return 2
        if res.get("confirmed") is False and res.get("closed") is not False:
            # A2B-13: the session ran, closed and confirmed, and the confirmation failed. 3 says the
            # day did not verify, which 0 must not say.
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
