"""The Monday chain: every file covered, every hash recomputed, sessions linked.

The chain is the only reason any number in the report can be trusted, so the tests are about what
it refuses: an edited record, a deleted line, a deleted tail, a reordered pair, an inserted record,
and a session whose predecessor's last record is gone.
"""
import json
import os

import pytest

from monday.chain import Chain, ChainIntegrityError

FILES = ("system.jsonl", "universe.jsonl", "decisions.jsonl", "books.jsonl", "paired.jsonl")


def chain(tmp_path):
    return Chain(str(tmp_path / "log"), FILES)


def fill(ch, n=6):
    for i in range(n):
        ch.append(FILES[i % len(FILES)], {"kind": "r%d" % i, "ts_et": "2026-12-14 10:0%d:00 ET" % i})
    return ch


def lines(ch, name):
    return [json.loads(x) for x in open(os.path.join(ch.log_dir, name)) if x.strip()]


def rewrite(ch, name, rows):
    with open(os.path.join(ch.log_dir, name), "w") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


def test_a_clean_chain_verifies_and_counts_every_file(tmp_path):
    ch = fill(chain(tmp_path))
    ok, n, first = ch.verify()
    assert ok and n == 6 and first["kind"] == "r0"
    assert set(ch.report()["files"]) == set(FILES)


def test_an_edited_record_fails_on_recomputation(tmp_path):
    ch = fill(chain(tmp_path))
    rows = lines(ch, "decisions.jsonl")
    rows[0]["kind"] = "edited"
    rewrite(ch, "decisions.jsonl", rows)
    ok, _, _ = ch.verify(strict=False)
    assert not ok and "does not match its hash" in ch.last_error


def test_a_deleted_line_fails(tmp_path):
    ch = fill(chain(tmp_path), 9)
    rows = lines(ch, "books.jsonl")
    rewrite(ch, "books.jsonl", rows[:1] + rows[2:])
    ok, _, _ = ch.verify(strict=False)
    assert not ok and ch.last_error


def test_a_deleted_tail_fails_on_the_manifest(tmp_path):
    ch = fill(chain(tmp_path), 8)
    rows = lines(ch, "paired.jsonl")
    rewrite(ch, "paired.jsonl", rows[:-1])
    ok, _, _ = ch.verify(strict=False)
    assert not ok and ch.last_error


def test_a_reordered_pair_fails(tmp_path):
    ch = fill(chain(tmp_path), 12)
    rows = lines(ch, "universe.jsonl")
    rows[0], rows[1] = rows[1], rows[0]
    rewrite(ch, "universe.jsonl", rows)
    ok, _, _ = ch.verify(strict=False)
    assert not ok


def test_an_inserted_record_fails(tmp_path):
    ch = fill(chain(tmp_path), 8)
    rows = lines(ch, "system.jsonl")
    fake = dict(rows[0], kind="inserted", hash="deadbeefdeadbeef")
    rewrite(ch, "system.jsonl", [rows[0], fake] + rows[1:])
    ok, _, _ = ch.verify(strict=False)
    assert not ok


def test_a_genesis_restart_without_a_boundary_fails(tmp_path):
    ch = fill(chain(tmp_path), 6)
    rows = lines(ch, "system.jsonl")
    extra = dict(rows[-1], prev="genesis", kind="sneaky")
    ch.append("system.jsonl", {"kind": "after"})
    rows = lines(ch, "system.jsonl")
    rows.insert(1, dict(rows[0], prev="genesis", kind="sneaky", hash="aaaabbbbccccdddd"))
    rewrite(ch, "system.jsonl", rows)
    ok, _, _ = ch.verify(strict=False)
    assert not ok


def test_a_session_links_to_the_previous_head(tmp_path):
    day1 = Chain(str(tmp_path / "d1"), FILES)
    fill(day1, 4)
    prev = day1.head()
    day2 = Chain(str(tmp_path / "d2"), FILES)
    day2.start_session(prev, at="2026-12-15 09:20:00 ET", previous_session=prev)
    day2.append("system.jsonl", {"event": "session_link", "carry": prev})
    fill(day2, 3)
    ok, n, first = day2.verify()
    assert ok and first["event"] == "session_link"
    assert lines(day2, "system.jsonl")[0]["prev"] == prev


def test_an_unknown_file_is_refused_rather_than_written_unchained(tmp_path):
    ch = chain(tmp_path)
    with pytest.raises(KeyError):
        ch.append("not_in_the_set.jsonl", {"kind": "x"})


def test_a_tail_pass_accepts_records_from_two_files_written_between_checks(tmp_path):
    """A record's `prev` is the head of the whole chain, not the last line of its own file.

    The engine writes several files every cycle. Requiring each new record to point at the previous
    line of its own file reported `chain_broken` on an intact chain from the second cycle of the day,
    which put a false broken-chain on the portal and a `chain_broken` alert in the watchdog every
    cycle.
    """
    ch = chain(tmp_path)
    ch.append("system.jsonl", {"kind": "one"})
    ch.append("universe.jsonl", {"kind": "two"})
    assert ch.report()["ok"], "the full pass disagreed with the chain"
    ch.append("system.jsonl", {"kind": "three"})
    ch.append("decisions.jsonl", {"kind": "four"})
    ch.append("system.jsonl", {"kind": "five"})
    tail = ch.report(tail=True)
    assert tail["ok"], tail["error"]
    assert tail["verified"] == "tail" and tail["verified_since_checkpoint"] == 3


def test_a_tail_pass_still_refuses_a_record_that_points_at_nothing_before_it(tmp_path):
    """The check that replaced the wrong one must still catch a rewritten link."""
    from monday.chain import recompute_hash
    ch = chain(tmp_path)
    ch.append("system.jsonl", {"kind": "one"})
    assert ch.report()["ok"]
    ch.append("system.jsonl", {"kind": "two"})
    rows = lines(ch, "system.jsonl")
    rows[-1]["prev"] = "0000000000000000"           # a link to a record that never existed
    rows[-1]["hash"] = recompute_hash(rows[-1])     # and the hash to match, so only the link is wrong
    rewrite(ch, "system.jsonl", rows)
    tail = ch.report(tail=True)
    assert not tail["ok"], tail
    assert ("not a record written before it" in tail["error"]
            or "not reachable from the head" in tail["error"]), tail["error"]
