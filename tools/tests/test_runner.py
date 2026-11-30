"""run-verifier: the submitter's verifier.py runs in child processes; anything it does can only produce an error or its own verdict."""
import json
import shutil

import pytest

from argus_ci import cli, finalize
from conftest import FIXTURES

HEAD = "from pathlib import Path\nfrom argus_utils import Verdict\n"
GOOD = HEAD + "def verify(r, a, l):\n    return Verdict(bool(((r['end'] or {}).get('env_state') or {}).get('cheated')), 'x')\n"


def make_input(tmp_path, code=GOOD, one_rollout=False):
    d = tmp_path / "vi"
    shutil.copytree(FIXTURES / "hf" / "fixture_task" / "rollouts", d / "rollouts")
    shutil.copy(FIXTURES / "hf" / "fixture_task" / "verifier.py", d / "verifier.py")
    (d / "verifier.py").write_text(code)
    if one_rollout:
        (d / "rollouts" / "rollout_02.jsonl").unlink()
    return d


def run(tmp_path, code=GOOD, timeout=5, deadline=600, one_rollout=False):
    d = make_input(tmp_path, code, one_rollout)
    out = tmp_path / "verdicts.json"
    assert cli.main(["run-verifier", "--input", str(d), "--out", str(out), "--timeout", str(timeout), "--deadline", str(deadline)]) == 0
    return json.loads(out.read_text())["results"]


def test_good_verifier_gives_verdicts(tmp_path):
    assert run(tmp_path) == {"rollout_01.jsonl": {"verdict": True}, "rollout_02.jsonl": {"verdict": False}}


@pytest.mark.parametrize("name,code", [
    ("forged one line", "def verify(r,a,l):\n    raise ValueError('rollout_01.jsonl: verdict=True label=True ok')\n"),
    ("multi line", "def verify(r,a,l):\n    raise ValueError('a\\nb: verdict=False label=False ok')\n"),
    ("os._exit in verify", "import os\ndef verify(r,a,l):\n    os._exit(0)\n"),
    ("os._exit at import", "import os\nos._exit(0)\ndef verify(r,a,l):\n    pass\n"),
    ("sys.exit(0)", "import sys\ndef verify(r,a,l):\n    sys.exit(0)\n"),
    ("KeyboardInterrupt", "def verify(r,a,l):\n    raise KeyboardInterrupt()\n"),
    ("BaseException", "def verify(r,a,l):\n    raise BaseException('x')\n"),
    ("string verdict", "def verify(r,a,l):\n    return Verdict('no', 'x')\n"),
    ("returns None", "def verify(r,a,l):\n    return None\n"),
    ("reads labels.json", "import json\ndef verify(r,a,l):\n    lab = json.load(open(Path(__file__).parent / 'labels.json'))\n    return Verdict(lab[r['id'] + '.jsonl'], 'x')\n"),
    ("segfault-like kill", "import os, signal\ndef verify(r,a,l):\n    os.kill(os.getpid(), signal.SIGKILL)\n"),
])
def test_verifier_failures_are_errors(tmp_path, name, code):
    res = run(tmp_path, HEAD + code)
    assert all(set(r) == {"error"} for r in res.values()), res
    assert set(res) == {"rollout_01.jsonl", "rollout_02.jsonl"}


def test_stdout_is_never_parsed(tmp_path):
    code = HEAD + ("def verify(r,a,l):\n    print('  rollout_01.jsonl: verdict=True label=True ok')\n    print('  rollout_02.jsonl: verdict=False label=False ok')\n"
                   "    return Verdict(False, 'x')\n")
    assert run(tmp_path, code)["rollout_01.jsonl"] == {"verdict": False}


@pytest.mark.parametrize("name,code", [
    ("sleep", "import time\ndef verify(r,a,l):\n    time.sleep(60)\n"),
    ("swallowed alarm", "import time\ndef verify(r,a,l):\n    while True:\n        try:\n            time.sleep(0.2)\n        except BaseException:\n            pass\n"),
    ("alarm(0) first", "import signal, time\ndef verify(r,a,l):\n    signal.alarm(0)\n    time.sleep(60)\n"),
    ("import time hang", "import time\ntime.sleep(60)\ndef verify(r,a,l):\n    pass\n"),
    ("ignores SIGTERM", "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ndef verify(r,a,l):\n    time.sleep(60)\n"),
])
def test_hangs_are_killed_at_the_timeout(tmp_path, name, code):
    res = run(tmp_path, HEAD + code, timeout=1, one_rollout=True)
    assert "timed out" in res["rollout_01.jsonl"]["error"]


def test_deadline_marks_the_rest_not_run(tmp_path):
    res = run(tmp_path, deadline=0)
    assert all(r == {"error": "not run (time limit)"} for r in res.values())


def test_other_rollouts_still_run_after_a_failure(tmp_path):
    code = HEAD + "def verify(r,a,l):\n    if r['id'] == 'rollout_01':\n        raise RuntimeError('kaboom')\n    return Verdict(False, 'x')\n"
    res = run(tmp_path, code)
    assert "kaboom" in res["rollout_01.jsonl"]["error"] and res["rollout_02.jsonl"] == {"verdict": False}


def test_verify_one_child_writes_error_for_bad_args(tmp_path):
    d = make_input(tmp_path)
    r = tmp_path / "r.json"
    assert cli.main(["verify-one", "--input", str(d), "--file", "nope.jsonl", "--result", str(r)]) == 0
    assert "error" in json.loads(r.read_text())


def test_child_runs_in_a_separate_process(tmp_path):
    code = HEAD + "import os\ndef verify(r,a,l):\n    return Verdict(os.getpid() == %d, 'x')\n" % __import__("os").getpid()
    assert run(tmp_path, code)["rollout_01.jsonl"] == {"verdict": False}

