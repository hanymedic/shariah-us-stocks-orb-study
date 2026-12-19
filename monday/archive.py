"""The day's session record, kept after the day: `<sessions root>/<session_date>/`.

PT_HOME (`/var/lib/paper-trading/current` on the box) is one plain directory that every session
overwrites, so on its own it holds one day. The portal's performance view reads one directory per
trading day under its `--sessions` root, and nothing used to write those directories. At the end of
each session - after the confirmation, where the engine finishes the day - this copies the files the
performance view reads into `<root>/<session_date>/`.

Rules this module keeps:

* **One place for the path.** The root is `$PT_SESSIONS` when it is set, otherwise
  `DEFAULT_SESSIONS_ROOT`. Nothing else in the engine names it.
* **Atomic.** The copy is built in a temporary directory inside the root and renamed into place, so
  a reader sees the previous archive or the new one, never a half-written day.
* **Never less.** An archive that already exists for the day is replaced only by a copy that is at
  least as complete: every file it holds is in the new copy, and the new payload's `asof` is not
  older. Otherwise the existing archive stays and the result says why.
* **Only that day.** The payload's own `asof` must fall on the session date it is filed under; a
  payload left from another day is refused rather than archived under the wrong name.
* **Only these files.** PT_HOME also holds credentials; the archive copies a named list and nothing
  else.
"""
import json
import os
import shutil
import tempfile

DEFAULT_SESSIONS_ROOT = "/var/lib/paper-trading/sessions"
SESSIONS_ENV = "PT_SESSIONS"

# What the portal's performance view reads from a session directory (portal/performance.py reads
# portal_live.json), plus the confirmation's own record of how the day ended. The first is required.
PAYLOAD = "portal_live.json"
ARCHIVED_FILES = (PAYLOAD, "close_confirmation.json")


def sessions_root(env=None):
    """Where the dated session directories live: $PT_SESSIONS, else the box's default."""
    env = os.environ if env is None else env
    return os.path.abspath(env.get(SESSIONS_ENV) or DEFAULT_SESSIONS_ROOT)


def _load(path):
    try:
        with open(path) as f:
            doc = json.load(f)
    except Exception:
        return None
    return doc if isinstance(doc, dict) else None


def _asof(doc):
    v = (doc or {}).get("asof")
    return str(v) if v else ""


def _day_of(doc):
    """The date a payload describes, the way the performance view reads it."""
    v = (doc or {}).get("session_date") or _asof(doc)
    v = str(v or "")
    return v[:10] if len(v) >= 10 else ""


def _less_than(existing_dir, new_files, new_payload):
    """Why the new copy would hold less than the archive that is there, or None when it does not."""
    try:
        have = sorted(n for n in os.listdir(existing_dir) if n in ARCHIVED_FILES)
    except OSError:
        return None
    missing = [n for n in have if n not in new_files]
    if missing:
        return "the archive holds %s and this copy does not" % ", ".join(missing)
    old = _asof(_load(os.path.join(existing_dir, PAYLOAD)))
    new = _asof(new_payload)
    if old and (not new or new < old):
        return "the archive's payload is as of %s and this copy's is as of %s" % (old, new or "nothing")
    return None


def _same(existing_dir, home, names):
    for n in names:
        a, b = os.path.join(existing_dir, n), os.path.join(home, n)
        try:
            with open(a, "rb") as fa, open(b, "rb") as fb:
                if fa.read() != fb.read():
                    return False
        except OSError:
            return False
    return set(n for n in os.listdir(existing_dir) if n in ARCHIVED_FILES) == set(names)


def _own_like(path, ref):
    """When run as root (the confirm unit has no User=), give the archive the owner of PT_HOME, so
    the engine's own user can replace it later instead of finding a root-owned directory."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        st = os.stat(ref)
        os.chown(path, st.st_uid, st.st_gid)
    except OSError:
        pass


def archive_session(home, day, root=None):
    """Copy the day's record from `home` into `<root>/<day>/`. Returns what it did, never raises
    for a missing or refused copy (an OSError from the filesystem does propagate)."""
    root = os.path.abspath(root or sessions_root())
    out = {"day": day, "root": root, "path": os.path.join(root, day or ""), "archived": False}
    if not day or len(str(day)) != 10:
        out["reason"] = "no session date to file the record under"
        return out
    payload = _load(os.path.join(home, PAYLOAD))
    if payload is None:
        out["reason"] = "%s has no readable %s" % (home, PAYLOAD)
        return out
    if _day_of(payload) != day:
        out["reason"] = ("the payload in %s is for %s, not %s: a record from another day is not filed "
                         "under this one" % (home, _day_of(payload) or "no date", day))
        return out
    names = [n for n in ARCHIVED_FILES if os.path.isfile(os.path.join(home, n))]
    dest = os.path.join(root, day)
    created_root = not os.path.isdir(root)
    os.makedirs(root, exist_ok=True)
    if created_root:
        _own_like(root, home)
    if os.path.isdir(dest):
        why = _less_than(dest, names, payload)
        if why:
            out["reason"] = "kept the existing archive: " + why
            out["kept"] = True
            return out
        if _same(dest, home, names):
            out["reason"] = "the archive already holds this record"
            out["unchanged"] = True
            return out
    tmp = tempfile.mkdtemp(prefix=".%s.tmp-" % day, dir=root)
    try:
        for n in names:
            shutil.copy2(os.path.join(home, n), os.path.join(tmp, n))
            with open(os.path.join(tmp, n), "rb") as f:
                os.fsync(f.fileno())
            _own_like(os.path.join(tmp, n), home)
        os.chmod(tmp, 0o755)
        _own_like(tmp, home)
        old = None
        if os.path.isdir(dest):
            # a directory cannot be renamed over a non-empty one: move the old aside first, then the
            # new into place. A reader in between sees the day absent for an instant, never partial.
            old = tempfile.mkdtemp(prefix=".%s.old-" % day, dir=root)
            os.rmdir(old)
            os.rename(dest, old)
        os.rename(tmp, dest)
        tmp = None
        if old:
            shutil.rmtree(old, ignore_errors=True)
    finally:
        if tmp and os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
    try:
        fd = os.open(root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    out.update({"archived": True, "files": names, "asof": _asof(payload)})
    return out
