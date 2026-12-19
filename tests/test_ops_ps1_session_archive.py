"""PS1: each day's session record is filed under the sessions root, and the performance view reads it.

On the box PT_HOME is `/var/lib/paper-trading/current`, one plain directory every session overwrites,
and the portal unit (P2) reads the performance view from `/var/lib/paper-trading/sessions/<date>/`.
Nothing wrote those dated directories, so the view showed no session at all. Now:

* the confirmation (the step that ends the day) copies the files the view reads - portal_live.json and
  close_confirmation.json - into `<sessions root>/<session_date>/`, atomically, and never replaces an
  existing day's archive with less;
* the performance view reads the current PT_HOME session as well as the archived ones, so nothing is
  lost before the first archive exists, and a day present in both is shown once.

The sessions root is `$PT_SESSIONS`, default `/var/lib/paper-trading/sessions` (monday/archive.py).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "portal"))

import test_monday_gr7_session_end as gr7                            # noqa: E402
import performance                                                   # noqa: E402

DAY = gr7.DAY1


def _payload(day, hhmm="16:01", equity=100500.0):
    return {"asof": "%sT%s:00-05:00" % (day, hhmm), "session_date": day, "market": "closed",
            "accounts": {"A": {"equity": equity, "start_equity": 100000.0, "positions": [],
                               "trades": 1, "wins": 1}}}


def _write(d, name, doc):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "w") as f:
        json.dump(doc, f)


def test_the_confirmation_files_the_day_under_the_sessions_root(tmp_path, monkeypatch):
    home = str(tmp_path)
    root = tmp_path.parent / (tmp_path.name + "_sessions")
    monkeypatch.setenv("PT_SESSIONS", str(root))
    cfg = gr7.home_config(tmp_path)
    res, eng, _clock = gr7.session(home, cfg, gr7.brokers(), DAY)
    assert res["confirmed"] is True, res
    day_dir = root / DAY
    assert (day_dir / "portal_live.json").is_file(), sorted(os.listdir(str(root))) if root.exists() else None
    assert (day_dir / "close_confirmation.json").is_file()
    with open(os.path.join(home, "portal_live.json")) as f:
        live = json.load(f)
    with open(str(day_dir / "portal_live.json")) as f:
        assert json.load(f) == live
    # only the named files, never the credentials or the logs, and no temporary directory left over
    assert sorted(os.listdir(str(day_dir))) == ["close_confirmation.json", "portal_live.json"]
    assert [n for n in os.listdir(str(root)) if n.startswith(".")] == []
    end = json.load(open(os.path.join(home, "state.json")))["session_end"]
    assert (end.get("archive") or {}).get("archived") is True, end


def test_an_existing_archive_is_never_replaced_by_less(tmp_path):
    from monday import archive
    home, root = str(tmp_path / "current"), str(tmp_path / "sessions")
    newer = _payload(DAY, "16:05", 101000.0)
    _write(os.path.join(root, DAY), "portal_live.json", newer)
    _write(os.path.join(root, DAY), "close_confirmation.json", {"session_date": DAY})
    # PT_HOME holds an older payload for the same day and no confirmation record
    _write(home, "portal_live.json", _payload(DAY, "15:30", 99000.0))
    res = archive.archive_session(home, DAY, root=root)
    assert res["archived"] is False and res.get("kept") is True, res
    with open(os.path.join(root, DAY, "portal_live.json")) as f:
        assert json.load(f) == newer
    assert os.path.isfile(os.path.join(root, DAY, "close_confirmation.json"))


def test_a_payload_from_another_day_is_not_filed_under_this_one(tmp_path):
    from monday import archive
    home, root = str(tmp_path / "current"), str(tmp_path / "sessions")
    _write(home, "portal_live.json", _payload("2026-12-11"))
    res = archive.archive_session(home, DAY, root=root)
    assert res["archived"] is False, res
    assert not os.path.exists(os.path.join(root, DAY))


def test_the_default_root_is_the_box_path_and_the_env_overrides_it():
    from monday import archive
    assert archive.sessions_root({}) == "/var/lib/paper-trading/sessions"
    assert archive.sessions_root({"PT_SESSIONS": "/x/y"}) == "/x/y"


def test_the_view_shows_the_current_session_before_any_archive_exists(tmp_path):
    home, root = str(tmp_path / "current"), str(tmp_path / "sessions")
    os.makedirs(root)
    _write(home, "portal_live.json", _payload(DAY))
    days = performance.Performance(home, sessions=root).days
    assert [d["day"] for d in days] == [DAY], days


def test_the_view_reads_archived_days_and_the_current_one_once_each(tmp_path):
    home, root = str(tmp_path / "current"), str(tmp_path / "sessions")
    _write(os.path.join(root, "2026-12-11"), "portal_live.json", _payload("2026-12-11"))
    _write(os.path.join(root, DAY), "portal_live.json", _payload(DAY, "16:01"))
    # the current session is the same day, a little later: it is shown once, from the newer record
    _write(home, "portal_live.json", _payload(DAY, "16:10", 100700.0))
    days = performance.Performance(home, sessions=root).days
    assert [d["day"] for d in days] == ["2026-12-11", DAY], days
    assert days[-1]["path"] == os.path.abspath(home), days[-1]
