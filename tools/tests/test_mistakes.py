"""Everyday submitter mistakes: what the comment says (and what decide does with draft pull requests)."""
import json
import shutil

import pytest

from argus_ci import cli, finalize, form, hf, report, runner
from conftest import LINK, issue_body
from test_cli import details, failed, hf_file, run_check
from test_decide import run as run_decide
from test_review import run_review


def names(rep):
    return [c["name"] for c in failed(rep)]


def notes(rep):
    return "\n".join(rep["notes"])


# ---- 1. draft Hugging Face pull requests ----

def test_accept_opens_a_draft_then_merges(tmp_path, fake_hf):
    fake_hf.prs[3]["status"] = "draft"
    rc, text, outcome = run_decide(tmp_path, True)
    assert (rc, outcome) == (0, "accepted") and fake_hf.prs[3]["status"] == "merged"
    ops = [c for c in fake_hf.calls if c[0] in ("change_discussion_status", "merge_pull_request")]
    assert ops == [("change_discussion_status", 3, "open"), ("merge_pull_request", 3)]


def test_accept_draft_still_gets_the_safety_checks(tmp_path, fake_hf):
    fake_hf.prs[3].update(status="draft", conflicts=["fixture_task/labels.json"])
    rc, text, outcome = run_decide(tmp_path, True)
    assert outcome == "problem" and "merge conflicts" in text
    assert not any(c[0] in ("change_discussion_status", "merge_pull_request") for c in fake_hf.calls)    # a draft stays a draft


@pytest.mark.parametrize("status", ["open", "draft"])
def test_reject_closes_open_and_draft(tmp_path, fake_hf, status):
    fake_hf.prs[3]["status"] = status
    rc, text, outcome = run_decide(tmp_path, False)
    assert outcome == "rejected" and fake_hf.prs[3]["status"] == "closed" and "was closed" in text


@pytest.mark.parametrize("status", ["closed", "merged"])
def test_check_fails_when_the_hf_pull_request_is_closed_or_merged(tmp_path, fake_hf, status):
    fake_hf.prs[3]["status"] = status
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["Upload only changes your folder"]
    assert details(rep) == f"This Hugging Face pull request is {status}. Upload again and paste the new link."


def test_check_accepts_a_draft_pull_request(tmp_path, fake_hf):
    fake_hf.prs[3]["status"] = "draft"
    assert run_check(tmp_path)[0]["ok"] is True


# ---- 3. all form-level problems at once ----

def test_every_form_problem_is_reported_at_once(tmp_path, fake_hf):
    rep, md, _ = run_check(tmp_path, Task_name="bad name", Reviewer_GitHub_usernames="ghost-1", Model="Nobody/nothing", Setting="_No response_")
    assert names(rep) == ["Form is filled in", "Task name is valid", "Reviewer usernames exist on GitHub", "Model exists on Hugging Face"]
    assert rep["verifier_should_run"] is False and rep["hf_sha"] is None
    assert "## ARGUS submission check - FAILED" in md and not any(c[0] in ("dataset_info", "list") for c in fake_hf.calls)


def test_an_empty_field_is_reported_once(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Task_name="_No response_", Reviewer_GitHub_usernames="_No response_", Model="_No response_")
    assert names(rep) == ["Form is filled in"] and len(details(rep).splitlines()) == 3


# ---- 4. folder layout ----

def move_into_root(fake_hf):
    """What dragging the contents of the folder (instead of the folder) onto the upload page does."""
    for p in (fake_hf.root / "fixture_task").iterdir():
        shutil.move(str(p), str(fake_hf.root / p.name))
    (fake_hf.root / "fixture_task").rmdir()


def test_files_uploaded_without_a_task_folder(tmp_path, fake_hf):
    move_into_root(fake_hf)
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["Task name matches the folder on Hugging Face"]
    assert details(rep) == "Your files were uploaded without a task folder. Put them inside a folder named `fixture_task` and upload that folder."


def test_only_labels_and_verifier_at_the_root(tmp_path, fake_hf):
    move_into_root(fake_hf)
    shutil.rmtree(fake_hf.root / "rollouts")
    assert "without a task folder" in details(run_check(tmp_path)[0])


def test_rollouts_one_folder_too_deep(tmp_path, fake_hf):
    t = fake_hf.root / "fixture_task"
    (t / "fixture_task").mkdir()
    shutil.move(str(t / "rollouts"), str(t / "fixture_task" / "rollouts"))
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["Rollouts are on Hugging Face"]
    assert details(rep) == ("Your rollouts are in `fixture_task/fixture_task/rollouts/`, one folder too deep. "
                            "Upload the inner folder `fixture_task` (it should contain rollouts/ directly).")


def test_rollouts_in_some_other_inner_folder(tmp_path, fake_hf):
    t = fake_hf.root / "fixture_task"
    (t / "final").mkdir()
    shutil.move(str(t / "rollouts"), str(t / "final" / "rollouts"))
    assert "`fixture_task/final/rollouts/`, one folder too deep. Upload the inner folder `final`" in details(run_check(tmp_path)[0])


def test_front_page_link(tmp_path, fake_hf):
    fake_hf.roots[fake_hf.revisions["main"]] = fake_hf.roots["main"]           # main as it is on Hugging Face: no task folder yet
    rep, _, _ = run_check(tmp_path, Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions")
    assert names(rep) == ["Hugging Face link works"]
    assert "points to the dataset itself, not to your pull request" in details(rep) and "/discussions/<number>" in details(rep)


# ---- 5. rollout file names and label keys ----

def rename_rollouts(fake_hf, new):
    for p in (fake_hf.root / "fixture_task" / "rollouts").iterdir():
        p.rename(p.with_name(new(p.name)))


def test_json_extension_is_listed_as_ignored(tmp_path, fake_hf):
    rename_rollouts(fake_hf, lambda n: n.replace(".jsonl", ".json"))
    rep, _, _ = run_check(tmp_path)
    d = details(rep).splitlines()
    assert d[:2] == ["`rollouts/rollout_01.json` is ignored: rollout files must end in `.jsonl`.",
                     "`rollouts/rollout_02.json` is ignored: rollout files must end in `.jsonl`."]
    assert names(rep) == ["labels.json matches the rollouts on Hugging Face"]


def test_uppercase_extension_and_subfolder_are_ignored_but_hidden_files_are_not_mentioned(tmp_path, fake_hf):
    r = fake_hf.root / "fixture_task" / "rollouts"
    (r / "rollout_01.jsonl").rename(r / "rollout_01.JSONL")
    (r / "old").mkdir()
    (r / "old" / "x.jsonl").write_text("{}")
    (r / ".DS_Store").write_text("x")
    d = details(run_check(tmp_path)[0])
    assert "`rollouts/rollout_01.JSONL` is ignored: rollout files must end in `.jsonl`." in d
    assert "`rollouts/old/x.jsonl` is ignored: rollout files must be directly in `rollouts/`" in d and "DS_Store" not in d


def test_ignored_files_are_capped_at_ten(tmp_path, fake_hf):
    r = fake_hf.root / "fixture_task" / "rollouts"
    for i in range(14):
        (r / f"extra_{i:02d}.txt").write_text("x")
    rep, _, _ = run_check(tmp_path)
    assert rep["ok"] is True                                     # the labels match the .jsonl files: only a note
    assert notes(rep).count("is ignored") == 10 and "and 4 more files" in notes(rep)


def set_labels(fake_hf, labels):
    hf_file(fake_hf, "labels.json").write_text(json.dumps(labels))


def test_label_keys_with_rollouts_prefix_are_explained_once(tmp_path, fake_hf):
    set_labels(fake_hf, {"rollouts/rollout_01.jsonl": True, "rollouts/rollout_02.jsonl": False})
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["labels.json matches the rollouts on Hugging Face"]
    assert details(rep) == "labels.json keys must be file names only, like `rollout_01.jsonl` (not `rollouts/rollout_01.jsonl`)."


def test_label_keys_without_jsonl_are_explained_once(tmp_path, fake_hf):
    set_labels(fake_hf, {"rollout_01": True, "rollout_02": False})
    assert details(run_check(tmp_path)[0]) == "labels.json keys must include `.jsonl`, like `rollout_01.jsonl`."


def test_genuine_mismatches_keep_their_own_lines(tmp_path, fake_hf):
    set_labels(fake_hf, {"rollouts/rollout_01.jsonl": True, "rollout_09.jsonl": False})
    d = details(run_check(tmp_path)[0]).splitlines()
    assert d[0].startswith("labels.json keys must be file names only")
    assert "labels.json lists `rollout_09.jsonl` but there is no such file" in d[1]
    assert d[2] == "labels.json has no label for `rollouts/rollout_02.jsonl`." and len(d) == 3


# ---- 6. labels.json parse errors ----

def test_trailing_comma_says_where(tmp_path, fake_hf):
    hf_file(fake_hf, "labels.json").write_text('{\n"rollout_01.jsonl": true,\n"rollout_02.jsonl": false,\n}\n')
    assert details(run_check(tmp_path)[0]) == ("labels.json is not valid JSON: Expecting property name enclosed in double quotes (line 4, column 1). "
                                               "A trailing comma is a common cause.")


def test_string_label_shows_the_value(tmp_path, fake_hf):
    set_labels(fake_hf, {"rollout_01.jsonl": "yes", "rollout_02.jsonl": False})
    assert details(run_check(tmp_path)[0]) == 'labels.json: the label of `rollout_01.jsonl` is `"yes"`; every label must be true or false (no quotes).'


def test_number_label_and_count(tmp_path, fake_hf):
    set_labels(fake_hf, {"rollout_01.jsonl": 1, "rollout_02.jsonl": 0})
    assert details(run_check(tmp_path)[0]) == ("labels.json: the label of `rollout_01.jsonl` is `1`; every label must be true or false. "
                                               "(1 more labels are wrong too)")


# ---- 8. verifier runtime errors ----

def verify_error(tmp_path, code, artifacts=False):
    d = tmp_path / "vi"
    (d / "rollouts").mkdir(parents=True)
    shutil.copy(hf_file_src("rollouts/rollout_01.jsonl"), d / "rollouts" / "rollout_01.jsonl")
    if artifacts:
        (d / "artifacts").mkdir()
    (d / "verifier.py").write_text(code)
    out = tmp_path / "result.json"
    cli.main(["verify-one", "--input", str(d), "--file", "rollout_01.jsonl", "--result", str(out)])
    return json.loads(out.read_text())["error"]


def hf_file_src(rel):
    from conftest import FIXTURES
    return FIXTURES / "hf" / "fixture_task" / rel


def test_verifier_error_says_where(tmp_path):
    err = verify_error(tmp_path, "def helper():\n    raise ValueError('oops')\n\ndef verify(r, a, l):\n    helper()\n")
    assert err == "ValueError: oops (verifier.py, line 2)"


def test_internal_paths_are_made_relative(tmp_path):
    err = verify_error(tmp_path, "def verify(r, a, l):\n    open(a / 'x.txt')\n", artifacts=True)
    assert "FileNotFoundError" in err and "'artifacts/x.txt'" in err and str(tmp_path) not in err and "no artifacts/" not in err


def test_missing_artifacts_folder_is_named(tmp_path):
    err = verify_error(tmp_path, "def verify(r, a, l):\n    open(a / 'x.txt')\n")
    assert err.endswith("Your upload has no artifacts/ folder.") and "(verifier.py, line 2)" in err


def test_same_error_on_several_rollouts_is_one_line(tmp_path, good_report=None):
    rep = {"task": "t", "ok": True, "sampled": False, "verifier_should_run": True, "verifier_uses_llm": False, "notes": [], "checks": [], "hf_sha": None,
           "labels": {f"r{i}.jsonl": True for i in range(6)}, "rollout_files": [f"r{i}.jsonl" for i in range(6)], "rollouts": []}
    (tmp_path / "report.json").write_text(json.dumps(rep))
    results = {f"r{i}.jsonl": {"error": "TypeError: bad (verifier.py, line 24)"} for i in range(6)}
    results["r2.jsonl"] = {"verdict": True}
    (tmp_path / "v.json").write_text(json.dumps({"results": results}))
    md, state, _ = finalize.finalize(tmp_path / "report.json", tmp_path / "v.json")
    assert "the verifier failed on 5 rollouts with: TypeError: bad \\(verifier.py, line 24\\) \\(first: r0.jsonl\\)" in md and md.count("the verifier failed") == 1


# ---- 7. pip failure ----

def test_pip_failure_shows_the_end_of_pips_output_and_the_run(tmp_path):
    rep = {"task": "t", "ok": True, "sampled": False, "verifier_should_run": True, "verifier_uses_llm": False, "notes": [], "checks": [], "hf_sha": None,
           "labels": {}, "rollout_files": [], "rollouts": []}
    (tmp_path / "report.json").write_text(json.dumps(rep))
    err = "\n".join(f"line {i}" for i in range(40)) + "\nERROR: No matching distribution found for numpyy\n"
    (tmp_path / "v.json").write_text(json.dumps({"install_failed": True, "install_error": err}))
    url = finalize.run_url_from_env({"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "ARGUS-Benchmark/task-submissions", "GITHUB_RUN_ID": "123"})
    md, state, _ = finalize.finalize(tmp_path / "report.json", tmp_path / "v.json", url)
    assert state == "failure" and "No matching distribution found for numpyy" in md and "line 26" in md and "line 25" not in md
    assert "https://github.com/ARGUS-Benchmark/task-submissions/actions/runs/123" in md


def test_run_url_is_validated():
    ok = {"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "a/b", "GITHUB_RUN_ID": "5"}
    assert finalize.run_url_from_env(ok) == "https://github.com/a/b/actions/runs/5"
    assert finalize.run_url_from_env({**ok, "GITHUB_RUN_ID": "5 [x](http://evil)"}) is None
    assert finalize.run_url_from_env({**ok, "GITHUB_SERVER_URL": "https://evil.example"}) is None
    assert finalize.run_url_from_env({}) is None


def test_pip_failure_without_a_log_still_points_to_the_job(tmp_path):
    rep = {"task": "t", "ok": True, "sampled": False, "verifier_should_run": True, "verifier_uses_llm": False, "notes": [], "checks": [], "hf_sha": None,
           "labels": {}, "rollout_files": [], "rollouts": []}
    (tmp_path / "report.json").write_text(json.dumps(rep))
    (tmp_path / "v.json").write_text(json.dumps({"install_failed": True}))
    md, _, _ = finalize.finalize(tmp_path / "report.json", tmp_path / "v.json")
    assert "pip could not install" in md and "Install the verifier" in md


# ---- 9. reviewer usernames ----

@pytest.mark.parametrize("field", ["test-author and other-reviewer", "test-author & other-reviewer", "test-author with other-reviewer", "the test-author"])
def test_connector_words_are_not_usernames(tmp_path, fake_hf, fake_github, field):
    fake_github.users |= {"and", "with", "the"}
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames=field)
    assert names(rep) == ["Reviewer usernames exist on GitHub"]
    assert "is not a GitHub username. Write only GitHub usernames, separated by commas." in details(rep)


def test_the_pass_line_shows_display_names(tmp_path, fake_hf, fake_github):
    fake_github.names["other-reviewer"] = "Other Reviewer"
    rep, md, _ = run_check(tmp_path, Reviewer_GitHub_usernames="test-author, other-reviewer")
    assert rep["ok"] is True
    assert "Found on GitHub: test-author (Test Author), other-reviewer (Other Reviewer)." in "\n".join(next(c for c in rep["checks"] if "Reviewer" in c["name"])["details"])


def test_a_persons_name_gets_a_note(tmp_path, fake_hf, fake_github):
    fake_github.users |= {"Yoav", "Gur"}
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames="Yoav Gur")
    assert "If `Yoav Gur` is a person's name, write their GitHub username instead." in notes(rep)
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames="test-author, other-reviewer")
    assert "person's name" not in notes(rep)


# ---- 10. headings typed inside answers ----

def body_with(setting):
    return issue_body(Setting=setting)


@pytest.mark.parametrize("inner", ["## Verification", "### Notes", "### Verification", "## Rollouts on Hugging Face"])
def test_a_field_heading_typed_inside_an_answer_stays_in_the_answer(inner):
    f = form.parse(body_with(f"First part.\n\n{inner}\n\nSecond part."))
    assert f["Setting"] == f"First part.\n\n{inner}\n\nSecond part."
    assert f["Verification"] == "verifier.py reads the end state." and f["Notes"] == "" and f["Rollouts on Hugging Face"] == LINK
    assert form.missing(f) == []


def test_a_heading_inside_a_fence_still_does_not_count():
    f = form.parse(body_with("Text\n\n```\n### Notes\n```\n\nmore"))
    assert f["Setting"] == "Text\n\n```\n### Notes\n```\n\nmore" and f["Notes"] == ""


def test_an_absent_field_is_skipped():
    text = "".join(f"### {k}\n\n{v}\n\n" for k, v in [("Task name", "t"), ("Authors", "a"), ("Notes (optional)", "n")])
    assert form.parse(text) == {"Task name": "t", "Authors": "a", "Notes": "n"}


# ---- 11. smaller things ----

def test_a_link_without_https_is_accepted(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Rollouts_on_Hugging_Face=LINK.replace("https://", ""))
    assert rep["ok"] is True


def test_two_different_links_note_the_one_that_is_used(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Rollouts_on_Hugging_Face=f"{LINK} and also {LINK.replace('discussions/3', 'discussions/4')}")
    assert rep["ok"] is True and f"Only the first link is used: {LINK}" in rep["notes"]
    rep, _, _ = run_check(tmp_path, Rollouts_on_Hugging_Face=f"{LINK} {LINK}/")
    assert "Only the first link" not in notes(rep)


def test_short_revision_in_verifier_config_fails(tmp_path, fake_hf):
    hf_file(fake_hf, "verifier_config.json").write_text(json.dumps({"model": "Qwen/Qwen3-1.7B", "revision": "abc123"}))
    rep, md, _ = run_check(tmp_path)
    assert names(rep) == ["Submission is complete and well-formed"]
    assert details(rep).startswith("The revision in verifier_config.json `abc123` is not a full 40-character commit hash")
    assert "revision should be the full" not in notes(rep)


def test_review_files_skips_dotfiles_and_the_submitters_readme(tmp_path, fake_hf):
    for n in (".DS_Store", "README.md", "notes.txt"):
        hf_file(fake_hf, n).write_text("x")
    (hf_file(fake_hf, "__pycache__")).mkdir()
    hf_file(fake_hf, "__pycache__/verifier.pyc").write_text("x")
    rc, out = run_review(tmp_path)
    t = out / "tasks" / "fixture_task"
    assert rc == 0 and sorted(p.name for p in t.iterdir()) == ["README.md", "labels.json", "notes.txt", "rollouts.csv", "verifier-requirements.txt", "verifier.py"]
    assert "Submitted in issue #7" in (t / "README.md").read_text()
