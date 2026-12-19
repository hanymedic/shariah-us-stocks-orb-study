"""EA-31: account B's pull list keeps walking the runner after half one's target.

On main, exit_reads returned after B's first exit, so the runner's later exit minute (EMA9 / VWAP
candle exit, runner stop, flatten) was never in the pull list and the gate could pass without it.
"""
from monday.replay import books as B
from monday.replay import tape_coverage as TC


def _bar(o, h, l, c, v=1000):
    return {"o": o, "h": h, "l": l, "c": c, "v": v}


def _day():
    # 10 quiet minutes at 50, entry at bar 10, half one's target (50.65) at bar 15, then the
    # runner climbs and a candle closes far under EMA9 / VWAP at bar 25
    bars = [_bar(50.0, 50.05, 49.95, 50.0) for _ in range(16)]
    bars[15] = _bar(50.4, 50.80, 50.35, 50.7)
    bars += [_bar(50.9, 51.1, 50.85, 51.0) for _ in range(9)]      # 16..24, above the entry
    bars.append(_bar(51.0, 51.0, 50.2, 50.25))                     # 25: closes below EMA9
    bars += [_bar(50.3, 50.4, 50.2, 50.3) for _ in range(20)]
    return _number(bars)


def _number(bars):
    for i, b in enumerate(bars):
        b["i"] = i
    return bars


def test_the_runner_exit_minute_is_in_b_pull_list():
    reads = TC.exit_reads(_day(), 10, 50.0, B.B_ACCOUNT, flat_i=40)
    assert reads.get(15) == TC.exit_role("B") and reads.get(16) == TC.close_role("B"), reads
    assert reads.get(25) == TC.exit_role("B"), reads          # the runner's candle exit
    assert reads.get(26) == TC.close_role("B"), reads         # its quote, close + latency
    assert 40 not in reads, reads                             # the runner left before the flatten


def test_a_runner_still_open_at_the_flatten_asks_for_the_flatten_minutes():
    bars = _number(_day()[:25] + [_bar(51.0, 51.1, 50.9, 51.05) for _ in range(30)])
    reads = TC.exit_reads(bars, 10, 50.0, B.B_ACCOUNT, flat_i=40)
    assert reads.get(15) == TC.exit_role("B"), reads
    assert reads.get(40) == TC.exit_role("B") and reads.get(41) == TC.close_role("B"), reads


def test_an_a_book_still_stops_at_its_one_exit():
    # a control: A has one exit, so its list is unchanged by the fix
    reads = TC.exit_reads(_day(), 10, 50.0, B.BOOKS[0], flat_i=40)
    assert len(reads) == 2, reads
