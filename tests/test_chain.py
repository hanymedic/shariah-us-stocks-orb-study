"""The append-only hash chain: writing, verifying, and catching every kind of tampering."""
import json
import os

import pytest


def rows(path):
    return [json.loads(x) for x in open(path) if x.strip()]


def write_rows(path, recs):
    with open(path, "w") as f:
        for r in recs:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


# ---------------------------------------------------------------- writing
def test_append_sets_prev_hash_and_head(eng):
    a = eng.append_log("system.jsonl", {"event": "a"})
    b = eng.append_log("decisions.jsonl", {"kind": "b"})
    assert a["prev"] == "genesis"
    assert b["prev"] == a["hash"], "one chain across files: b follows a even in another file"
    head = json.load(open(eng.HEAD_PATH))
    assert head["head"] == b["hash"] and head["file"] == "decisions.jsonl"


def test_recompute_hash_matches_writer(eng):
    rec = eng.append_log("system.jsonl", {"event": "x", "n": 1, "nested": {"b": 2, "a": 1}})
    assert eng.recompute_hash(rec) == rec["hash"]


def test_hash_is_16_hex(eng):
    rec = eng.append_log("system.jsonl", {"event": "x"})
    assert len(rec["hash"]) == 16 and int(rec["hash"], 16) >= 0


def test_unicode_records_round_trip(eng):
    eng.append_log("decisions.jsonl", {"reason_ar": "شراء: الشروط السبعة اتحققت"})
    ok, n, _ = eng.verify_chain(eng.LOG)
    assert ok and n == 1


def test_many_records_verify(eng):
    for i in range(300):
        eng.append_log(["system.jsonl", "rejections.jsonl", "equity.jsonl"][i % 3], {"i": i})
    ok, n, first = eng.verify_chain(eng.LOG)
    assert ok and n == 300 and first["i"] == 0


# ---------------------------------------------------------------- tampering is caught
@pytest.fixture
def chain3(eng):
    for i in range(6):
        eng.append_log("system.jsonl" if i % 2 else "decisions.jsonl", {"i": i})
    return eng


def test_edit_content_fails(chain3):
    p = os.path.join(chain3.LOG, "decisions.jsonl")
    recs = rows(p)
    recs[1]["i"] = 999                      # hash left as it was
    write_rows(p, recs)
    with pytest.raises(chain3.ChainIntegrityError, match="content does not match its hash"):
        chain3.verify_chain(chain3.LOG)


def test_edit_and_rehash_one_record_breaks_the_next_link(chain3):
    p = os.path.join(chain3.LOG, "decisions.jsonl")
    recs = rows(p)
    recs[0]["i"] = 999
    recs[0]["hash"] = chain3.recompute_hash(recs[0])   # a forger re-hashes the edited line
    write_rows(p, recs)
    with pytest.raises(chain3.ChainIntegrityError):
        chain3.verify_chain(chain3.LOG)


def test_delete_middle_line_fails(chain3):
    p = os.path.join(chain3.LOG, "system.jsonl")
    recs = rows(p)
    write_rows(p, [recs[0], recs[2]])
    with pytest.raises(chain3.ChainIntegrityError):
        chain3.verify_chain(chain3.LOG)


def test_reorder_lines_fails(chain3):
    p = os.path.join(chain3.LOG, "system.jsonl")
    recs = rows(p)
    write_rows(p, [recs[1], recs[0], recs[2]])
    with pytest.raises(chain3.ChainIntegrityError):
        chain3.verify_chain(chain3.LOG)


def test_garbage_line_fails(chain3):
    with open(os.path.join(chain3.LOG, "system.jsonl"), "a") as f:
        f.write("{not json\n")
    with pytest.raises(chain3.ChainIntegrityError, match="not a JSON record"):
        chain3.verify_chain(chain3.LOG)


def test_record_without_hash_fails(chain3):
    with open(os.path.join(chain3.LOG, "system.jsonl"), "a") as f:
        f.write(json.dumps({"event": "sneaked in"}) + "\n")
    with pytest.raises(chain3.ChainIntegrityError, match="carries no hash"):
        chain3.verify_chain(chain3.LOG)


def test_head_pointing_at_old_record_fails(chain3):
    recs = rows(os.path.join(chain3.LOG, "decisions.jsonl"))
    json.dump({"head": recs[0]["hash"]}, open(chain3.HEAD_PATH, "w"))
    with pytest.raises(chain3.ChainIntegrityError, match="not the last record"):
        chain3.verify_chain(chain3.LOG)


def test_duplicate_line_fails(chain3):
    p = os.path.join(chain3.LOG, "system.jsonl")
    recs = rows(p)
    write_rows(p, recs + [recs[-1]])
    with pytest.raises(chain3.ChainIntegrityError):
        chain3.verify_chain(chain3.LOG)


def test_truncating_a_file_without_touching_head_is_caught(chain3):
    """head.json carries each file's record count and tip; a file cut short no longer matches."""
    head_file = json.load(open(chain3.HEAD_PATH))["file"]
    victim = "decisions.jsonl" if head_file != "decisions.jsonl" else "system.jsonl"
    p = os.path.join(chain3.LOG, victim)
    recs = rows(p)
    write_rows(p, recs[:-1])
    with pytest.raises(chain3.ChainIntegrityError):
        chain3.verify_chain(chain3.LOG)


def test_head_manifest_lists_every_file(chain3):
    head = json.load(open(chain3.HEAD_PATH))
    assert set(head["files"]) == {"decisions.jsonl", "system.jsonl"}
    for name, f in head["files"].items():
        recs = rows(os.path.join(chain3.LOG, name))
        assert f["count"] == len(recs) and f["last"] == recs[-1]["hash"]


def test_friday_pre_unification_tail_deletion_is_caught(eng, friday_log):
    """Deviation 11: before 13:29:40 ET each file had its own chain. Deleting the last
    pre-unification record of a file left every remaining link intact, because no record pointed
    at it. The chain_unified record names each file's head at the transition; the verifier now
    checks those names."""
    p = os.path.join(friday_log, "rejections.jsonl")
    recs = rows(p)
    cut = next(i for i in range(len(recs) - 1) if recs[i + 1]["prev"] != recs[i]["hash"])
    write_rows(p, recs[:cut] + recs[cut + 1:])
    with pytest.raises(eng.ChainIntegrityError):
        eng.verify_chain(friday_log)


def test_strict_false_reports_instead_of_raising(chain3):
    p = os.path.join(chain3.LOG, "system.jsonl")
    recs = rows(p)
    recs[0]["i"] = -1
    write_rows(p, recs)
    ok, n, first = chain3.verify_chain(chain3.LOG, strict=False)
    assert ok is False and "content does not match" in chain3.LAST_VERIFY_ERROR
    rep = chain3.verify_report(chain3.LOG)
    assert rep["ok"] is False and rep["error"]


def test_empty_log_dir_fails(eng):
    with pytest.raises(eng.ChainIntegrityError, match="no log files"):
        eng.verify_chain(eng.LOG)


# ---------------------------------------------------------------- the recorded Friday session
def test_friday_log_verifies(eng, friday_log):
    rep = eng.verify_report(friday_log)
    assert rep["ok"], rep["error"]
    assert rep["head"] == "4130e7c91465397c"
    assert rep["records_in_head_chain"] == 282
    assert rep["total_records"] == 1032
    assert [b["event"] for b in rep["chain_restarts"]] == ["chain_unified"]


def test_friday_log_tamper_meta_reason_is_caught(eng, friday_log):
    """The exact proof the builder gave: change 680.00 to 680.09 in the META exit reason."""
    p = os.path.join(friday_log, "decisions.jsonl")
    txt = open(p).read()
    assert "680.00 <= 680.44" in txt
    open(p, "w").write(txt.replace("680.00 <= 680.44", "680.09 <= 680.44"))
    with pytest.raises(eng.ChainIntegrityError, match="decisions.jsonl line 5"):
        eng.verify_chain(friday_log)
