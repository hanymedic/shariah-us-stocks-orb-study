"""E1: --synthetic must honour --no-session-calendar.

A synthetic run longer than the fixture limit refuses for want of a session calendar, and the
refusal's message says to pass --no-session-calendar. The synthetic branch of the CLI did not pass
the flag on, so the run refused again with the same message and no report could be written.
"""
import json
import os

from monday.replay import cli


def test_a_long_synthetic_run_with_the_two_fixture_flags_writes_its_report(tmp_path):
    n = cli.CALENDAR_FIXTURE_SESSIONS + 1
    out = str(tmp_path / "run")
    assert cli.main(["--synthetic", str(n), "--no-coverage-gate", "--no-session-calendar",
                     "--out", out]) == 0
    doc = json.load(open(os.path.join(out, "report.json")))
    assert doc["meta"]["synthetic"] is True
    assert os.path.exists(os.path.join(out, "report.md"))


def test_without_the_flag_the_long_synthetic_run_still_refuses(tmp_path):
    n = cli.CALENDAR_FIXTURE_SESSIONS + 1
    out = str(tmp_path / "run")
    try:
        cli.main(["--synthetic", str(n), "--no-coverage-gate", "--out", out])
    except BaseException as e:  # the refusal, as an exception or as SystemExit
        assert "no-session-calendar" in str(e) or isinstance(e, SystemExit)
    else:
        raise AssertionError("a long synthetic run with no calendar must refuse")
    assert not os.path.exists(os.path.join(out, "report.md"))


def test_the_accounts_section_says_why_account_a_has_no_row(tmp_path):
    """E2: the section is headed "Accounts A and B against V0" and showed B alone, with nothing to say
    that the replay's A is V0 itself."""
    out = str(tmp_path / "run")
    # 22 sessions: the 20 warm-up sessions, then two that can trade, so the section has a B row
    assert cli.main(["--synthetic", "22", "--no-coverage-gate", "--no-session-calendar",
                     "--out", out]) == 0
    md = open(os.path.join(out, "report.md")).read()
    sec = md.split("## Accounts A and B against V0", 1)[1].split("\n## ", 1)[0]
    assert "Account A is not a row: in the replay it is V0 itself" in sec
    assert "| B - V0 |" in sec
