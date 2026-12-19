"""python3 -I check_manifest.py <manifest> <extracted-root>: sha256 + size of every listed file, and files not listed."""
import hashlib, os, sys
man, root = sys.argv[1], sys.argv[2]
listed, bad = {}, []
for line in open(man):
    if not line.strip() or line.startswith("#"):
        continue
    sha, size, path = line.split(None, 2)
    listed[path.strip()] = (sha, int(size))
for path, (sha, size) in sorted(listed.items()):
    p = os.path.join(root, path)
    if not os.path.isfile(p):
        bad.append(("missing", path)); continue
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != sha or os.path.getsize(p) != size:
        bad.append(("mismatch", path, h.hexdigest(), os.path.getsize(p)))
extra = []
for dp, _, fs in os.walk(root):
    for fn in fs:
        rel = os.path.relpath(os.path.join(dp, fn), root)
        if rel not in listed:
            extra.append(rel)
print("listed", len(listed), "bad", len(bad), "not listed", len(extra))
for b in bad: print(b)
for e in extra: print("extra", e)
