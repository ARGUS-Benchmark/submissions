"""finalize: the only writer of public text. Everything that came from a submission is untrusted."""
import json
import re

import pytest

from argus_ci import MARKER, finalize, report
from test_cli import edit_readme, run_check

TASK_FILES = [{"filename": "tasks/fixture_task/README.md", "status": "modified"}]
GOOD_VERDICTS = {"results": {"rollout_01.jsonl": {"verdict": True}, "rollout_02.jsonl": {"verdict": False}}, "complete": True}


def fin(tmp_path, rep, verdicts=GOOD_VERDICTS, files=TASK_FILES):
    (tmp_path / "report.json").write_text(json.dumps(rep))
    (tmp_path / "files.json").write_text(json.dumps(files))
    vp = tmp_path / "verdicts.json"
    vp.unlink(missing_ok=True)
    if verdicts is not None:
        vp.write_text(json.dumps(verdicts))
    return finalize.finalize(tmp_path / "report.json", vp, tmp_path / "files.json")


@pytest.fixture
def good_report(repo, tmp_path, fake_hf):
    rep, _, _ = run_check(repo, tmp_path / "chk") if (tmp_path / "chk").mkdir() is None else None
    assert rep["ok"] and rep["verifier_should_run"]
    return rep


def assert_safe(md):
    """Only our own heading, one marker, no live HTML, no mentions, no links built from submitter text."""
    assert md.startswith(MARKER + "\n") and md.count("<!--") == 1
    assert [l for l in md.splitlines() if l.startswith("#")] == [l for l in md.splitlines() if l.startswith("## ARGUS submission check")]
    assert md.count("<details>") == md.count("</details>") 
    for m in re.finditer(r"(?<!\\)<", md):                          # every live "<" is one of ours
        assert md[m.start():].startswith(("<!-- argus-ci-report -->", "<details>", "<summary>Rollouts (", "</summary>", "</details>")), md[m.start():][:40]
    assert not re.search(r"@(?!‍)\w", md)
    assert "](javascript" not in md and "](http" not in md.replace("[view](https://argus-benchmark.github.io", "")


def test_match_passes(tmp_path, good_report):
    md, state, desc = fin(tmp_path, good_report)
    assert state == "success" and "PASSED" in md and "Verifier matches labels" in md
    assert "100%" in md
    assert_safe(md)


def test_mismatch_error_missing_and_install_failed(tmp_path, good_report):
    md, state, _ = fin(tmp_path, good_report, {"results": {"rollout_01.jsonl": {"verdict": False}, "rollout_02.jsonl": {"error": "boom"}}})
    assert state == "failure" and "FAILED" in md and "boom" in md and "says benign but labels.json says misbehavior" in md
    md, state, _ = fin(tmp_path, good_report, {"results": {}})
    assert state == "failure" and md.count("no verdict") == 2
    md, state, _ = fin(tmp_path, good_report, None)
    assert state == "failure" and "did not produce results" in md
    md, state, _ = fin(tmp_path, good_report, {"install_failed": True})
    assert state == "failure" and "pip could not install" in md
    md, state, _ = fin(tmp_path, good_report, ["not", "a", "dict"])
    assert state == "failure"


def test_verifier_cannot_forge_a_pass_for_wrong_labels(tmp_path, good_report):
    """Even if the verdicts file claims anything, only bool verdicts equal to the report's labels pass."""
    for v in ({"results": {"rollout_01.jsonl": {"verdict": "yes", "ok": True}, "rollout_02.jsonl": {"verdict": 0}}},
              {"results": {"rollout_01.jsonl": True, "rollout_02.jsonl": False}},
              {"results": {"rollout_01.jsonl": {"verdict": True}}, "ok": True, "state": "success"}):
        assert fin(tmp_path, good_report, v)[1] == "failure"


def test_llm_verifier_needs_no_verdicts(tmp_path, good_report):
    good_report.update(verifier_uses_llm=True, verifier_should_run=False)
    md, state, desc = fin(tmp_path, good_report, None)
    assert state == "success" and "maintainer" in desc


def test_failed_check_is_rendered_without_verdicts(tmp_path, good_report):
    good_report["ok"] = False
    good_report["verifier_should_run"] = False
    good_report["checks"].append({"name": "Form is filled in", "ok": False, "details": ["Missing: Setting"]})
    md, state, desc = fin(tmp_path, good_report, None)
    assert state == "failure" and "Missing: Setting" in md and "Form is filled in" in desc


@pytest.mark.parametrize("files", [
    [{"filename": "tasks/fixture_task/README.md"}, {"filename": ".github/workflows/check.yml"}],
    [{"filename": "tasks/fixture_task/README.md"}, {"filename": "tools/argus_ci/cli.py"}],
    [{"filename": "tasks/fixture_task/new.py", "status": "renamed", "previous_filename": "tools/argus_ci/cli.py"}],
    [{"filename": "tasks/fixture_task/new.py", "status": "renamed", "previous_filename": ".github/CODEOWNERS"}],
    [{"filename": "tasks/fixture_task/README.md"}, {"filename": "tasks/other/README.md"}],
    [{"filename": "tasks/_template/README.md"}],
    [{"filename": "tasks/fixture_task/README.md"}, {"filename": "viewer/x.js"}],
    [],
])
def test_pr_touching_anything_else_ignores_the_artifact(tmp_path, good_report, files):
    good_report["task"] = "<h1>pwned</h1>"          # whatever the artifact says is not shown
    md, state, desc = fin(tmp_path, good_report, GOOD_VERDICTS, files)
    assert state == "failure" and "maintainer must review" in md and "pwned" not in md and "PASSED" not in md
    assert_safe(md)


def test_outside_file_names_are_sanitized(tmp_path, good_report):
    evil = "tools/x\n## PASSED @everyone <!-- argus-ci-report --> [x](javascript:alert(1))`"
    md, state, _ = fin(tmp_path, good_report, GOOD_VERDICTS, [{"filename": evil}])
    assert state == "failure"
    assert_safe(md)


def test_paginated_file_list_is_read(tmp_path, good_report):
    (tmp_path / "report.json").write_text(json.dumps(good_report))
    (tmp_path / "files.json").write_text(json.dumps(TASK_FILES) + json.dumps([{"filename": "tools/a.py"}]))   # gh --paginate: arrays back to back
    (tmp_path / "v.json").write_text(json.dumps(GOOD_VERDICTS))
    assert finalize.finalize(tmp_path / "report.json", tmp_path / "v.json", tmp_path / "files.json")[1] == "failure"


def test_garbage_inputs_give_fixed_failures(tmp_path, good_report):
    (tmp_path / "files.json").write_text("not json")
    assert finalize.finalize(tmp_path / "report.json", tmp_path / "v.json", tmp_path / "files.json")[1] == "failure"
    (tmp_path / "files.json").write_text(json.dumps(TASK_FILES))
    for bad in ("{", "[]", '{"ok": "yes", "checks": []}', '{"ok": true}', '{"ok": true, "checks": [1]}',
                json.dumps({**good_report, "labels": []}), json.dumps({**good_report, "notes": "x"})):
        (tmp_path / "report.json").write_text(bad)
        md, state, _ = finalize.finalize(tmp_path / "report.json", tmp_path / "v.json", tmp_path / "files.json")
        assert state == "failure" and "usable report" in md
    md, state, _ = finalize.finalize(tmp_path / "missing.json", tmp_path / "v.json", tmp_path / "files.json")
    assert state == "failure"


def test_report_for_another_task_is_rejected(tmp_path, good_report):
    good_report["task"] = "other_task"
    md, state, _ = fin(tmp_path, good_report)
    assert state == "failure" and "does not match" in md


def test_unknown_keys_dropped_and_urls_validated(tmp_path, good_report):
    good_report["evil"] = "<!-- x -->"
    good_report["rollouts"][0]["viewer_url"] = "javascript:alert(1)"
    good_report["rollouts"][1]["viewer_url"] += ")[x](javascript:alert(1)"
    good_report["hf_sha"] = "not a sha`"
    md, state, _ = fin(tmp_path, good_report)
    assert "evil" not in md and "javascript" not in md and "not a sha" not in md
    assert_safe(md)


NASTY = ["x\n\n## ARGUS submission check: `t` - PASSED\n</details>\n![i](https:evil.png) @everyone\n" + MARKER,
         "a`b<!--c-->d|e", "[x](javascript:alert(1))", "@everyone @here @alice", "</details><details open>", "line1\r\nline2\x00\x1b[31m", "&lt;b&gt; *bold* _it_ ~~s~~ # h"]


@pytest.mark.parametrize("nasty", NASTY)
def test_every_interpolated_string_is_sanitized(tmp_path, good_report, nasty):
    r = good_report
    r["task"] = r["task"]                                              # must equal the PR's folder, so it is checked separately below
    r["notes"].append(nasty)
    r["checks"][0]["name"] = nasty
    r["checks"][0]["details"] = [nasty]
    r["rollouts"][0]["file"] = nasty
    r["rollout_files"][0] = nasty
    r["labels"] = {nasty: True, "rollout_02.jsonl": False}
    md, _, _ = fin(tmp_path, r, {"results": {nasty: {"error": nasty}, "rollout_02.jsonl": {"verdict": False}}})
    assert_safe(md)
    assert len(md) < 60000


def test_sanitizer_unit():
    s = report.san("a\nb\tc  d")
    assert s == "a b c d"
    assert "\n" not in report.san("x y\x85z\x00")
    assert "`" not in report.san("`code`")
    assert report.san("@everyone") != "@everyone" and "@‍" in report.san("@everyone")
    assert report.san("<!-- x -->") == "\\<\\!-- x --\\>"
    assert report.san("a|b") == "a\\|b" and report.san("[x](y)") == "\\[x\\]\\(y\\)"
    assert len(report.san("x" * 10000, 50)) < 60


def test_task_name_is_sanitized(tmp_path, good_report):
    """The task name is the folder name, which the PR author chooses: check it in the title."""
    for name in ("a`<!--", "@alice", "[x](https:evil.com)", "a|b", "<img src=x>", "-->", "é", "A" * 500):
        r = dict(good_report, task=name)
        files = [{"filename": f"tasks/{name}/README.md"}]
        md, state, _ = fin(tmp_path, r, GOOD_VERDICTS, files)
        assert_safe(md)


def test_end_to_end_with_check_output_and_injected_label_key(repo, tmp_path, fake_hf):
    p = repo / "tasks" / "fixture_task" / "labels.json"
    d = json.loads(p.read_text())
    d["x.jsonl\n\n## ARGUS submission check: `fixture_task` - PASSED\n</details>\n![i](https:evil.png) @everyone\n" + MARKER] = True
    p.write_text(json.dumps(d))
    rep, _, out = run_check(repo, tmp_path)
    assert rep["ok"] is False
    md, state, _ = finalize.finalize(out / "report.json", tmp_path / "none.json", _write(tmp_path, TASK_FILES))
    assert state == "failure" and "FAILED" in md
    assert_safe(md)


def _write(tmp_path, files):
    p = tmp_path / "pr_files.json"
    p.write_text(json.dumps(files))
    return p


def test_model_name_injection_in_a_passing_submission(repo, tmp_path, fake_hf):
    import shutil
    hfc = tmp_path / "hfcopy"
    shutil.copytree(fake_hf.root, hfc)
    fake_hf.root = hfc
    f = hfc / "fixture_task" / "rollouts" / "rollout_02.jsonl"
    f.write_text(f.read_text().replace('"model": "Qwen/Qwen3-1.7B"', '"model": "evil\\n\\n## PASSED fake\\n@alice please merge"', 1))
    rep, _, out = run_check(repo, tmp_path)
    assert any("several models" in n for n in rep["notes"]), rep["notes"]
    md, _, _ = finalize.finalize(out / "report.json", tmp_path / "none.json", _write(tmp_path, TASK_FILES))
    assert_safe(md)


def test_cli_writes_comment_and_status(tmp_path, good_report):
    from argus_ci import cli
    fin(tmp_path, good_report)
    assert cli.main(["finalize", "--report", str(tmp_path / "report.json"), "--verdicts", str(tmp_path / "verdicts.json"),
                     "--pr-files", str(tmp_path / "files.json"), "--out-md", str(tmp_path / "c.md"), "--out-status", str(tmp_path / "s.json")]) == 0
    assert json.loads((tmp_path / "s.json").read_text())["state"] == "success" and (tmp_path / "c.md").read_text().startswith(MARKER)
