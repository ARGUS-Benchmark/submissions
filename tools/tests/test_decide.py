"""decide: merge or close the Hugging Face pull request when the review pull request on GitHub is merged or closed."""
import pytest

from argus_ci import cli, decide, form, review
from conftest import OTHER_SHA, issue_body

REPO = "ARGUS-Benchmark/task-submissions"
GH_PR = f"https://github.com/{REPO}/pull/9"


def readme(number=7, sha=OTHER_SHA):
    return review.render_readme("fixture_task", number, sha, form.parse(issue_body()))


def run(tmp_path, merged, body=None, readme_text="default", task="fixture_task", issue=7, pr=9):
    b = tmp_path / "issue.md"
    b.write_text(issue_body() if body is None else body)
    out, outcome = tmp_path / "comment.md", tmp_path / "outcome.txt"
    args = ["decide", "--merged", "true" if merged else "false", "--task", task, "--issue", str(issue), "--pr", str(pr),
            "--issue-body", str(b), "--repo", REPO, "--out", str(out), "--out-outcome", str(outcome)]
    if merged:
        r = tmp_path / "README.md"
        r.write_text(readme() if readme_text == "default" else readme_text)
        args += ["--readme", str(r)]
    rc = cli.main(args)
    return rc, out.read_text(), outcome.read_text().strip()


def test_merge_happy_path(tmp_path, fake_hf):
    rc, text, outcome = run(tmp_path, True)
    assert (rc, outcome) == (0, "accepted")
    assert fake_hf.merged == [(3, f"Accepted: {GH_PR}")] and fake_hf.prs[3]["status"] == "merged"
    assert GH_PR in text and "discussions/3" in text and "tree/main/fixture_task" in text and text.startswith("Accepted")


def test_sha_changed_after_the_check_is_not_merged(tmp_path, fake_hf):
    fake_hf.revisions["refs/pr/3"] = "d" * 40
    rc, text, outcome = run(tmp_path, True)
    assert (rc, outcome) == (1, "problem") and fake_hf.merged == []
    assert "changed after the commit that was checked and reviewed" in text and OTHER_SHA in text and "d" * 40 in text and "edit the issue" in text and "by hand" in text and "was not merged" in text


def test_out_of_folder_path_is_not_merged(tmp_path, fake_hf):
    fake_hf.prs[3]["diff"] = fake_hf.default_diff() + "diff --git a/other_task/labels.json b/other_task/labels.json\ndeleted file mode 100644\n"
    rc, text, outcome = run(tmp_path, True)
    assert (rc, outcome) == (1, "problem") and fake_hf.merged == []
    assert "outside `fixture_task/`" in text and "`other_task/labels.json`" in text


def test_rename_out_of_folder_is_not_merged(tmp_path, fake_hf):
    fake_hf.prs[3]["diff"] = "diff --git a/fixture_task/x b/stolen/x\nrename from fixture_task/x\nrename to stolen/x\n"
    assert run(tmp_path, True)[2] == "problem" and fake_hf.merged == []


@pytest.mark.parametrize("status", ["merged", "closed"])
def test_hf_pr_not_open_is_not_merged(tmp_path, fake_hf, status):
    fake_hf.prs[3]["status"] = status
    rc, text, outcome = run(tmp_path, True)
    assert (rc, outcome) == (1, "problem") and fake_hf.merged == [] and f"already {status}" in text


def test_non_pr_link_is_not_merged(tmp_path, fake_hf):
    body = issue_body(Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions/tree/main/fixture_task")
    rc, text, outcome = run(tmp_path, True, body=body)
    assert (rc, outcome) == (1, "problem") and fake_hf.merged == [] and "not a Hugging Face pull request link" in text


def test_refs_pr_link_works_too(tmp_path, fake_hf):
    body = issue_body(Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions/tree/refs/pr/3/fixture_task")
    assert run(tmp_path, True, body=body)[2] == "accepted"


def test_merge_error_is_reported_not_swallowed(tmp_path, fake_hf):
    fake_hf.merge_error = RuntimeError("403 forbidden")
    rc, text, outcome = run(tmp_path, True)
    assert (rc, outcome) == (1, "problem") and "Merging the Hugging Face pull request #3 failed" in text and "by hand" in text


def test_conflicts_are_not_merged(tmp_path, fake_hf):
    fake_hf.prs[3]["conflicts"] = ["fixture_task/labels.json"]
    assert run(tmp_path, True)[2] == "problem" and fake_hf.merged == []


def test_diff_too_large_is_not_merged(tmp_path, fake_hf, monkeypatch):
    from argus_ci import hf
    fake_hf.prs[3].update(diff="", diff_url="https://example.invalid/d")
    monkeypatch.setattr(hf, "_stream_diff_lines", lambda url: (_ for _ in ()).throw(hf.DiffUnavailable("the diff is larger than 300 MB")))
    rc, text, outcome = run(tmp_path, True)
    assert outcome == "problem" and fake_hf.merged == [] and "could not be listed" in text


def test_hf_unreachable_is_not_merged(tmp_path, fake_hf):
    fake_hf.fail = ConnectionError("down")
    rc, text, outcome = run(tmp_path, True)
    assert (rc, outcome) == (1, "problem") and fake_hf.merged == []


@pytest.mark.parametrize("readme_text", ["", "# t\n\nno pin here\n"])
def test_merged_without_pin_is_not_merged(tmp_path, fake_hf, readme_text):
    assert run(tmp_path, True, readme_text=readme_text)[2] == "problem" and fake_hf.merged == []


def test_readme_for_another_issue_or_folder_is_not_merged(tmp_path, fake_hf):
    assert run(tmp_path, True, readme_text=readme(number=8))[2] == "problem"
    assert run(tmp_path, True, readme_text=readme().replace("/fixture_task", "/someone_else"))[2] == "problem"
    assert fake_hf.merged == []


def test_issue_for_another_task_name_is_not_merged(tmp_path, fake_hf):
    assert run(tmp_path, True, body=issue_body(Task_name="another_name"))[2] == "problem" and fake_hf.merged == []


def test_bad_task_name_is_not_used(tmp_path, fake_hf):
    assert run(tmp_path, True, task="../x")[2] == "problem" and fake_hf.calls == []


# ---- closed without merge ----

def test_reject_closes_the_hf_pr(tmp_path, fake_hf):
    rc, text, outcome = run(tmp_path, False)
    assert (rc, outcome) == (0, "rejected")
    assert fake_hf.closed == [(3, f"Not accepted: {GH_PR}")] and fake_hf.merged == []
    assert "closed without merging" in text and "Hugging Face upload" in text and "was closed" in text and "closed as rejected" in text and "stays open" not in text


def test_reject_leaves_a_merged_or_closed_hf_pr(tmp_path, fake_hf):
    fake_hf.prs[3]["status"] = "closed"
    rc, text, outcome = run(tmp_path, False)
    assert (rc, outcome) == (0, "rejected") and fake_hf.closed == [] and "already closed" in text


def test_reject_with_non_pr_link_only_comments(tmp_path, fake_hf):
    body = issue_body(Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions/tree/main/fixture_task")
    rc, text, outcome = run(tmp_path, False, body=body)
    assert (rc, outcome) == (0, "rejected") and fake_hf.closed == [] and "nothing was closed on Hugging Face" in text


def test_reject_close_error_fails_loudly(tmp_path, fake_hf):
    fake_hf.close_error = RuntimeError("boom")
    rc, text, outcome = run(tmp_path, False)
    assert (rc, outcome) == (1, "problem") and "could not be closed" in text


# ---- finding the issue ----

def test_find_issue_merged_uses_the_readme():
    assert decide.find_issue("Closes #7", readme(7)) == 7
    assert decide.find_issue("", readme(7)) == 7
    with pytest.raises(decide.Problem):
        decide.find_issue("Closes #8", readme(7))
    with pytest.raises(decide.Problem):
        decide.find_issue("Closes #7", "no pin")


def test_find_issue_closed_uses_the_body():
    assert decide.find_issue("text\n\nCloses #12\n") == 12
    assert decide.find_issue("Closes #1\nCloses #2") == 2              # the last line is the bot's own
    for bad in ("", "Closes #x", "see Closes #3 inline"):
        with pytest.raises(decide.Problem):
            decide.find_issue(bad)


def test_issue_number_command(tmp_path, capsys):
    b, r = tmp_path / "b.md", tmp_path / "r.md"
    b.write_text("Closes #7\n")
    r.write_text(readme(7))
    assert cli.main(["issue-number", "--pr-body", str(b)]) == 0 and capsys.readouterr().out.strip() == "7"
    assert cli.main(["issue-number", "--pr-body", str(b), "--readme", str(r)]) == 0
    assert cli.main(["issue-number", "--pr-body", str(b), "--readme", str(tmp_path / "missing.md")]) == 1


def test_decide_rejects_non_digit_numbers(tmp_path, fake_hf):
    b = tmp_path / "b.md"
    b.write_text("x")
    assert cli.main(["decide", "--merged", "false", "--task", "t", "--issue", "7;x", "--pr", "9", "--issue-body", str(b),
                     "--out", str(tmp_path / "o")]) == 2


def test_form_text_with_a_closes_line_does_not_confuse_the_issue_number():
    from argus_ci import decide
    body = "Task `t`, submitted in #7.\n\n---\n\n## Notes\n\nCloses #3\n\nCloses #7\n"
    assert decide.find_issue(body) == 7
