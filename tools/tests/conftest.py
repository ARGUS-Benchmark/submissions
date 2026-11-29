"""Shared fixtures. No test touches the network: HfApi and hf_hub_download are replaced by fakes reading tests/fixtures/hf."""
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from huggingface_hub import errors as hf_errors

FIXTURES = Path(__file__).parent / "fixtures"
SHA = "a" * 40
OTHER_SHA = "b" * 40


def _bare(cls, status=None):
    e = cls.__new__(cls)
    Exception.__init__(e, "fake")
    if status is not None:
        e.response = SimpleNamespace(status_code=status)
    return e


class FakeHf:
    """Behaves like the HF dataset with one folder `fixture_task`. `revisions` maps revision -> sha. `fail` makes calls raise."""

    def __init__(self):
        self.root = FIXTURES / "hf"
        self.revisions = {"main": SHA, "refs/pr/3": OTHER_SHA, SHA: SHA, OTHER_SHA: OTHER_SHA}
        self.fail = None            # exception instance to raise from every call
        self.fail_times = 0         # raise `fail` this many times, then work
        self.calls = []
        self.extra_sizes = {}       # repo path -> fake size

    def _maybe_fail(self):
        if self.fail is not None and (self.fail_times == 0 or len([c for c in self.calls if c[0] == "try"]) <= self.fail_times):
            self.calls.append(("try",))
            if self.fail_times and len([c for c in self.calls if c[0] == "try"]) > self.fail_times:
                return
            raise self.fail

    def api(self):
        fake = self

        class Api:
            def dataset_info(self, repo_id, revision=None, **kw):
                fake.calls.append(("dataset_info", repo_id, revision))
                fake._maybe_fail()
                if revision not in fake.revisions:
                    raise _bare(hf_errors.RevisionNotFoundError, 404)
                return SimpleNamespace(sha=fake.revisions[revision])

            def list_repo_tree(self, repo_id, path_in_repo=None, recursive=False, revision=None, repo_type=None, **kw):
                fake.calls.append(("list", repo_id, path_in_repo, revision))
                fake._maybe_fail()
                base = fake.root / path_in_repo
                if not base.exists():
                    raise _bare(hf_errors.EntryNotFoundError, 404)
                for p in sorted(base.rglob("*")):
                    rel = p.relative_to(fake.root).as_posix()
                    if p.is_dir():
                        yield SimpleNamespace(path=rel)               # a folder: no size
                    else:
                        yield SimpleNamespace(path=rel, size=fake.extra_sizes.get(rel, p.stat().st_size))

        return Api()

    def download(self, repo_id, filename, revision=None, repo_type=None, local_dir=None, **kw):
        self.calls.append(("download", filename, revision))
        self._maybe_fail()
        dst = Path(local_dir) / filename
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.root / filename, dst)
        return str(dst)


@pytest.fixture
def fake_hf(monkeypatch):
    from argus_ci import hf
    fake = FakeHf()
    monkeypatch.setattr(hf, "HfApi", fake.api)
    monkeypatch.setattr(hf, "hf_hub_download", fake.download)
    monkeypatch.setattr(hf, "BACKOFF", (0, 0, 0))
    return fake


@pytest.fixture
def repo(tmp_path):
    """A repo checkout containing tasks/fixture_task (copied from the fixture) and a template; returns its root."""
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "task", root / "tasks" / "fixture_task")
    (root / "tasks" / "_template").mkdir(parents=True)
    return root
