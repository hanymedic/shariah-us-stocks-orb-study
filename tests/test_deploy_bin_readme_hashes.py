"""The table in monday/deploy/bin/README.md is the tree's record of what each script is, and the deploy
uses it to decide whether the file main carries is the file it means to install (v166: install only when
main carries the fixed copy and its hash is confirmed, otherwise exclude the file and write the exclusion
in the deploy record). A hash in that table that does not match the file is the record disagreeing with
the tree, which is how a deploy installs something nobody checked.

The `this tree` hash is the last 16-hex value in the row's second cell: a row that has diverged from the
installed copy names both, installed first.
"""
import hashlib
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "monday", "deploy", "bin")
README = os.path.join(BIN, "README.md")


def _rows():
    out = {}
    for line in open(README):
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        name = cells[0].strip("`")
        hashes = re.findall(r"`([0-9a-f]{16})`", cells[1])
        out[name] = hashes[-1] if hashes else None
    return out


def _tree_hash(name):
    with open(os.path.join(BIN, name), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def test_every_script_in_the_directory_has_a_row():
    on_disk = {n for n in os.listdir(BIN) if n.startswith("pt")}
    assert on_disk == set(_rows()), sorted(on_disk ^ set(_rows()))


def test_the_tree_hash_in_each_row_is_the_file():
    wrong = {name: (recorded, _tree_hash(name))
             for name, recorded in _rows().items()
             if recorded != _tree_hash(name)}
    assert not wrong, "README hash does not match the file (recorded, actual): %s" % wrong
