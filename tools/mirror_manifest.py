#!/usr/bin/env python3
"""Hash a tree and compare it with another tree's hashes. Reads only.

The rule this serves: `main` on GitHub mirrors the live tree on the box, and the live tree is the
source of truth. See MIRROR.md at the repository root.

Usage:
    python3 tools/mirror_manifest.py --root /opt/paper-trading > live.manifest
    python3 tools/mirror_manifest.py --root /tmp/mirror-main    > main.manifest
    python3 tools/mirror_manifest.py --compare live.manifest main.manifest

A manifest is one line per file, sorted by path:

    <sha256>\t<relative path>

`--compare` prints the counts and every differing path with both hashes, and exits 1 when anything
differs, so a caller can gate on it.

Nothing here writes to the tree it reads.
"""
import argparse
import hashlib
import os
import sys

# Directories never walked, on either side.
EXCLUDED_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".venv", "venv", "env", "node_modules", ".tox", ".eggs",
}
# Path prefixes never walked. The live state store is not source.
EXCLUDED_PREFIXES = (
    "var/lib/paper-trading",
    # generated renders and harness output: named exclusions, see MIRROR.md
    "portal/screenshots",
    "legacy/engine/harness/out",
)
# Name shapes never hashed: pre-deploy backups, bytecode, logs, secrets, state.
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".log", ".pid", ".lock")
EXCLUDED_NAMES = {
    ".env", ".git", "htpasswd", ".htpasswd", ".netrc", ".pgpass",
    # host artefacts and generated output, named in MIRROR.md: a deploy marker, the host's
    # dotless copy of .gitignore, and renders that differ every time the page is shot
    "DEPLOYED", "gitignore",
    "credentials", "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml",
    "state.json", "state.db", "paper-trading.db",
}
# A name that starts like this is a pre-deploy backup: .pre-2026-12-13T2211-engine.py
EXCLUDED_NAME_PREFIXES = (".pre-",)


def excluded(rel_path, name):
    parts = rel_path.split(os.sep)
    if any(p in EXCLUDED_DIRS for p in parts[:-1]):
        return True
    for prefix in EXCLUDED_PREFIXES:
        if rel_path == prefix or rel_path.startswith(prefix + "/"):
            return True
    if name in EXCLUDED_NAMES:
        return True
    if name.startswith(EXCLUDED_NAME_PREFIXES):
        return True
    if name.endswith(EXCLUDED_SUFFIXES):
        return True
    if name.endswith(".json") and name.endswith((".state.json",)):
        return True
    return False


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(root):
    root = os.path.abspath(root)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if excluded(rel, name):
                continue
            try:
                out.append((rel, sha256_file(full)))
            except OSError as exc:
                print("unreadable: %s (%s)" % (rel, exc), file=sys.stderr)
    out.sort()
    return out


def read_manifest(path):
    rows = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            digest, _, rel = line.partition("\t")
            if not rel:
                continue
            rows[rel] = digest
    return rows


def compare(a_path, b_path):
    a = read_manifest(a_path)
    b = read_manifest(b_path)
    only_a = sorted(set(a) - set(b))
    only_b = sorted(set(b) - set(a))
    common = sorted(set(a) & set(b))
    differ = [rel for rel in common if a[rel] != b[rel]]
    compared = len(common) + len(only_a) + len(only_b)
    identical = len(common) - len(differ)
    print("%d files compared, %d identical, %d different" % (compared, identical, len(differ) + len(only_a) + len(only_b)))
    for rel in differ:
        print("DIFFERS      %s\n  live %s\n  repo %s" % (rel, a[rel], b[rel]))
    for rel in only_a:
        print("ONLY IN LIVE %s\n  live %s" % (rel, a[rel]))
    for rel in only_b:
        print("ONLY IN REPO %s\n  repo %s" % (rel, b[rel]))
    return 0 if not (differ or only_a or only_b) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Hash a tree, or compare two manifests.")
    ap.add_argument("--root", help="tree to hash (default: the repository root this script sits in)")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"),
                    help="compare two manifests: A is the live tree, B is the repository")
    args = ap.parse_args(argv)
    if args.compare:
        return compare(*args.compare)
    root = args.root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel, digest in manifest(root):
        print("%s\t%s" % (digest, rel))
    return 0


if __name__ == "__main__":
    sys.exit(main())
