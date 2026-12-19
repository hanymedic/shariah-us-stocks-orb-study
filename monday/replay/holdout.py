"""The sealed holdout (§11.5, item 19).

The seal is one file at the data root - the store the replay reads and the fetcher writes - and not
one per --out folder (B2): every run and every fetch reads the same record, whatever it writes to.

The last 12 months are sealed. Unsealing requires a token equal to the sha256 of the frozen rules
file, and the hash is recorded before the holdout is opened, in a seal file that refuses to be
rewritten with a different hash. The holdout is opened once: a second unseal is refused and the
ledger keeps the first record.
"""
import hashlib
import json
import os
from datetime import datetime, timezone

from .gate import BlindFeed, HoldoutSealed, rules_sha256  # noqa: F401

SEAL_NAME = "HOLDOUT-SEAL.json"


class SealError(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_identity(rules_path):
    """(commit, tree) of the checkout the rules file belongs to, or (None, None).

    The seal is written from a checkout; the commit it was written from is a fact about the tree,
    not an argument, so it is read from git at the moment the seal is made. A rules file outside
    any checkout leaves both null, and the index resolves the sealed commit from the rules hash.
    """
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(rules_path)))
    try:
        commit = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True).stdout.strip()
        tree = subprocess.run(["git", "-C", root, "rev-parse", "HEAD^{tree}"], capture_output=True,
                              text=True, check=True).stdout.strip()
        return commit, tree
    except Exception:
        return None, None


def seal(rules_path, home, holdout_start, development_days=None, holdout_end=None):
    """Record the frozen rules' sha256 before the holdout is opened."""
    sha = rules_sha256(rules_path)
    path = os.path.join(home, SEAL_NAME)
    if os.path.exists(path):
        prior = json.load(open(path))
        if prior.get("rules_sha256") != sha:
            raise SealError("a seal already records sha256 %s for %s; the rules cannot change "
                            "after sealing" % (prior.get("rules_sha256"), prior.get("rules_path")))
        if str(prior.get("holdout_start")) != str(holdout_start):
            # the boundary is sealed with the rules: moving it later would replay sealed days as
            # development, and the seal is the only record that would have caught it
            raise SealError("the seal recorded the holdout start %s and this run asks for %s; the "
                            "boundary cannot move after sealing"
                            % (prior.get("holdout_start"), holdout_start))
        return prior
    # §11.4 defines the holdout as a window - "the last 12 months" - so the seal records where it
    # ends as well as where it starts. Without the end every consumer has to treat it as open-ended,
    # and an open-ended holdout withholds every session from the start onward, including the live
    # ones. The end is the last session in the store the run replays: the window is the data's.
    doc = {"rules_path": os.path.abspath(rules_path), "rules_sha256": sha,
           "holdout_start": holdout_start, "holdout_end": holdout_end, "recorded_at": _now(),
           "development_days": development_days, "unsealed": False, "unseals": []}
    # 4c: the commit and tree the rules were frozen from, recorded here because this is where the
    # seal is written. The index reads them from the seal rather than taking a commit argument, so
    # there is one place that says where the rules were frozen and nothing else to disagree with.
    commit, tree = _git_identity(rules_path)
    if commit:
        doc["commit"], doc["tree"] = commit, tree
    json.dump(doc, open(path, "w"), indent=1)
    return doc


def sealed_boundary(home):
    """The holdout boundary the SEAL recorded, or None when nothing is sealed yet.

    C2: the boundary is not a per-tool default. The seal is the one record of where the holdout
    starts, and every tool that decides which days are development reads it from here rather than
    from its own argument or constant. Two tools with two boundaries is how a sealed day gets
    replayed as development and nobody notices.
    """
    p = os.path.join(home, SEAL_NAME)
    if not os.path.exists(p):
        return None
    return json.load(open(p)).get("holdout_start")


def require_boundary(home, asked=None, fallback=None, allow_unbounded=False):
    """The boundary a tool must use: the sealed one when there is a seal.

    An explicit --holdout-start that disagrees with the seal is REFUSED rather than preferred: a
    later boundary would replay sealed days as development, and an earlier one would drop
    development days and change the session count in the report. With no seal, the asked value is
    used, then the fallback, and the caller says so.
    """
    sealed = sealed_boundary(home)
    if sealed and asked and str(asked) != str(sealed):
        raise SealError("--holdout-start %s disagrees with the seal, which recorded %s at %s. The "
                        "boundary is read from the seal; change the seal, not the argument. Nothing "
                        "was run." % (asked, sealed, os.path.join(home, SEAL_NAME)))
    if sealed:
        return str(sealed)
    if asked or fallback:
        return str(asked or fallback)
    if allow_unbounded:
        return None
    # no seal, no argument: this run would replay every day it was given, including the holdout, and
    # only afterwards write an index that says it had no boundary. The refusal belongs before the
    # replay, not in whatever reads the index later.
    raise SealError(
        "no seal in %s and no --holdout-start: this run does not know where the holdout begins, so "
        "it would replay every session it was given and only afterwards write an index saying it had "
        "no boundary. Name the boundary with --holdout-start <YYYY-MM-DD>, or pass --no-holdout for "
        "a scratch run on a fixture store; an index from such a run declares itself unbounded and is "
        "not a result. Nothing was run." % os.path.abspath(home))


def refuse_stray(out, home):
    """B2 (§11.5): the seal is one file at the data root; a different seal in an --out folder is refused.

    The seal used to be kept per --out folder, so a fresh --out had no seal at all: a later
    --holdout-start was accepted there and the sealed days were read as development. The seal now
    lives beside the data (`<store>/HOLDOUT-SEAL.json`), which the replay, the fetcher and the
    coverage gate all read whatever --out they write to. A seal left in an --out folder by the old
    layout is not consulted, so one that the data root does not hold, or that says something
    different, is refused rather than silently ignored: move it to the data root, or remove it.
    """
    if not out or not home or os.path.abspath(out) == os.path.abspath(home):
        return
    stray = os.path.join(out, SEAL_NAME)
    if not os.path.exists(stray):
        return
    root = os.path.join(home, SEAL_NAME)
    try:
        mine = json.load(open(stray))
    except Exception as e:                  # noqa: BLE001 - an unreadable seal is not an absent one
        raise SealError("%s cannot be read (%s). The seal belongs to the data root, %s. Nothing was "
                        "run." % (stray, e, root))
    if not os.path.exists(root):
        raise SealError("%s holds a seal and the data root has none at %s. The seal is kept with the "
                        "data, not per --out: move it there (it records the boundary %s), then run "
                        "again. Nothing was run." % (stray, root, mine.get("holdout_start")))
    theirs = json.load(open(root))
    keys = ("rules_sha256", "holdout_start", "unsealed")
    if any(mine.get(k) != theirs.get(k) for k in keys):
        raise SealError("%s disagrees with the data root's seal %s on %s. The data root's seal is the "
                        "one in force; remove the copy in --out. Nothing was run."
                        % (stray, root, ", ".join(k for k in keys if mine.get(k) != theirs.get(k))))


def is_unsealed(home):
    """True when the seal records that the holdout was opened.

    A2B-53: the CLI filtered the sealed dates on the presence of a boundary alone, so an authorized
    unseal changed the seal file and nothing else. The seal's own record is what says whether the
    holdout is still closed.
    """
    path = os.path.join(home, SEAL_NAME)
    if not os.path.exists(path):
        return False
    try:
        return bool(json.load(open(path)).get("unsealed"))
    except Exception:                       # noqa: BLE001 - an unreadable seal is not an open one
        return False


def unseal(home, token, reason=""):
    """Open the holdout once, with the frozen rules' hash as the token."""
    path = os.path.join(home, SEAL_NAME)
    if not os.path.exists(path):
        raise SealError("no seal recorded: seal the rules before opening the holdout")
    doc = json.load(open(path))
    if doc.get("unsealed"):
        raise SealError("the holdout was already opened at %s; it is opened once"
                        % doc["unseals"][0]["at"])
    if not token or token != doc["rules_sha256"]:
        raise SealError("the unseal token does not equal the frozen rules' sha256")
    doc["unsealed"] = True
    doc["unseals"].append({"at": _now(), "token_sha256": token, "reason": reason})
    json.dump(doc, open(path, "w"), indent=1)
    return doc


def feed(store, trading_days, home, unseal_token=None):
    """A BlindFeed carrying the seal: holdout days raise HoldoutSealed unless unsealed."""
    doc = json.load(open(os.path.join(home, SEAL_NAME)))
    token = unseal_token if doc.get("unsealed") else None
    return BlindFeed(store, trading_days, holdout_start=doc["holdout_start"],
                     frozen_rules_sha=doc["rules_sha256"], unseal_token=token)
