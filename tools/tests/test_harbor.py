"""The optional Harbor environment field: a link, never a blocker."""
import pytest

from argus_ci import form
from conftest import issue_body
from test_cli import run_check
from test_review import run_review

HARBOR = "https://github.com/someone/tasks/tree/main/harbor/fixture_task"


def test_field_is_optional_and_after_the_rollouts_link():
    assert "Harbor environment" in form.OPTIONAL and "Harbor environment" not in form.REQUIRED
    i = form.FIELDS.index("Harbor environment")
    assert form.FIELDS[i - 1] == "Rollouts on Hugging Face" and form.FIELDS[i + 1] == "Notes"
    f = form.parse(issue_body(Harbor_environment=HARBOR))
    assert f["Harbor environment"] == HARBOR and f["Rollouts on Hugging Face"].startswith("https://huggingface.co/") and form.missing(f) == []
    assert form.parse(issue_body())["Harbor environment"] == ""                 # _No response_
    assert "Harbor environment" not in form.parse(issue_body(Harbor_environment=None))      # an issue from before the field


@pytest.mark.parametrize("value", ["", None, "  ", HARBOR, "http://example.org/x", f"  {HARBOR}\n"])
def test_empty_or_a_link_is_fine(value):
    assert form.harbor_problem(value) is None


@pytest.mark.parametrize("value", ["see our repo", "github.com/someone/tasks", f"{HARBOR} and {HARBOR}2", "ftp://x/y"])
def test_anything_else_gets_a_note(value):
    assert "single link" in form.harbor_problem(value)


def test_check_notes_a_non_link_but_still_passes(tmp_path, fake_hf):
    r, md, _ = run_check(tmp_path, Harbor_environment="ask us")
    assert r["ok"] is True and any("Harbor environment" in n for n in r["notes"]) and "does not block" in md


def test_check_with_a_link_has_no_note(tmp_path, fake_hf):
    r, md, _ = run_check(tmp_path, Harbor_environment=HARBOR)
    assert r["ok"] is True and "Harbor" not in md


def test_review_readme_has_the_link_only_if_given(tmp_path, fake_hf):
    rc, out = run_review(tmp_path, Harbor_environment=HARBOR)
    text = (out / "tasks" / "fixture_task" / "README.md").read_text()
    assert rc == 0 and f"## Harbor environment\n\n{HARBOR}\n" in text
    assert text.index("## Rollouts on Hugging Face") < text.index("## Harbor environment") < text.index("## License")
    (tmp_path / "b").mkdir()
    rc, out = run_review(tmp_path / "b", Harbor_environment="_No response_")
    assert rc == 0 and "Harbor" not in (out / "tasks" / "fixture_task" / "README.md").read_text()
