"""A data gate for the blind historical replay (SPEC v02 §11).

The replay reads market data only through this gate. It holds the clock: on day D at minute t
it serves bars that closed at or before t, complete sessions strictly before D, and nothing
else. Asking for anything later raises LookaheadError. Holdout days are refused unless the
unseal token equals the sha256 of the frozen rules file.

Bars are dicts with "i" (minute index from 09:30, 0..389; bar i closes at minute i+1) and
o, h, l, c, v. A store maps (symbol, day) -> list of bars in index order.
"""
import hashlib


class LookaheadError(RuntimeError):
    """The replay asked for data it could not have had at that moment."""


class HoldoutSealed(RuntimeError):
    """The replay asked for a day inside the sealed holdout."""


def rules_sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class BlindFeed:
    def __init__(self, store, trading_days, holdout_start=None, frozen_rules_sha=None, unseal_token=None):
        self._store = store
        self.trading_days = sorted(trading_days)
        self.holdout_start = holdout_start
        self._unsealed = bool(holdout_start and frozen_rules_sha and unseal_token == frozen_rules_sha)
        self.access_log = []

    def session(self, day):
        if day not in self.trading_days:
            raise KeyError("not a trading day: %s" % day)
        if self.holdout_start and day >= self.holdout_start and not self._unsealed:
            raise HoldoutSealed("%s is inside the sealed holdout (from %s)" % (day, self.holdout_start))
        return Session(self, day)

    def _prior_days(self, day, n):
        i = self.trading_days.index(day)
        return self.trading_days[max(0, i - n):i]


class Session:
    """One trading day seen minute by minute. `now` is the number of minutes since 09:30."""

    def __init__(self, feed, day):
        self._feed = feed
        self.day = day
        self.now = 0

    def advance_to(self, minute):
        if minute < self.now:
            raise LookaheadError("the clock only moves forward (%d -> %d)" % (self.now, minute))
        self.now = minute

    def bars(self, symbol, upto=None):
        """Completed bars of today: bar i is served only once minute i+1 has passed."""
        upto = self.now if upto is None else upto
        if upto > self.now:
            raise LookaheadError("%s %s: bars to minute %d requested at minute %d"
                                 % (self.day, symbol, upto, self.now))
        rows = self._feed._store.get((symbol, self.day), [])
        self._feed.access_log.append((self.day, self.now, symbol, "bars"))
        # a name with no candle in a minute has no row there; the minute is absent for it
        return [dict(b) for b in rows if b is not None and b["i"] + 1 <= upto]

    def history(self, symbol, sessions):
        """Whole sessions strictly before today, oldest first."""
        out = []
        for d in self._feed._prior_days(self.day, sessions):
            out.append((d, [dict(b) for b in self._feed._store.get((symbol, d), [])]))
        self._feed.access_log.append((self.day, self.now, symbol, "history"))
        return out

    def day_bars(self, symbol):
        """Today's full day. Always refused: no decision may see the rest of the day."""
        raise LookaheadError("%s %s: the full day was requested at minute %d" % (self.day, symbol, self.now))
