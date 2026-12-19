"""The ten-second entry window, and the quote record that makes it diagnosable.

An entry rests for up to `entry_window_sec` (10 by default) before it is cancelled. The wait does
not block the cycle: each order gets a small watcher that polls its status and samples the quote on
its own thread, cancels at the deadline or on fill, then keeps sampling for `entry_post_window_sec`
after the cancellation.

What is recorded per order: send time, fill or cancel time, limit price, the ask at the send, the
highest and lowest ask while it rested, how many quote updates were seen, the last trade beside the
ask throughout, and, for a cancelled order, whether the ask came back to the limit within the post
window and at what second.

Why both prices: if the ask jumps while the last trade does not, that is a widening spread, not a
stock running away, and a record with only the ask would call it the wrong thing.

The mechanism readings and the verdict are kept apart. Whether the ask returned is a mechanism
reading. Whether we should have waited is a verdict, and it comes from the missed book's result on
that same order, never from the fact that the price came back: a fill that only happens because the
price returned to us is the adverse-selection fill.
"""
import threading
import time


class EntryWatcher:
    def __init__(self, cfg, log, sleep=time.sleep, clock=time.time):
        self.cfg = cfg
        self.log = log
        self.sleep = sleep
        self.clock = clock
        self.threads = []
        self.records = []
        # the names being worked right now, added at `watch` and dropped when the window ends. It used
        # to be derived from `self.records`, which is only appended at the END of `_run` - after both
        # windows - so a watcher actually resting an order contributed nothing to quote interest.
        self.live = {}

    def watch(self, order_id, symbol, limit_price, ask_at_send, status, cancel, market,
              accepted_at=None, minute_end=None, tag=None, minute=None):
        """Start the ten-second window. It runs from the broker's acceptance, not from the send."""
        sent_at = self.clock()
        th = threading.Thread(target=self._run, daemon=True,
                              args=(order_id, symbol, float(limit_price), float(ask_at_send), status, cancel,
                                    market, accepted_at, minute_end, sent_at, tag, minute))
        # before the thread starts, or a window that finishes immediately clears a name it never set
        self.live[order_id] = symbol
        th.start()
        self.threads.append(th)
        return th

    def symbols(self):
        """The names the watcher is currently working, so their quotes stay subscribed."""
        return set(self.live.values())

    def join(self, timeout=None):
        for th in list(self.threads):
            th.join(timeout)

    def _sample(self, market, symbol):
        snap = market.snapshot(symbol) if market else {}
        return {"t": round(self.clock(), 3), "ask": float(snap.get("ask") or 0),
                "last": float(snap.get("last") or 0), "bid": float(snap.get("bid") or 0)}

    def _run(self, order_id, symbol, limit, ask0, status, cancel, market,
             accepted_at=None, minute_end=None, sent_at=None, tag=None, minute=None):
        window = float(self.cfg.get("entry_window_sec", 10))
        post = float(self.cfg.get("entry_post_window_sec", 60))
        interval = float(self.cfg.get("entry_sample_sec", 0.5))
        # the order's real life in the book: from the broker's acceptance to the cancel. It never
        # runs past the end of its own minute, and the time spent fetching a snapshot is not deducted
        start = float(accepted_at) if accepted_at is not None else self.clock()
        send = float(sent_at) if sent_at is not None else start
        if minute_end is not None:
            window = min(window, max(0.0, float(minute_end) - start))
        samples, fill_t, filled = [], None, False
        while self.clock() - start < window:
            samples.append(self._sample(market, symbol))
            st = status(order_id) or {}
            if st.get("status") == "filled":
                filled, fill_t = True, self.clock() - start
                break
            self.sleep(interval)
        cancel_t = cancel_req = None
        cancel_code = None
        if not filled:
            # the cancel is not assumed. It used to be `cancel(order_id)` with the answer dropped and
            # `cancel_time` set regardless, so an unconfirmed cancel was recorded as a confirmed one;
            # `end_of_cycle()` caught it a minute later, but the record lied about the deadline.
            cancel_req = self.clock()
            try:
                resp = cancel(order_id)
                cancel_code = resp[0] if isinstance(resp, tuple) else resp
            except Exception as e:                       # noqa: BLE001 - a failed cancel is a reading
                cancel_code = "error: %s" % e
            if cancel_code in (200, 204, 207):
                cancel_t = self.clock()
        after = []
        if not filled:
            while self.clock() - (cancel_t or cancel_req) < post:
                after.append(self._sample(market, symbol))
                self.sleep(interval)
        asks = [s["ask"] for s in samples if s["ask"]]
        # no ask at all in the window is an outage, not evidence about the limit. The old line read
        # `(not approached_after and (not asks or min(asks) > limit))`, so an empty sample set scored
        # as "the ask never came near" and the classification blamed the entry offset.
        quote_unknown = not asks
        lasts = [s["last"] for s in samples if s["last"]]
        updates = sum(1 for a, b in zip(samples, samples[1:]) if (a["ask"], a["last"]) != (b["ask"], b["last"]))
        returned_at = None
        for s in after:
            if s["ask"] and s["ask"] <= limit:
                # EA-18: `cancel_t` is set only when the cancel was confirmed, so a refused or
                # raising cancel left it None and this subtraction raised TypeError inside the
                # watcher thread - no entry_window record, the order never left `self.live`, and its
                # quotes stayed subscribed for the rest of the session. The clock that always exists
                # is the request time.
                returned_at = round(s["t"] - (cancel_t or cancel_req), 2)
                break
        post_asks = [s["ask"] for s in after if s["ask"]]
        approached_after = bool(post_asks) and min(post_asks) <= limit
        mechanism = {
            "filled": filled,
            "fill_seconds": round(fill_t, 2) if fill_t is not None else None,
            "fill_in_last_two_seconds": bool(filled and fill_t is not None and fill_t >= window - 2),
            "returned_to_limit": returned_at is not None,
            "returned_at_seconds": returned_at,
            "ask_never_approached": (bool(asks) and not approached_after and min(asks) > limit),
            "quote_unknown": quote_unknown,
            "ask_high": round(max(asks), 4) if asks else None,
            "ask_low": round(min(asks), 4) if asks else None,
            "last_high": round(max(lasts), 4) if lasts else None,
            "last_low": round(min(lasts), 4) if lasts else None,
            "quote_updates": updates,
            "spread_widening_suspected": bool(asks and lasts and (max(asks) - min(asks)) > 0 and
                                              (max(lasts) - min(lasts)) < (max(asks) - min(asks)) / 4.0),
        }
        if filled:
            classification = "filled_within_window"
        elif quote_unknown:
            # a total quote outage for the whole window says nothing about the limit
            classification = "quote_unknown"
        elif mechanism["fill_in_last_two_seconds"] or mechanism["returned_to_limit"]:
            classification = "both" if mechanism["ask_never_approached"] else "cancel_too_early"
        elif mechanism["ask_never_approached"]:
            classification = "limit_too_tight"
        else:
            classification = "unclear"
        rec = {"kind": "entry_window", "order_id": order_id, "symbol": symbol,
               # EA-18: the caller used to write `minute` onto `records[-1]` right after `watch()`,
               # but the record is only appended when `_run` finishes - so it landed on the PREVIOUS
               # order's record. The minute is passed in and travels with the window.
               "minute": minute or self.cfg.get("_minute") or None,
               "send_time": round(send, 3), "accepted_time": round(start, 3),
               "end_time": round(self.clock(), 3),
               "window_from": "broker acceptance" if accepted_at is not None else "send",
               "tag": tag,
               "window_seconds": round(window, 2),
               "limit_price": limit, "ask_at_send": ask0,
               "fill_time": round(send + fill_t, 3) if fill_t is not None else None,
               "cancel_time": round(cancel_t, 3) if cancel_t is not None else None,
               "cancel_requested_at": round(cancel_req, 3) if cancel_req is not None else None,
               "cancel_http": cancel_code,
               "cancel_confirmed": cancel_t is not None,
               "window_sec": window, "post_window_sec": post,
               "mechanism": mechanism, "mechanism_classification": classification,
               "samples": samples, "after_cancel_samples": after,
               "verdict": "from the missed book's result on this order, not from this record",
               "note": "mechanism readings are not a verdict; 'it came back' is not 'we should have waited'"}
        self.records.append(rec)
        self.log("decisions.jsonl", rec)
        self.live.pop(order_id, None)
        return rec
