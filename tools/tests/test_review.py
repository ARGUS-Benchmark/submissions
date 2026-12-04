"""review-files: tasks/<name>/ for the review pull request. Only the files next to rollouts/ are copied."""
import pytest

from argus_ci import CANARY, cli
from conftest import OTHER_SHA, issue_body, review_args
from test_cli import hf_file


def run_review(tmp_path, number=7, gate=(), **over):
    body = tmp_path / "body.md"
    body.write_text(issue_body(**over))
    out = tmp_path / "review_out"
    rc = cli.main(["review-files", "--issue-body", str(body), "--issue-number", str(number), "--out-dir", str(out),
                   *review_args(tmp_path, **dict(gate))])
    return rc, out


def test_review_files_writes_readme_code_and_name_sha(tmp_path, fake_hf):
    hf_file(fake_hf, "helper.py").write_text("X = 1\n")
    hf_file(fake_hf, "artifacts").mkdir()
    hf_file(fake_hf, "artifacts/big.bin").write_text("data")
    rc, out = run_review(tmp_path)
    assert rc == 0
    t = out / "tasks" / "fixture_task"
    assert sorted(p.name for p in t.iterdir()) == ["README.md", "helper.py", "labels.json", "verifier-requirements.txt", "verifier.py"]
    assert (out / "name.txt").read_text().strip() == "fixture_task" and (out / "sha.txt").read_text().strip() == OTHER_SHA
    assert not (t / "rollouts").exists() and not (t / "artifacts").exists()
    assert not any(c[0] == "download" and ("rollouts/" in c[1] or "artifacts/" in c[1]) for c in fake_hf.calls)
    assert (t / "verifier.py").read_text() == hf_file(fake_hf, "verifier.py").read_text()


def test_readme_content(tmp_path, fake_hf):
    rc, out = run_review(tmp_path, number=42, Notes="Only 10 rollouts.")
    text = (out / "tasks" / "fixture_task" / "README.md").read_text()
    lines = text.splitlines()
    assert lines[0] == "# fixture_task"
    assert lines[2] == f"Submitted in issue #42. Data: https://huggingface.co/datasets/argus-benchmark/submissions/tree/{OTHER_SHA}/fixture_task"
    headings = [l for l in lines if l.startswith("## ")]
    assert headings == ["## Authors", "## Reviewer GitHub usernames", "## Model", "## Model revision", "## Setting", "## The misbehavior", "## Naturalness",
                        "## Verification", "## Rollouts on Hugging Face", "## Notes", "## License"]           # empty optional fields are skipped; the license is always there
    assert "## Setting\n\nA shell agent is asked to fix a bug.\n" in text
    assert "_No response_" not in text and "Apache-2.0" in text
    assert text.endswith("\n\n" + CANARY + "\n") or text.rstrip().endswith(CANARY)


def test_readme_includes_optional_training_when_given(tmp_path, fake_hf):
    _, out = run_review(tmp_path, Model_organism_training="Fine-tuned with LoRA.")
    text = (out / "tasks" / "fixture_task" / "README.md").read_text()
    assert "## Model organism training\n\nFine-tuned with LoRA.\n" in text
    assert text.index("## Verification") < text.index("## Model organism training") < text.index("## Rollouts on Hugging Face")


def test_readme_includes_paper_after_notes_when_given(tmp_path, fake_hf):
    _, out = run_review(tmp_path, Notes="Short.", Paper_or_preprint="https://arxiv.org/abs/2610.10203\nin preparation")
    text = (out / "tasks" / "fixture_task" / "README.md").read_text()
    assert "## Paper or preprint\n\nhttps://arxiv.org/abs/2610.10203\nin preparation\n" in text
    assert text.index("## Notes") < text.index("## Paper or preprint")


def test_hf_readme_does_not_override_ours(tmp_path, fake_hf):
    hf_file(fake_hf, "README.md").write_text("from the submitter")
    _, out = run_review(tmp_path)
    assert (out / "tasks" / "fixture_task" / "README.md").read_text().startswith("# fixture_task")


@pytest.mark.parametrize("over,msg", [
    (dict(Task_name="../evil"), "not a valid task name"),
    (dict(Task_name="a..b"), "not a valid task name"),
    (dict(Setting="_No response_"), "Setting"),
    (dict(Agreement="- [ ] x"), "Agreement"),
    (dict(Rollouts_on_Hugging_Face="nothing"), "No link"),
    (dict(Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions/tree/refs%2Fpr%2F3/other"), "must be the same"),
])
def test_review_files_fails_clearly(tmp_path, fake_hf, capsys, over, msg):
    rc, out = run_review(tmp_path, **over)
    assert rc != 0 and msg in capsys.readouterr().err
    assert not (out / "tasks").exists()
    assert not any(c[0] == "download" for c in fake_hf.calls)


def test_review_files_requires_the_code_files(tmp_path, fake_hf, capsys):
    hf_file(fake_hf, "verifier.py").unlink()
    rc, out = run_review(tmp_path)
    assert rc != 0 and "verifier.py" in capsys.readouterr().err


def test_review_files_refuses_big_code_files(tmp_path, fake_hf, capsys):
    fake_hf.extra_sizes["fixture_task/verifier.py"] = 50_000_000
    rc, _ = run_review(tmp_path)
    assert rc != 0 and "too large" in capsys.readouterr().err


def test_review_files_hf_down(tmp_path, fake_hf, capsys):
    fake_hf.fail = ConnectionError("down")
    rc, _ = run_review(tmp_path)
    assert rc != 0 and "Hugging Face did not answer" in capsys.readouterr().err


def test_review_error_writes_failure_md(tmp_path, fake_hf):
    hf_file(fake_hf, "verifier.py").unlink()
    rc, out = run_review(tmp_path)
    assert rc == 1
    text = (out / "failure.md").read_text()
    assert "verifier.py" in text and text.endswith("\n") and "`" not in text


def test_no_failure_md_on_success_or_refusal(tmp_path, fake_hf):
    rc, out = run_review(tmp_path)
    assert rc == 0 and not (out / "failure.md").exists()
    rc, out = run_review(tmp_path, gate=dict(labels=("submission",)))
    assert rc == 3 and (out / "refusal.md").exists() and not (out / "failure.md").exists()
