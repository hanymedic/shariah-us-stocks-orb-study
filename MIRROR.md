# main mirrors the live tree

**The rule.** The code running on the live box is the source of truth. `main` on GitHub must be a
mirror of it: every source file of the live tree is present on `main` with the same bytes. A commit
that exists only on the box is a defect. A commit that exists only on `main` is a defect too, unless
it is documentation, a spec or an audit that never runs.

**The direction is one way, and it is up.** The live tree goes up to the repository. Nothing goes
down: never check out, pull, clone or copy anything from the repository onto the live tree, not to
settle a difference, not to "restore" a file, not as part of a merge. The comparison below reads the
live tree and writes nothing to it.

If the live tree looks wrong about something, that is a decision for the owner. Stop and report it.
Do not correct the box.

## How the comparison is done

1. Take a clean checkout of `main` at a separate path - never the live tree, never inside it.
2. Walk the live tree and that checkout, and hash every file with SHA-256.
3. Exclude, on both sides:
   - credentials, keys, `.env` files, and the htpasswd;
   - `.pre-*` backups;
   - `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.git/`, virtualenvs;
   - state and log files - anything whose content carries an account number, a fill, a position or
     an order;
   - anything under `/var/lib/paper-trading`.
4. Compare the two `relative-path -> sha256` maps. The job is finished only when the file counts
   match and no path differs. Report the numbers, not a claim:

   ```
   N files compared, N identical, 0 different
   ```

5. If a path differs, the repository is what gets corrected. Record the differing paths and both
   hashes, then fix the repo side and re-run until the line above reads zero.


## What the mirror deliberately excludes

The comparison against the served tree at `/opt/paper-trading` (1,758 entries at 00:05 on 15 December
2026) found a short list of differences. These are named exclusions, not gaps, and a comparison that
reports them is reporting the rule, not a defect:

| excluded | why |
| --- | --- |
| `venv/` (1,237 entries) | a Python virtualenv, not source. Never committed. |
| `portal/screenshots/*.png` (7 files) | generated renders. They differ every time the page is shot, so mirroring them would make every future comparison noisy. The branch keeps its own renders. |
| `DEPLOYED` | a marker the deploy writes on the host, not source. |
| `gitignore` (the host's dotless copy) | a host artefact: the deploy writes `.gitignore` without its dot. The repository carries the real `.gitignore` and has never carried a dotless one. |
| `legacy/engine/harness/out/replay_results.json` | harness run output, not source. |

**The branch mirrors source and dotfiles, not generated files.** Everything else in the served tree is
mirrored byte for byte. If a comparison shows a difference outside this table, the repository is wrong
and gets corrected - the live tree is never touched.

## The command

The script is `tools/mirror_manifest.py`. It only reads. It prints one line per file, sorted:

```
sha256<TAB>relative-path
```

Build a manifest from the live tree, build one from a clean checkout of `main`, and compare:

```sh
# on the box, or anywhere the live tree is readable. Reads only; writes nothing.
python3 tools/mirror_manifest.py --root /opt/paper-trading > /tmp/live.manifest

# in a clean checkout of main, at a path of its own
git clone --depth 1 --branch main https://github.com/hanymedic/shariah-us-stocks-orb-study.git /tmp/mirror-main
python3 tools/mirror_manifest.py --root /tmp/mirror-main > /tmp/main.manifest

python3 tools/mirror_manifest.py --compare /tmp/live.manifest /tmp/main.manifest
```

The compare mode prints the counts and every differing path with both hashes, and exits non-zero
when anything differs. `--root` defaults to the repository root the script sits in, so a checkout can
be hashed without arguments.

Exclusions are the script's `EXCLUDED_*` constants, so both sides are excluded identically by
construction. If a file must be excluded that is not on the list, add it there and re-run both sides
- never exclude one side only.

## What is not a difference

- Files the box generates at run time: state, logs, the store under `/var/lib/paper-trading`, caches.
- Local configuration that carries credentials.
- The `.pre-*` backups the deploy keeps beside a replaced file.

None of these are source. None of them belong on `main`. None of them make the mirror fail.

## Where the live host's files live in the repository

The deploy root on the box is not the repository layout, so the export is mapped, not copied blind:

| on the live host | in the repository |
| --- | --- |
| the engine and its package | `monday/` |
| the portal | `portal/` |
| the portal's tests and fixtures | `portal/tests/`, `portal/fixtures/` |
| the portal and broker-order units | `portal/deploy/` |
| the installed launchers (`pt-pull`, `pt-status`, `pt-engine-run`, ...) | `monday/deploy/bin/` |
| the engine's systemd units and timers | `monday/deploy/` |

The eight launchers were exported from the host and are byte-identical to `monday/deploy/bin/`, so the
repository keeps its one canonical copy there rather than a second `deploy/bin/` tree at the root.
The host's own systemd configuration is outside this mirror: it is system state, not source, and it is
never compared or copied.
