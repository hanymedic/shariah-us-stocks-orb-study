"""The sizing rule, in one place, because two trees had two readings of one sentence.

The live account shrinks a position to fit the 40% deployment cap (`accounts.size_for` takes the minimum
of the position, the headroom and the cash guard) and the replay book REFUSED the entry once the
projection passed the cap (`books.can_enter`). Same spec sentence, two answers: the replay lost trades
the live engine took, and every comparison between them carried the difference.

So the rule lives here and both trees call it. The cap is a headroom, not a wall: a trade that does not
fit is taken at the size that does, and only a trade with no room at all is refused.
"""

DEPLOYMENT_CAP_PCT = 40.0     # the most of equity that may be deployed at once
POSITION_PCT = 20.0           # one position's share of equity
CASH_GUARD_PCT = 98.0         # the account never spends below this share of its start capital


def size(equity, deployed, cash, price, position_pct=POSITION_PCT,
         deployment_pct=DEPLOYMENT_CAP_PCT, cash_guard_pct=CASH_GUARD_PCT, start_capital=None):
    """(qty, notional, reason). reason is None when the size is the position's own.

    The three bounds, in the order the spec states them: the position's share of equity, the headroom
    under the deployment cap, and the cash the guard leaves available. The smallest wins.

    B8: the guard is on the START capital: (100 - cash_guard_pct)% of `start_capital` is never spent,
    so the cash available is the cash above that reserve. It was 98% of the CURRENT cash, a reserve that
    shrank as the cash did. Every caller passes its own start capital; a caller that passes none is
    measured against its equity, the closest figure it has.
    """
    equity = float(equity or 0)
    deployed = float(deployed or 0)
    cash = float(cash or 0)
    price = float(price or 0)
    start = float(start_capital) if start_capital is not None else equity
    reserve = start * (100.0 - float(cash_guard_pct)) / 100.0
    headroom = equity * float(deployment_pct) / 100.0 - deployed
    notional = min(equity * float(position_pct) / 100.0, headroom, cash - reserve)
    if notional <= 0 or price <= 0:
        return 0, 0.0, ("deployment" if headroom <= 0 else "size_zero")
    qty = int(notional // price)
    if qty < 1:
        return 0, notional, "size_zero"
    return qty, notional, None
