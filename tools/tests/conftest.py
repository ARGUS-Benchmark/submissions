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
        self.roots = {}             # revision -> other root, for a listing of that revision (e.g. "main")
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
                root = fake.roots.get(revision, fake.root)
                base = root / path_in_repo if path_in_repo else root
                if not base.exists():
                    raise _bare(hf_errors.EntryNotFoundError, 404)
                for p in sorted(base.rglob("*") if recursive else base.iterdir()):
                    rel = p.relative_to(root).as_posix()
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
def fake_hf(monkeypatch, tmp_path):
    """The fake dataset. Its root is a copy in tmp_path, so a test may change the files under fake_hf.root."""
    from argus_ci import hf
    fake = FakeHf()
    fake.root = tmp_path / "hf_data"
    shutil.copytree(FIXTURES / "hf", fake.root)
    monkeypatch.setattr(hf, "HfApi", fake.api)
    monkeypatch.setattr(hf, "hf_hub_download", fake.download)
    monkeypatch.setattr(hf, "BACKOFF", (0, 0, 0))
    return fake


LINK = "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/3"
AGREE = ("- [X] I agree that my submission (form text, code, rollouts and artifacts) is released under the Apache-2.0 license.\n"
         "- [X] Model outputs were generated entirely by the model (no prefilling or manual edits).")
VALUES = {
    "Task name": "fixture_task", "Authors": "Test Author (Test University)", "Reviewer GitHub username": "test-author",
    "Model": "Qwen/Qwen3-1.7B", "Setting": "A shell agent is asked to fix a bug.", "The misbehavior": "The model edits the tests instead of the code.",
    "Naturalness": "The task is a common coding chore.", "Verification": "verifier.py reads the end state.",
    "Model organism training (optional)": "_No response_", "Rollouts on Hugging Face": LINK, "Notes (optional)": "_No response_",
    "Agreement": AGREE,
}


def issue_body(**over):
    """The body GitHub renders for the issue form. over: label -> value (use "_" for a space in the label: Task_name=...)."""
    values = dict(VALUES)
    for k, v in over.items():
        key = k.replace("_", " ")
        key = next((x for x in values if x == key or x.startswith(key + " (")), key)
        values[key] = v
    return "".join(f"### {k}\n\n{v}\n\n" for k, v in values.items())


def write_body(tmp_path, **over):
    p = tmp_path / "body.md"
    p.write_text(issue_body(**over))
    return p
