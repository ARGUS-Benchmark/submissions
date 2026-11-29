import pytest

from argus_ci.scope import ScopeError, task_dir


def test_scope_single_task():
    assert task_dir(["tasks/foo/README.md", "tasks/foo/labels.json", "tasks/foo/sub/x.py"]) == "tasks/foo"


def test_scope_two_tasks_names_paths():
    with pytest.raises(ScopeError) as e:
        task_dir(["tasks/foo/README.md", "tasks/bar/README.md"])
    msg = str(e.value)
    assert "tasks/foo" in msg and "tasks/bar" in msg and "one task" in msg


def test_scope_template_rejected():
    with pytest.raises(ScopeError) as e:
        task_dir(["tasks/_template/README.md"])
    assert "tasks/_template/README.md" in str(e.value)


def test_scope_template_with_real_task_rejected():
    with pytest.raises(ScopeError) as e:
        task_dir(["tasks/foo/README.md", "tasks/_template/labels.json"])
    assert "tasks/_template/labels.json" in str(e.value)


def test_scope_outside_tasks_names_paths():
    with pytest.raises(ScopeError) as e:
        task_dir(["tasks/foo/README.md", ".github/workflows/check.yml", "README.md"])
    msg = str(e.value)
    assert ".github/workflows/check.yml" in msg and "README.md" in msg


def test_scope_file_directly_under_tasks_rejected():
    with pytest.raises(ScopeError):
        task_dir(["tasks/notes.md"])


def test_scope_empty():
    with pytest.raises(ScopeError):
        task_dir([])
    with pytest.raises(ScopeError):
        task_dir(["", "  "])


def test_scope_normalises_paths():
    assert task_dir(["./tasks/foo/a", "tasks//foo/b\r"]) == "tasks/foo"
