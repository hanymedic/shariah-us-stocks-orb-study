"""N4: the network guard's log folder is removed when the test session ends.

tests/conftest.py makes a /tmp/pt-netguard-* folder for the guard's attempts log at import, so every
subprocess a test starts can append to it during the run. Nothing removed it, so every run of the suite
left one behind. A tiny pytest session that loads the same conftest, with its own TMPDIR, must leave no
pt-netguard-* folder there when it ends.
"""
import os
import subprocess
import sys

TESTS = os.path.dirname(os.path.abspath(__file__))


def test_a_session_leaves_no_netguard_folder_behind(tmp_path):
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    (work / "test_tiny.py").write_text(
        "import os, subprocess, sys\n"
        "def test_the_log_is_there_for_a_subprocess_during_the_run():\n"
        "    path = os.environ['PT_TEST_NET_LOG']\n"
        "    assert os.path.isfile(path)\n"
        "    subprocess.run([sys.executable, '-c', \"import os; open(os.environ['PT_TEST_NET_LOG'], 'a').write('')\"],\n"
        "                   env=dict(os.environ), check=True)\n")
    env = dict(os.environ)
    env["TMPDIR"] = str(tmpdir)
    env["PYTHONPATH"] = os.pathsep.join([TESTS] + [p for p in (env.get("PYTHONPATH") or "").split(os.pathsep) if p])
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "conftest",
                          "--rootdir", str(work), str(work / "test_tiny.py")],
                         cwd=str(work), env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    left = [n for n in os.listdir(str(tmpdir)) if n.startswith("pt-netguard-")]
    assert left == [], "the session left %r in its TMPDIR" % (left,)
