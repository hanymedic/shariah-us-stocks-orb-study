"""The second half's own quote-age limit, and nothing else's.

The user asked for six seconds on B's second submission (2026-12-14). That submission is the only
place the value is read: the first submission, the signal's own quote check and every exit keep
`max_quote_age_sec`. These tests pin both sides of that boundary, and pin that the first half is
untouched - same body, same quantity, one order only - when the second is withheld.
"""
import copy
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import signals as sig_mod                            # noqa: E402
from monday.accounts import Account                              # noqa: E402

BASE = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
        "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
        "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}


def at(sec=0):
    return datetime.fromisoformat("2026-12-14T10:00:00-05:00") + timedelta(seconds=sec)


def build(name="B", cfg_extra=None, age_before=0.0, advance=0.0):
    """`age_before`: how old the quote already is at the first send. `advance`: how much the first
    post takes, which is the age the second submission sees."""
    rows = []
    clock = {"now": at(age_before)}
    cfg = copy.deepcopy(BASE)
    cfg.update(cfg_extra or {})
    client = fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    real_post = client.post
    calls = {"n": 0}

    def post(path, body):
        calls["n"] += 1
        if calls["n"] == 1 and advance:
            clock["now"] = at(age_before + advance)
        return real_post(path, body)

    client.post = post
    acc = Account(name, client, cfg, None, lambda n, r: rows.append((n, r)),
                  clock=lambda: clock["now"])
    sig = {"decision_quote": {"quote_ts": at().isoformat(), "age_sec": 0.0}}
    return acc, client, rows, calls, sig


def kinds(rows):
    return [r.get("kind") for n, r in rows]


def posts(client):
    return list(client.posted)


# --------------------------------------------------------------- B: the second submission, 6 s
@pytest.mark.parametrize("age,posted", [(5.0, True), (5.001, True), (5.999, True),
                                        (6.0, True), (6.001, False), (9.0, False)])
def test_b_second_half_boundary_is_six_seconds(age, posted):
    acc, client, rows, calls, sig = build("B", {"second_half_max_quote_age_sec": 6}, advance=age)
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == (2 if posted else 1), (
        "age %s s against a 6 s second-half limit posted %s orders" % (age, calls["n"]))
    if posted:
        assert "second_half_refused_stale_at_send" not in kinds(rows)
        assert sorted(p.get("half") for p in acc.pending) == [1, 2]
    else:
        refused = [r for n, r in rows if r.get("kind") == "second_half_refused_stale_at_send"]
        assert refused, kinds(rows)
        assert refused[0]["limit_sec"] == 6.0, refused[0]
        assert refused[0]["first_limit_sec"] == 5.0, refused[0]


def test_without_the_key_the_second_half_keeps_five():
    acc, client, rows, calls, sig = build("B", None, advance=5.5)
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == 1, "an unconfigured tree changed behaviour: the second half went out at 5.5 s"
    refused = [r for n, r in rows if r.get("kind") == "second_half_refused_stale_at_send"]
    assert refused and refused[0]["limit_sec"] == 5.0, refused


# --------------------------------------------------------------- B first half and A: still 5 s
@pytest.mark.parametrize("name", ["A", "B"])
@pytest.mark.parametrize("age,posted", [(5.0, True), (5.001, False), (5.9, False)])
def test_the_first_submission_still_refuses_over_five(name, age, posted):
    acc, client, rows, calls, sig = build(name, {"second_half_max_quote_age_sec": 6}, age_before=age)
    acc.enter("AAA", 100.0, sig, qty=100)
    want = (2 if name == "B" else 1) if posted else 0
    assert calls["n"] == want, (
        "%s posted %s orders on a %s s old quote" % (name, calls["n"], age))
    if not posted:
        refused = [r for n, r in rows if r.get("kind") == "entry_refused_stale_at_send"]
        assert refused and refused[0]["limit_sec"] == 5.0, refused


def test_a_and_b_first_half_are_not_changed_by_the_second_half_key():
    """The same age, with and without the key: the first submission decides identically."""
    for name in ("A", "B"):
        for age in (4.0, 5.0, 5.001):
            a1 = build(name, None, age_before=age)
            a2 = build(name, {"second_half_max_quote_age_sec": 6}, age_before=age)
            a1[0].enter("AAA", 100.0, a1[4], qty=100)
            a2[0].enter("AAA", 100.0, a2[4], qty=100)
            assert (a1[3]["n"] > 0) == (a2[3]["n"] > 0), (
                "%s at %s s: the first submission decided differently with the key set" % (name, age))
            if a1[1].posted and a2[1].posted:
                # client_order_id carries int(time.time()*1000): two builds a millisecond apart
                # differ only there. Compare the order itself, then the id's own shape.
                b1 = {k: v for k, v in posts(a1[1])[0].items() if k != "client_order_id"}
                b2 = {k: v for k, v in posts(a2[1])[0].items() if k != "client_order_id"}
                assert b1 == b2, (
                    "%s's first order changed with the second-half key set" % name)
                id1 = posts(a1[1])[0]["client_order_id"].rsplit("-", 1)[0]
                id2 = posts(a2[1])[0]["client_order_id"].rsplit("-", 1)[0]
                assert id1 == id2, (id1, id2)


# --------------------------------------------------------------- the first half is untouched
def test_a_withheld_second_half_leaves_the_first_order_identical():
    sent = build("B", {"second_half_max_quote_age_sec": 6}, advance=5.9)
    sent[0].enter("AAA", 100.0, sent[4], qty=100)
    stopped = build("B", {"second_half_max_quote_age_sec": 6}, advance=6.5)
    stopped[0].enter("AAA", 100.0, stopped[4], qty=100)
    assert len(posts(sent[1])) == 2 and len(posts(stopped[1])) == 1
    def _no_id(body):
        return {k: v for k, v in body.items() if k != "client_order_id"}
    assert _no_id(posts(sent[1])[0]) == _no_id(posts(stopped[1])[0]), (
        "the first half's order changed because the second was withheld")
    assert (posts(sent[1])[0]["client_order_id"].rsplit("-", 1)[0]
            == posts(stopped[1])[0]["client_order_id"].rsplit("-", 1)[0])
    assert [p.get("half") for p in stopped[0].pending] == [1], stopped[0].pending
    assert sent[1].orders and len([o for o in sent[1].orders.values()
                                   if o.get("side") == "buy"]) == 2


def test_the_second_half_is_still_a_stop_only_order():
    acc, client, rows, calls, sig = build("B", {"second_half_max_quote_age_sec": 6}, advance=5.9)
    acc.enter("AAA", 100.0, sig, qty=100)
    second = posts(client)[1]
    assert second.get("side") == "buy", second
    assert second.get("type") == "limit", second
    assert (second.get("stop_loss") or {}).get("stop_price"), second
    assert "take_profit" not in second, second
    assert second.get("qty") == str(100 - (100 + 1) // 2), second


# --------------------------------------------------------------- everywhere else, unchanged
def test_the_decision_door_and_the_spread_check_still_use_five():
    cfg = dict(BASE)
    cfg["second_half_max_quote_age_sec"] = 6
    fresh = {"bid": 100.0, "ask": 100.02, "last": 100.0, "quote_ts": at().isoformat()}
    ok, _sp, why = sig_mod.quote_check(fresh, cfg, at(5.5))
    assert not ok and why == "quote_stale", (ok, why)
    ok, _sp, why = sig_mod.quote_check(fresh, cfg, at(4.9))
    assert ok, why
    wide = dict(fresh, ask=101.0)
    ok, _sp, why = sig_mod.quote_check(wide, cfg, at(0.5))
    assert not ok and why == "spread_wide", (ok, why)


# --------------------------------------------------------------- an unusable setting is not a limit
@pytest.mark.parametrize("bad", [None, "abc", float("nan"), float("inf"), 0, -3, [], {}, ""])
def test_an_unusable_setting_falls_back_to_five_and_never_raises(bad):
    acc, client, rows, calls, sig = build("B", {"second_half_max_quote_age_sec": bad}, advance=5.5)
    acc.enter("AAA", 100.0, sig, qty=100)          # must not raise after the first leg
    assert calls["n"] == 1, "an unusable limit changed the decision: %r" % (bad,)
    assert [p.get("half") for p in acc.pending] == [1], acc.pending
    refused = [r for n, r in rows if r.get("kind") == "second_half_refused_stale_at_send"]
    assert refused and refused[0]["limit_sec"] == 5.0, refused
    assert [r for n, r in rows if r.get("event") == "second_half_limit_fallback"], rows


@pytest.mark.parametrize("flag", [True, False])
def test_a_boolean_is_rejected_not_coerced_to_one_second(flag):
    """`float(True)` is 1.0: a boolean here would silently become a one-second limit and stop every
    second half. It is not a number and it is not a limit."""
    acc, client, rows, calls, sig = build("B", {"second_half_max_quote_age_sec": flag}, advance=5.5)
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == 1, "a boolean was read as a number"
    refused = [r for n, r in rows if r.get("kind") == "second_half_refused_stale_at_send"]
    assert refused and refused[0]["limit_sec"] == 5.0, refused
    assert [r for n, r in rows if r.get("event") == "second_half_limit_fallback"], rows


def test_a_numeric_string_is_accepted_as_six():
    acc, client, rows, calls, sig = build("B", {"second_half_max_quote_age_sec": "6"}, advance=5.9)
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == 2, "a numeric string was not read as the number it is"


# --------------------------------------------------------------- the setting reaches the account
def test_the_data_section_key_reaches_the_account_through_flat_cfg(tmp_path):
    import test_monday_engine as base
    eng, cfg, symbols = base.build(tmp_path)
    eng.cfg.setdefault("data", {})["second_half_max_quote_age_sec"] = 6
    eng.attach_accounts()
    assert eng.accounts["B"].cfg.get("second_half_max_quote_age_sec") == 6, (
        "the data-section key did not reach the account's flat config")
    assert eng.accounts["B"].cfg.get("max_quote_age_sec") == eng.cfg["data"].get("max_quote_age_sec"), (
        "the session's own limit was overwritten")


# --------------------------------------------------------------- nothing else moved
def test_the_exit_quote_filter_still_uses_the_session_limit():
    from monday.books import VirtualBook
    cfg = dict(BASE)
    cfg["second_half_max_quote_age_sec"] = 6
    book = VirtualBook.__new__(VirtualBook)
    book.cfg = cfg
    quote = {"bid": 100.0, "ask": 100.02, "quote_ts": at().isoformat()}
    assert book._quote_fresh(quote, at(4.9)) is True
    assert book._quote_fresh(quote, at(5.5)) is False, (
        "the six-second key widened the exit gate: it must stay at the session's limit")


def test_a_decision_quote_with_no_timestamp_is_a_pre_existing_hole_and_is_not_widened_here():
    """Both send gates read the decision quote's own stamp. With no stamp there is no age at all, and
    the check is skipped - that is how the deployed code behaves today, and this candidate neither
    fixes nor broadens it. Recorded so the gap is visible rather than assumed away."""
    acc, client, rows, calls, sig = build("B", {"second_half_max_quote_age_sec": 6}, advance=9.0)
    sig = {"decision_quote": {"age_sec": 0.0}}
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == 2, "the no-timestamp path changed: %r" % (calls,)
    assert "second_half_refused_stale_at_send" not in kinds(rows)
