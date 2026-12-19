"""V5O: the V5 overlap describes the books as they are now (SPEC §8.1, §8.2, §8.6).

V5 used to fill at the decision ask, like V0, so the overlap only compared prices and said the fill
time could not be seen. From v10 V5 rests its own limit (5 bps, cap 6 bps) against the recorded ask
path. The two books can now fill at different prices, at different seconds, or one of them not at
all, and the overlap has to count and say each of those.
"""
from monday.report import v5_overlap


def _sent(book, sym, arrival, limit):
    return {"kind": "book_entry_sent", "book": book, "symbol": sym, "limit": limit,
            "arrival": arrival, "t": arrival[11:16]}


def _filled(book, sym, arrival, entry, fill_t, how):
    return {"kind": "book_entry", "book": book, "symbol": sym, "entry": entry, "t": fill_t[11:16],
            "window": {"arrival": arrival, "fill_t": fill_t, "fill_how": how}}


def _unfilled(book, sym, arrival):
    return {"kind": "book_entry_unfilled", "book": book, "symbol": sym, "arrival": arrival,
            "fill_how": "cancelled", "t": arrival[11:16]}


A1 = "2026-12-14T10:00:02.500000-05:00"
A2 = "2026-12-14T10:30:02.500000-05:00"
A3 = "2026-12-14T11:00:02.500000-05:00"


def rows():
    return [
        # both fill: V0 waits 6 s for the ask to come back, V5 fills on arrival two cents higher
        _sent("V0", "AAA", A1, 100.02), _sent("V5", "AAA", A1, 100.05),
        _filled("V0", "AAA", A1, 100.02, "2026-12-14T10:00:08.500000-05:00", "waited"),
        _filled("V5", "AAA", A1, 100.04, "2026-12-14T10:00:02.500000-05:00", "on_arrival"),
        # only V5 fills: the ask came down to V5's limit and never to V0's
        _sent("V0", "BBB", A2, 50.01), _sent("V5", "BBB", A2, 50.03),
        _unfilled("V0", "BBB", A2),
        _filled("V5", "BBB", A2, 50.03, "2026-12-14T10:30:04.500000-05:00", "waited"),
        # neither fills
        _sent("V0", "CCC", A3, 20.01), _sent("V5", "CCC", A3, 20.02),
        _unfilled("V0", "CCC", A3), _unfilled("V5", "CCC", A3),
    ]


def test_the_overlap_counts_what_each_book_filled_of_the_same_sends():
    out = v5_overlap(rows())
    assert out["sent_together"] == 3
    assert out["overlapping_entries"] == 1
    assert out["v5_only"] == 1 and out["v0_only"] == 0 and out["neither"] == 1


def test_the_price_and_the_second_of_the_fill_are_measured_on_the_pairs_both_filled():
    out = v5_overlap(rows())
    assert out["mean_diff_cents"] == 2.0
    assert out["mean_fill_seconds_diff"] == -6.0, "V5 filled 6 s before V0 on the recorded path"
    p = out["pairs"][0]
    assert p["v0_fill_how"] == "waited" and p["v5_fill_how"] == "on_arrival"


def test_the_text_says_v5_rests_its_own_limit_not_that_it_fills_with_v0():
    out = v5_overlap(rows())
    assert "not observable" not in out["fill_time_difference"]
    assert "both regimes fill in the same minute" not in out["fill_time_difference"]
    assert "5 bps" in out["honest_limit"] and "own limit" in out["honest_limit"]
    assert "only a real session" in out["honest_limit"]


def test_a_pair_is_the_same_send_not_the_same_fill_minute():
    # V0 and V5 filled the same name in the same minute, but from two different sends: not a pair
    r = [_sent("V0", "AAA", A1, 100.02), _sent("V5", "AAA", A2, 100.05),
         _filled("V0", "AAA", A1, 100.02, "2026-12-14T10:30:08.000000-05:00", "waited"),
         _filled("V5", "AAA", A2, 100.04, "2026-12-14T10:30:03.000000-05:00", "on_arrival")]
    assert v5_overlap(r)["overlapping_entries"] == 0


def test_the_report_prints_the_unpaired_counts(tmp_path):
    from monday import report
    lines = report.v5_overlap_lines(v5_overlap(rows()))
    text = "\n".join(lines)
    assert "V5 only 1" in text and "V0 only 0" in text and "neither 1" in text
