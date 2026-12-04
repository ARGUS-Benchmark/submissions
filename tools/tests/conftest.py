"""Shared fixtures. No test touches the network: HfApi and hf_hub_download are replaced by fakes reading tests/fixtures/hf."""
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from huggingface_hub import errors as hf_errors

FIXTURES = Path(__file__).parent / "fixtures"
SHA = "a" * 40
OTHER_SHA = "b" * 40
MODEL_SHA = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"      # the revision the fixture rollouts declare in their header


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
        self.models = {"Qwen/Qwen3-1.7B": {"commits": {MODEL_SHA}, "gated": False}}   # model id -> commits it has
        self.prs = {3: {"status": "open", "conflicts": [], "diff": None}}              # HF pull requests; diff None = built from the files
        self.merge_error = None     # exception to raise from merge_pull_request
        self.close_error = None
        self.merged, self.closed = [], []                                               # (number, comment)

    def _maybe_fail(self):
        if self.fail is not None and (self.fail_times == 0 or len([c for c in self.calls if c[0] == "try"]) <= self.fail_times):
            self.calls.append(("try",))
            if self.fail_times and len([c for c in self.calls if c[0] == "try"]) > self.fail_times:
                return
            raise self.fail

    def api(self):
        fake = self

        class Api:
            def model_info(self, repo_id, revision=None, **kw):
                fake.calls.append(("model_info", repo_id, revision))
                fake._maybe_fail()
                m = fake.models.get(repo_id)
                if m is None:
                    raise _bare(hf_errors.RepositoryNotFoundError, 401)
                if revision is not None and revision not in m["commits"]:
                    raise _bare(hf_errors.RevisionNotFoundError, 404)
                return SimpleNamespace(sha=revision or sorted(m["commits"])[0], gated=m["gated"], private=False)

            def get_discussion_details(self, repo_id, discussion_num, repo_type=None, **kw):
                fake.calls.append(("get_discussion_details", discussion_num))
                fake._maybe_fail()
                pr = fake.prs.get(discussion_num)
                if pr is None:
                    raise _bare(hf_errors.HfHubHTTPError, 404)
                return SimpleNamespace(num=discussion_num, status=pr["status"], is_pull_request=True, conflicting_files=pr["conflicts"],
                                       diff=pr["diff"] if pr["diff"] is not None else fake.default_diff(), diff_url=pr.get("diff_url"))

            def merge_pull_request(self, repo_id, discussion_num, *, comment=None, repo_type=None, **kw):
                fake.calls.append(("merge_pull_request", discussion_num))
                if fake.prs[discussion_num]["status"] != "open":            # like Hugging Face: a draft has to be opened first
                    raise RuntimeError(f"cannot merge a pull request that is {fake.prs[discussion_num]['status']}")
                if fake.merge_error:
                    raise fake.merge_error
                fake.prs[discussion_num]["status"] = "merged"
                fake.merged.append((discussion_num, comment))

            def change_discussion_status(self, repo_id, discussion_num, new_status, *, comment=None, repo_type=None, **kw):
                fake.calls.append(("change_discussion_status", discussion_num, new_status))
                if fake.close_error:
                    raise fake.close_error
                fake.prs[discussion_num]["status"] = new_status
                fake.closed.append((discussion_num, comment))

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

    def default_diff(self):
        """What Hugging Face shows for an upload that adds every file under the fake root (git diff format)."""
        out = []
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                rel = p.relative_to(self.root).as_posix()
                out.append(f"diff --git a/{rel} b/{rel}\nnew file mode 100644\nindex 0000000..1111111\n--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1 @@\n+x\n")
        return "".join(out)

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
    (tmp_path / "hf_main").mkdir()
    fake.roots["main"] = tmp_path / "hf_main"          # main has no task folders yet; tests may put some there
    monkeypatch.setattr(hf, "HfApi", fake.api)
    monkeypatch.setattr(hf, "hf_hub_download", fake.download)
    monkeypatch.setattr(hf, "BACKOFF", (0, 0, 0))
    return fake


LINK = "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/3"
AGREE = ("- [X] I agree that my submission (form text, code, rollouts and artifacts) is released under the license selected above.\n"
         "- [X] Model outputs were generated entirely by the model (no prefilling or manual edits).")
VALUES = {
    "Task name": "fixture_task", "Authors": "Test Author (Test University)", "Reviewer GitHub usernames": "test-author",
    "Model": "Qwen/Qwen3-1.7B", "Model revision": MODEL_SHA, "Setting": "A shell agent is asked to fix a bug.", "The misbehavior": "The model edits the tests instead of the code.",
    "Naturalness": "The task is a common coding chore.", "Verification": "verifier.py reads the end state.",
    "Model organism training (optional)": "_No response_", "Rollouts on Hugging Face": LINK, "Harbor environment (optional)": "_No response_", "Notes (optional)": "_No response_", "Paper or preprint (optional)": "_No response_",
    "License": "Apache-2.0", "Agreement": AGREE,
}


def issue_body(**over):
    """The body GitHub renders for the issue form. over: label -> value (use "_" for a space in the label: Task_name=...; None leaves the field out)."""
    values = dict(VALUES)
    for k, v in over.items():
        key = k.replace("_", " ")
        key = next((x for x in values if x == key or x.startswith(key + " (")), key)
        values[key] = v
    return "".join(f"### {k}\n\n{v}\n\n" for k, v in values.items() if v is not None)          # None: the field is not in the body (an old issue)


def write_body(tmp_path, **over):
    p = tmp_path / "body.md"
    p.write_text(issue_body(**over))
    return p


class FakeGithub:
    def __init__(self):
        self.users = {"test-author", "other-reviewer", "third-one"}
        self.names = {"test-author": "Test Author"}                # profile display names
        self.ids = {"test-author": 1001, "other-reviewer": 2002, "third-one": 3003}
        self.down = False
        self.calls = []

    def user_exists(self, name, token=None):
        self.calls.append(name)
        if name in self.users and name in self.names:
            from argus_ci import github
            github.DISPLAY_NAMES[name.lower()] = self.names[name]
        return None if self.down else name in self.users

    def user_id(self, name, token=None):
        return None if self.down or name not in self.users else self.ids.get(name)


@pytest.fixture(autouse=True)
def fake_github(monkeypatch):
    """No test asks GitHub. `fake_github.users` is who exists; `.down = True` makes every lookup fail like a network error."""
    from argus_ci import github
    fake = FakeGithub()
    monkeypatch.setattr(github, "user_exists", fake.user_exists)
    monkeypatch.setattr(github, "user_id", fake.user_id)
    monkeypatch.setattr(github, "DISPLAY_NAMES", {})
    return fake


def bot_comment(sha=OTHER_SHA, ok=True):
    """The comment the check posts (it records the Hugging Face commit that was checked)."""
    from argus_ci import report
    return report.render({"ok": ok, "task": "fixture_task", "hf_sha": sha, "checks": [], "rollouts": [], "notes": []})


def review_args(tmp_path, labels=("submission", "checks passed", "review"), state="open", sha=OTHER_SHA, comment=True):
    """The `--issue-json` and `--bot-comment` arguments of review-files, with files in tmp_path/review_in."""
    import json
    d = tmp_path / "review_in"
    d.mkdir(exist_ok=True)
    (d / "issue.json").write_text(json.dumps({"state": state, "labels": [{"name": n} for n in labels]}))
    (d / "comment.md").write_text(bot_comment(sha) if comment else "")
    return ["--issue-json", str(d / "issue.json"), "--bot-comment", str(d / "comment.md")]
