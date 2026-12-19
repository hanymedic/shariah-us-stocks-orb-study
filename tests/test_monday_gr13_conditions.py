"""GR-13: a print whose condition is excluded from the price never sets the bar's high or low.

The live bar builder applied no trade-condition rules, so odd-lot, out-of-sequence, average-price and
derivatively-priced prints all set the high and low. Alpaca's own bars - the ones the replay reads -
apply the SIPs' rules and exclude them. A single excluded print could therefore set the live opening
range, or reach a live stop level, that the replay never sees.

The rules are Alpaca's published updating table (docs.alpaca.markets, "How are bars aggregated?"):
the strictest condition on a print wins, the codes below keep a print out of the open, close, high and
low of a one-minute bar, and every one of them still counts in the volume.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import marketdata                                      # noqa: E402

EST = fakes.EST
DAY = "2026-12-14"


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("%sT%s:%02d" % (DAY, hhmm, int(sec))).replace(tzinfo=EST)


def market():
    return marketdata.LiveMarket(["AAA"], now_fn=lambda: at("09:35"))


def test_an_excluded_print_does_not_move_the_high_or_low_but_does_count_in_the_volume():
    m = market()
    m.on_trade("AAA", 100.0, 100, at("09:34", 1.0))
    m.on_trade("AAA", 105.0, 100, at("09:34", 20.0), conditions=["I"])     # odd lot: excluded
    m.on_trade("AAA", 95.0, 100, at("09:34", 30.0), conditions=["Z"])      # out of sequence: excluded
    m.seal_all(at("09:35", 1))
    bar = m.bars_for("AAA")[-1]
    assert bar["h"] == 100.0, "an excluded print set the high: %r" % (bar,)
    assert bar["l"] == 100.0, "an excluded print set the low: %r" % (bar,)
    assert bar["o"] == 100.0 and bar["c"] == 100.0, bar
    assert bar["v"] == 300.0, "the excluded prints were dropped from the volume: %r" % (bar,)


def test_the_first_priced_print_opens_the_bar_even_after_excluded_ones():
    m = market()
    m.on_trade("AAA", 99.0, 100, at("09:34", 1.0), conditions=["4"])       # derivatively priced
    m.on_trade("AAA", 100.5, 100, at("09:34", 2.0))
    m.seal_all(at("09:35", 1))
    bar = m.bars_for("AAA")[-1]
    assert bar["o"] == 100.5 and bar["c"] == 100.5 and bar["h"] == 100.5 and bar["l"] == 100.5, bar
    assert bar["v"] == 200.0, bar


def test_a_minute_with_no_priced_print_writes_no_bar():
    m = market()
    m.on_trade("AAA", 99.0, 100, at("09:34", 1.0), conditions=["B"])       # average price trade
    m.on_trade("AAA", 99.5, 100, at("09:34", 2.0), conditions=["W"])
    assert m.seal_all(at("09:35", 1)) == []
    assert m.bars_for("AAA") == [], "a bar with no price was written"
    assert not m.bucket.get("AAA")


def test_a_regular_print_is_unchanged():
    m = market()
    m.on_trade("AAA", 100.0, 100, at("09:34", 1.0), conditions=["@"])
    m.on_trade("AAA", 101.0, 100, at("09:34", 2.0), conditions=[])
    m.seal_all(at("09:35", 1))
    bar = m.bars_for("AAA")[-1]
    assert (bar["o"], bar["h"], bar["l"], bar["c"], bar["v"]) == (100.0, 101.0, 100.0, 101.0, 200.0), bar


def test_the_stream_passes_the_frame_conditions_through():
    """The builder cannot filter what the stream does not hand it: the frame's `c` must reach it."""
    seen = {}

    class M:
        def on_trade(self, sym, price, size, ts, exchange=None, conditions=None):
            seen["conditions"] = conditions

        def on_quote(self, *a, **kw):
            pass

        def on_status(self, *a, **kw):
            pass

        def on_bar_msg(self, *a, **kw):
            pass

    stream = marketdata.SipStream("k", "s", M(), "wss://example.invalid")
    stream.handle([{"T": "t", "S": "AAA", "p": 100.0, "s": 5, "t": "2026-12-14T14:34:01Z",
                     "c": ["I", "@"], "x": "V", "z": "C"}])
    assert seen.get("conditions") == ["I", "@"], seen
