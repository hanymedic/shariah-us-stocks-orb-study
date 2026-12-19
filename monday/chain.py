"""One hash chain across every Monday log file, verified by recomputing every hash.

Friday's engine keeps its own chain in engine/engine.py, untouched, so Friday's log stays
reproducible. This module is the Monday chain and it is deliberately the same construction:

    hash = sha256(prev + canonical_json(record without hash))[:16]

`prev` is the hash of the record written immediately before this one, in any file. There is one
chain, not one per file, so no single log can be edited, shortened or reordered on its own.
head.json carries the head and, for each file, its record count and last hash: a file cut short at
its end breaks no link, and only that manifest makes the missing tail visible.

Two things are new for Monday:
  * the file set is a parameter, so the new logs (universe, shadow, accounts, books, paired,
    preopen, watchdog) are covered without editing this module again;
  * a session's first record points at the previous session's last hash (`carry`), so the chain
    links sessions and a deleted final record of an earlier session shows up in the next one.

Verification recomputes the hash from each record's content and compares it with the hash the line
stores, then checks the joins. A record whose content was edited with its stored hash left alone
fails on the recomputation, which is the check Friday's first verifier was missing.
"""
import hashlib
import json
import os
import threading

CHAIN_BOUNDARY_EVENTS = frozenset({"chain_unified", "session_link"})


class ChainIntegrityError(RuntimeError):
    """A record does not hash to what it stores, or the chain does not join up."""


def canonical(rec):
    return json.dumps(rec, sort_keys=True, separators=(",", ":"))


def recompute_hash(rec):
    r = dict(rec)
    r.pop("hash", None)
    return hashlib.sha256(((r.get("prev") or "") + canonical(r)).encode()).hexdigest()[:16]


class Chain:
    def __init__(self, log_dir, files, head_name="head.json"):
        self.log_dir = log_dir
        self.files = tuple(files)
        self.head_path = os.path.join(log_dir, head_name)
        self.last_error = None
        self.restarts = []
        self._lock = threading.Lock()
        # the checkpoint a cycle verifies from: {file: {"count", "offset", "last"}}, set by a full
        # report() and moved forward by each tail report()
        self._verified = None
        os.makedirs(log_dir, exist_ok=True)

    # ---------------------------------------------------------------- writing
    def _head_doc(self):
        try:
            with open(self.head_path) as f:
                doc = json.load(f)
                return doc if isinstance(doc, dict) else {}
        except Exception:
            return {}

    def head(self):
        return self._head_doc().get("head", "genesis")

    def carry(self):
        return self._head_doc().get("carry")

    def _count(self, path):
        if not os.path.exists(path):
            return 0
        with open(path) as f:
            return sum(1 for line in f if line.strip())

    def start_session(self, previous_head, at=None, previous_session=None):
        """Link this session's chain to the one before it.

        Called once, before the first record of a session. It writes the head forward without
        adding a record, so the first record's prev is the previous session's last hash. The link
        itself is logged as the session's first record by the caller (event `session_link`), which
        is what makes the carry visible in the log rather than only in the manifest.
        """
        with self._os_lock():
            return self._start_session_locked(previous_head, at, previous_session)

    def _start_session_locked(self, previous_head, at, previous_session):
        doc = self._head_doc()
        if doc.get("head") and doc.get("head") != "genesis" and doc.get("carry"):
            return doc  # already linked
        tmp = self.head_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"head": previous_head or "genesis", "carry": previous_head or "genesis",
                       "previous_session": previous_session, "at": at,
                       "files": doc.get("files") or {}}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.head_path)
        return self._head_doc()

    def _os_lock(self, shared=False):
        """An OS-level lock, so two PROCESSES cannot interleave a read-head/write-head pair.

        `self._lock` is a threading.Lock: it serialises threads in one process and nothing else. Two
        processes - the engine and a timer unit - both read the same head and both append, so one
        record's prev points at a head that is no longer the last line, and the chain forks. flock is
        held for the whole read-modify-write and released after, and the lock file is not one of the
        chained files.
        """
        import contextlib
        import fcntl

        @contextlib.contextmanager
        def held():
            path = os.path.join(self.log_dir, ".chain.lock")
            f = open(path, "a+")
            try:
                fcntl.flock(f, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
                yield
            finally:
                try:
                    fcntl.flock(f, fcntl.LOCK_UN)
                finally:
                    f.close()

        return held()

    def append(self, name, rec):
        with self._lock:
            with self._os_lock():
                return self._append_locked(name, rec)

    def _append_locked(self, name, rec):
        if name not in self.files:
            raise KeyError("log file %r is not part of the chain; add it to the file set" % name)
        path = os.path.join(self.log_dir, name)
        doc = self._head_doc()
        prev = doc.get("head", "genesis")
        files = dict(doc.get("files") or {})
        rec = dict(rec)
        rec["prev"] = prev
        rec.setdefault("ts_et", rec.get("ts") or "")
        rec["log"] = name
        rec["hash"] = recompute_hash(rec)
        before = files[name]["count"] if name in files else self._count(path)
        with open(path, "a") as f:
            f.write(canonical(rec) + "\n")
            f.flush()
            os.fsync(f.fileno())
        files[name] = {"count": before + 1, "last": rec["hash"]}
        tmp = self.head_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"head": rec["hash"], "carry": doc.get("carry"), "at": rec.get("ts_et"),
                       "file": name, "files": files}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.head_path)
        return rec

    # ---------------------------------------------------------------- verifying
    def verify(self, strict=True):
        """Recompute every hash, then check the joins, the manifest and reachability.

        Returns (ok, records_in_head_chain, first_record). strict raises instead of returning.

        L31: the reader takes the same OS lock as the writer, in shared mode. `_append_locked` writes
        the record before it replaces head.json, so a reader arriving between those two writes sees a
        head that does not cover the newest record and reports "head is not the last record of any log
        file" - a false chain_broken, which is the fastest way to teach an alert reader that the alert
        means nothing. The writer holds the exclusive lock for one append, so the wait is one append.
        """
        with self._os_lock(shared=True):
            return self._verify_locked(strict)

    def _verify_locked(self, strict=True):
        def fail(detail):
            self.last_error = detail
            if strict:
                raise ChainIntegrityError(detail)
            return (False, 0, None)

        self.last_error = None
        rows_by_file = {}
        for name in self.files:
            path = os.path.join(self.log_dir, name)
            if not os.path.exists(path):
                continue
            rows = []
            with open(path) as f:
                for lineno, line in enumerate(f, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception as e:
                        return fail("%s line %d: not a JSON record (%s)" % (name, lineno, e))
                    stored = rec.get("hash")
                    if not stored:
                        return fail("%s line %d: record carries no hash" % (name, lineno))
                    computed = recompute_hash(rec)
                    if computed != stored:
                        return fail("%s line %d: content does not match its hash (stored %s, recomputed %s, "
                                    "prev %s, ts %s)" % (name, lineno, stored, computed, rec.get("prev"),
                                                         rec.get("ts_et")))
                    rows.append((lineno, rec))
            rows_by_file[name] = rows
        if not rows_by_file:
            return fail("no log files found in %s" % self.log_dir)

        index = {}
        for name, rows in rows_by_file.items():
            for lineno, rec in rows:
                index.setdefault(rec["hash"], []).append((name, lineno))
        dupes = {h: v for h, v in index.items() if len(v) > 1}
        if dupes:
            h, where = next(iter(dupes.items()))
            return fail("hash %s appears %d times: %s" % (h, len(where), where))

        head = self.head()
        tips = {rows[-1][1]["hash"] for rows in rows_by_file.values() if rows}
        if head not in tips:
            return fail("head %s is not the last record of any log file; newest is one of %s"
                        % (head, sorted(tips)))

        restarts = []
        for name, rows in rows_by_file.items():
            for i, (lineno, rec) in enumerate(rows):
                prev = rec.get("prev")
                if prev == "genesis":
                    if i > 0 and rec.get("event") not in CHAIN_BOUNDARY_EVENTS:
                        return fail("%s line %d: starts a new chain at genesis without being a logged boundary"
                                    % (name, lineno))
                    if i > 0:
                        restarts.append({"file": name, "line": lineno, "ts_et": rec.get("ts_et"),
                                         "event": rec.get("event")})
                    continue
                if i == 0:
                    if prev == self.carry() and prev != "genesis":
                        continue          # the session link: the previous session's last hash
                    if prev not in index:
                        return fail("%s line %d: prev %s is in no log file" % (name, lineno, prev))
                    if all(n == name for n, _ in index[prev]):
                        return fail("%s line %d: first record points inside its own file" % (name, lineno))
                    continue
                above = rows[i - 1][1]["hash"]
                if prev == above:
                    continue
                loc = index.get(prev)
                if not loc:
                    return fail("%s line %d: prev %s is in no log file; the record it followed is gone "
                                "(line above is %s)" % (name, lineno, prev, above))
                if any(n == name for n, _ in loc):
                    return fail("%s line %d: prev %s points inside this file but is not the line above it (%s); "
                                "lines were reordered or inserted" % (name, lineno, prev, above))

        manifest = self._head_doc().get("files") or {}
        for name, want in manifest.items():
            rows = rows_by_file.get(name, [])
            last = rows[-1][1]["hash"] if rows else None
            if len(rows) != want.get("count") or last != want.get("last"):
                return fail("%s: head.json records %s records ending %s, the file holds %d ending %s; "
                            "records were removed or added after the writer"
                            % (name, want.get("count"), want.get("last"), len(rows), last))

        def walk(start):
            # L28: `seen` was a list and the membership test was `cur in seen`, so walking the head
            # chain was O(n^2): 74,700 records took 29 s to walk. A set makes it O(n).
            seen, seen_set, cur, dangling = [], set(), start, None
            carry = self.carry()
            while cur and cur != "genesis" and cur != carry:
                if cur not in index:
                    dangling = cur
                    break
                if cur in seen_set:
                    return seen, cur
                seen.append(cur)
                seen_set.add(cur)
                name, lineno = index[cur][0]
                cur = rows_by_file[name][lineno - 1][1].get("prev")
            return seen, dangling

        head_chain, dangling = walk(head)
        if dangling:
            name, lineno = index[head_chain[-1]][0]
            return fail("%s line %d points at prev %s, which is in no log file" % (name, lineno, dangling))

        place = {h: n for n, h in enumerate(reversed(head_chain))}
        for name, rows in rows_by_file.items():
            last_place, seen_head = -1, False
            for lineno, rec in rows:
                p = place.get(rec["hash"])
                if p is None:
                    if seen_head or not restarts:
                        return fail("%s line %d: record %s is not reachable from the head; it was inserted or "
                                    "the records after it were rewritten" % (name, lineno, rec["hash"]))
                    continue
                seen_head = True
                if p <= last_place:
                    return fail("%s line %d: record %s comes before the line above it in the chain"
                                % (name, lineno, rec["hash"]))
                last_place = p

        self.restarts = restarts
        if head_chain:
            n, l = index[head_chain[-1]][0]
            first = rows_by_file[n][l - 1][1]
        else:
            first = None
        return (True, len(head_chain), first)

    def report(self, tail=False):
        """The report the portal and the heartbeat read.

        `tail=True` verifies only what has been written since the last report: each new record's hash
        is recomputed, each one must point at the record before it, and the head must still be the last
        record of a file. That is O(records added this cycle) instead of O(records in the day), which
        is what a cycle can afford. The full verification is a session-boundary act - pre-open, the
        15:52 confirmation, and `monday.engine verify` - and it is the one that can see an edit made
        before the checkpoint. A cycle cannot, and does not claim to.
        """
        if tail and self._verified is not None:
            with self._os_lock(shared=True):
                return self._tail_report()
        with self._os_lock(shared=True):
            ok, n, first = self.verify(strict=False)
        files = {}
        total = 0
        for name in self.files:
            path = os.path.join(self.log_dir, name)
            if not os.path.exists(path):
                continue
            rows = [json.loads(x) for x in open(path) if x.strip()]
            total += len(rows)
            files[name] = {"records": len(rows), "first": rows[0].get("ts_et") if rows else None,
                           "last": rows[-1].get("ts_et") if rows else None,
                           "last_hash": rows[-1].get("hash") if rows else None}
        doc = {"ok": bool(ok), "head": self.head(), "records_in_head_chain": n,
               "total_records": total, "files": files, "boundaries": self.restarts,
               "error": None if ok else self.last_error,
               # what this pass verified, so a figure can never be read as a stronger check than the
               # one that produced it: "full" here means every record in every file was recomputed
               "verified": "full", "verified_since_checkpoint": None}
        if ok:
            self._verified = {}
            for name, info in files.items():
                path = os.path.join(self.log_dir, name)
                self._verified[name] = {"count": info["records"], "offset": os.path.getsize(path),
                                        "last": info["last_hash"]}
        return doc

    def _tail_report(self):
        """Verify the records written since the checkpoint, and the head, and nothing older.

        A record's `prev` is the head of the WHOLE chain - the last record written, in any file - not
        the last record of its own file. This pass used to require each new record to point at the
        previous line of its own file, which is false whenever two files were written between two
        checks: every cycle after the first reported `chain_broken` on a chain that was intact, so the
        portal showed a broken chain all day and the watchdog raised `chain_broken` every cycle.

        What a tail pass can check without reading the day again: every new record's hash recomputed,
        every new record reachable from the head by following `prev` back through this pass's own
        records, and the oldest of them pointing at a hash the checkpoint held. An inserted,
        reordered or rewritten record fails one of those. An edit made before the checkpoint is what
        only the full pass can see, and this pass does not claim to see it.
        """
        head_doc = self._head_doc()
        manifest = dict(head_doc.get("files") or {})
        known = {(self._verified or {}).get(name, {}).get("last") for name in self.files}
        known.discard(None)
        files, total, error, added = {}, 0, None, 0
        added_by_hash, checkpoints = {}, {}
        for name in self.files:
            path = os.path.join(self.log_dir, name)
            if not os.path.exists(path):
                continue
            chk = (self._verified or {}).get(name) or {"count": 0, "offset": 0, "last": None}
            count, last_hash, last_ts = chk["count"], chk["last"], None
            with open(path, "rb") as f:
                f.seek(chk["offset"])
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception as e:
                        error = "%s: a record added since the last check is not JSON (%s)" % (name, e)
                        break
                    stored = rec.get("hash")
                    if not stored:
                        error = "%s: a record added since the last check carries no hash" % name
                        break
                    if recompute_hash(rec) != stored:
                        error = ("%s: content does not match its hash (stored %s, recomputed %s, prev %s)"
                                 % (name, stored, recompute_hash(rec), rec.get("prev")))
                        break
                    added_by_hash[stored] = {"prev": rec.get("prev"), "file": name}
                    count += 1
                    added += 1
                    last_hash = stored
                    last_ts = rec.get("ts_et")
            if error:
                break
            files[name] = {"records": count, "first": None,
                           "last": last_ts or ((manifest.get(name) or {}).get("last")),
                           "last_hash": last_hash}
            total += count
            checkpoints[name] = {"count": count, "offset": os.path.getsize(path), "last": last_hash}
        if error is None:
            # the order check: from the head, back through what this pass added, to the checkpoint
            cur = self.head()
            unreached = dict(added_by_hash)
            steps = 0
            while cur in unreached:
                cur = unreached.pop(cur)["prev"]
                steps += 1
                if steps > len(added_by_hash) + 1:
                    break
            if unreached:
                orphan = next(iter(unreached))
                error = ("%s: record %s is not reachable from the head; it was inserted, or the "
                         "records after it were rewritten" % (unreached[orphan]["file"], orphan))
            elif cur not in known and cur not in ("genesis", self.carry()):
                error = ("the oldest record this pass verified points at %s, which is not a record "
                         "written before it" % (cur,))
        if error is None:
            head = self.head()
            tips = {v.get("last_hash") for v in files.values() if v.get("last_hash")}
            if head not in tips:
                error = "head %s is not the last record of any log file" % head
            else:
                for name, want in manifest.items():
                    got = files.get(name)
                    if got is None:
                        continue
                    if want.get("count") != got["records"] or want.get("last") != got["last_hash"]:
                        error = ("%s: head.json records %s records ending %s, the file holds %d ending %s"
                                 % (name, want.get("count"), want.get("last"), got["records"],
                                    got["last_hash"]))
                        break
        if error is None:
            self._verified = checkpoints
        self.last_error = error
        return {"ok": error is None, "head": self.head(), "records_in_head_chain": None,
                "total_records": total, "files": files, "boundaries": [], "error": error,
                "tail": True,
                # L35: `records_in_head_chain` is None because this pass did not measure it, and
                # `total_records` is the day's cumulative count, not this pass's share. Both facts are
                # invisible in the number itself, so they are stated: "tail" means every record added
                # since the last checkpoint was recomputed and nothing older was looked at again.
                "verified": "tail", "verified_since_checkpoint": added}
