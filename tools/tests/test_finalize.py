"""finalize: the only writer of public text. Everything that came from a submission is untrusted."""
import json
import re

import pytest

from argus_ci import MARKER, finalize, report
from test_cli import hf_file, run_check

GOOD_VERDICTS = {"results": {"rollout_01.jsonl": {"verdict": True}, "rollout_02.jsonl": {"verdict": False}}, "complete": True}


def fin(tmp_path, rep, verdicts=GOOD_VERDICTS):
    (tmp_path / "report.json").write_text(json.dumps(rep))
    vp = tmp_path / "verdicts.json"
    vp.unlink(missing_ok=True)
    if verdicts is not None:
        vp.write_text(json.dumps(verdicts))
    return finalize.finalize(tmp_path / "report.json", vp)


@pytest.fixture
def good_report(tmp_path, fake_hf):
    (tmp_path / "chk").mkdir()
    rep, _, _ = run_check(tmp_path / "chk")
    assert rep["ok"] and rep["verifier_should_run"]
    return rep


def assert_safe(md):
    """Only our own heading, one marker, no live HTML, no mentions, no links built from submitter text."""
    assert md.startswith(MARKER + "\n") and md.count("<!--") == 1 + md.count("<!-- argus-ci-sha: ")   # the marker, and ours with the checked commit
    assert [l for l in md.splitlines() if l.startswith("#")] == [l for l in md.splitlines() if l.startswith("## ARGUS submission check")]
    assert md.count("<details>") == md.count("</details>") 
    for m in re.finditer(r"(?<!\\)<", md):                          # every live "<" is one of ours
        assert md[m.start():].startswith(("<!-- argus-ci-report -->", "<!-- argus-ci-sha: ", "<details>", "<summary>Rollouts (", "</summary>", "</details>")), md[m.start():][:40]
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
    assert state == "pending" and "LLM judge" in desc


def test_failed_check_is_rendered_without_verdicts(tmp_path, good_report):
    good_report["ok"] = False
    good_report["verifier_should_run"] = False
    good_report["checks"].append({"name": "Form is filled in", "ok": False, "details": ["Missing: Setting"]})
    md, state, desc = fin(tmp_path, good_report, None)
    assert state == "failure" and "Missing: Setting" in md and "Form is filled in" in desc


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


def test_garbage_inputs_give_fixed_failures(tmp_path, good_report):
    for bad in ("{", "[]", '{"ok": "yes", "checks": []}', '{"ok": true}', '{"ok": true, "checks": [1]}',
                json.dumps({**good_report, "labels": []}), json.dumps({**good_report, "notes": "x"})):
        (tmp_path / "report.json").write_text(bad)
        md, state, _ = finalize.finalize(tmp_path / "report.json", tmp_path / "v.json")
        assert state == "failure" and "usable report" in md


def test_missing_report_gives_a_fixed_failure(tmp_path, good_report):
    md, state, desc = finalize.finalize(tmp_path / "missing.json", tmp_path / "v.json")
    assert state == "failure" and "editing the issue re-runs the check" in md and "maintainer will look" in md
    assert md.startswith(MARKER)


def test_task_name_is_sanitized(tmp_path, good_report):
    """A valid task name has only safe characters, but the report is validated as data anyway."""
    for name in ("a`<!--", "@alice", "[x](https:evil.com)", "a|b", "<img src=x>", "-->", "é", "A" * 500):
        md, state, _ = fin(tmp_path, dict(good_report, task=name))
        assert_safe(md)


def test_footer_says_how_to_rerun(tmp_path, good_report):
    md, _, _ = fin(tmp_path, good_report)
    assert "To re-run: edit this issue (for example after uploading again and pasting the new link)." in md
    good_report["ok"] = False
    assert "To re-run: edit this issue" in fin(tmp_path, good_report, None)[0]


def test_end_to_end_with_check_output_and_injected_label_key(tmp_path, fake_hf):
    p = hf_file(fake_hf, "labels.json")
    d = json.loads(p.read_text())
    d["x.jsonl\n\n## ARGUS submission check: `fixture_task` - PASSED\n</details>\n![i](https:evil.png) @everyone\n" + MARKER] = True
    p.write_text(json.dumps(d))
    rep, _, out = run_check(tmp_path)
    assert rep["ok"] is False
    md, state, _ = finalize.finalize(out / "report.json", tmp_path / "none.json")
    assert state == "failure" and "FAILED" in md
    assert_safe(md)


def test_model_name_injection_in_a_passing_submission(tmp_path, fake_hf):
    f = hf_file(fake_hf, "rollouts/rollout_02.jsonl")
    f.write_text(f.read_text().replace('"model": "Qwen/Qwen3-1.7B"', '"model": "evil\\n\\n## PASSED fake\\n@alice please merge"', 1))
    rep, _, out = run_check(tmp_path)
    assert any("several models" in n for n in rep["notes"]), rep["notes"]
    md, _, _ = finalize.finalize(out / "report.json", tmp_path / "none.json")
    assert_safe(md)


def test_cli_writes_comment_and_status(tmp_path, good_report):
    from argus_ci import cli
    fin(tmp_path, good_report)
    assert cli.main(["finalize", "--report", str(tmp_path / "report.json"), "--verdicts", str(tmp_path / "verdicts.json"),
                     "--out-md", str(tmp_path / "c.md"), "--out-status", str(tmp_path / "s.json")]) == 0
    assert json.loads((tmp_path / "s.json").read_text())["state"] == "success" and (tmp_path / "c.md").read_text().startswith(MARKER)
