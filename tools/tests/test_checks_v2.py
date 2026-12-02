"""Checks added with the accept flow: upload only changes the folder, model exists, reviewers exist, viewer link."""
import shutil

import pytest
from huggingface_hub import errors as hf_errors

from argus_ci import github, hf, report
from conftest import MODEL_SHA, OTHER_SHA
from test_cli import details, failed, run_check


REAL_USER_EXISTS = github.user_exists      # the autouse fixture replaces github.user_exists for each test; this is the real one


def names(rep):
    return [c["name"] for c in failed(rep)]


# ---- Upload only changes your folder ----

def test_upload_outside_folder_fails_and_lists_up_to_ten(tmp_path, fake_hf):
    extra = "".join(f"diff --git a/other_{i:02d}/x.txt b/other_{i:02d}/x.txt\nnew file mode 100644\n" for i in range(12))
    fake_hf.prs[3]["diff"] = fake_hf.default_diff() + extra
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["Upload only changes your folder"]
    d = details(rep)
    assert "outside `fixture_task/`" in d and "`other_00/x.txt`" in d and "`other_09/x.txt`" in d and "other_10" not in d and "and 2 more" in d


def test_upload_deleting_or_renaming_outside_is_caught(tmp_path, fake_hf):
    fake_hf.prs[3]["diff"] = fake_hf.default_diff() + "diff --git a/old/x b/old/x\ndeleted file mode 100644\n"
    assert "`old/x`" in details(run_check(tmp_path)[0])
    fake_hf.prs[3]["diff"] = fake_hf.default_diff() + "diff --git a/fixture_task/a b/elsewhere/a\nsimilarity index 100%\nrename from fixture_task/a\nrename to elsewhere/a\n"
    assert "`elsewhere/a`" in details(run_check(tmp_path)[0])


def test_name_already_on_main_fails(tmp_path, fake_hf):
    (fake_hf.roots["main"] / "fixture_task" / "rollouts").mkdir(parents=True)
    (fake_hf.roots["main"] / "fixture_task" / "labels.json").write_text("{}")
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["Upload only changes your folder"]
    assert "The name `fixture_task` is already used by an accepted task. Choose another name: rename your folder, upload again, and change the Task name." in details(rep)


def test_non_pr_link_skips_the_upload_check(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions/tree/" + OTHER_SHA + "/fixture_task")
    assert "Upload only changes your folder" not in [c["name"] for c in rep["checks"]]


def test_diff_that_cannot_be_read_is_a_note_not_a_failure(tmp_path, fake_hf, monkeypatch):
    fake_hf.prs[3]["diff"] = ""
    fake_hf.prs[3]["diff_url"] = "https://example.invalid/files.diff"
    monkeypatch.setattr(hf, "_stream_diff_lines", lambda url: (_ for _ in ()).throw(hf.DiffUnavailable("the diff is larger than 300 MB")))
    rep, _, _ = run_check(tmp_path)
    assert rep["ok"] is True and any("maintainer will check" in n for n in rep["notes"])


def test_diff_is_read_from_the_url_when_not_inline(tmp_path, fake_hf, monkeypatch):
    fake_hf.prs[3]["diff"] = ""
    fake_hf.prs[3]["diff_url"] = "https://example.invalid/files.diff"
    monkeypatch.setattr(hf, "_stream_diff_lines", lambda url: iter((fake_hf.default_diff() + "diff --git a/zzz b/zzz\n").splitlines()))
    assert "`zzz`" in details(run_check(tmp_path)[0])


def test_upload_check_hf_down_is_our_problem(tmp_path, fake_hf, monkeypatch):
    monkeypatch.setattr(hf, "pr_details", lambda n: (_ for _ in ()).throw(hf.HFUnavailable("Hugging Face did not answer (not your fault)")))
    rep, md, _ = run_check(tmp_path)
    assert names(rep) == ["Upload only changes your folder"] and "problem on our side" in md


@pytest.mark.parametrize("diff,paths", [
    ("diff --git a/x/a b/x/a\n", {"x/a"}),
    ("diff --git a/x/a b/y/b\nrename from x/a\nrename to y/b\n", {"x/a", "y/b"}),
    ("diff --git a/x/a b b/x/a b\n", {"x/a b"}),
    ('diff --git "a/x/\\303\\251" "b/x/\\303\\251"\n', {"(unreadable path)"}),
    ("+diff --git a/evil b/evil\n context\n", set()),                       # file content is never a header
    ("diff --git a/x/a b/x/a\r\ncopy from p/q\r\ncopy to x/a\r\n", {"x/a", "p/q"}),
])
def test_diff_paths(diff, paths):
    assert hf.diff_paths(diff.splitlines(keepends=True)) == paths


def test_outside_rejects_prefix_lookalikes_and_traversal():
    assert hf.outside({"t/a", "t/../x", "tt/a", "t"}, "t") == ["t", "t/../x", "tt/a"]


# ---- Model exists on Hugging Face ----

@pytest.mark.parametrize("gated", ["manual", "auto", True])
def test_gated_model_is_rejected(tmp_path, fake_hf, gated):
    fake_hf.models["Qwen/Qwen3-1.7B"]["gated"] = gated
    rep, _, _ = run_check(tmp_path)
    assert names(rep) == ["Model exists on Hugging Face"]
    assert details(rep) == ("The model `Qwen/Qwen3-1.7B` is gated on Hugging Face. "
                            "Only models anyone can download without requesting access are accepted.")


def test_gated_model_error_from_hugging_face_is_the_gated_message(tmp_path, fake_hf, monkeypatch):
    from conftest import _bare
    from huggingface_hub import errors as hf_errors

    class Api:
        def model_info(self, *a, **k):
            raise _bare(hf_errors.GatedRepoError, 401)
    monkeypatch.setattr(hf, "HfApi", Api)
    assert "is gated on Hugging Face" in hf.model_problem("Qwen/Qwen3-1.7B", MODEL_SHA)


def test_ungated_public_model_is_fine(tmp_path, fake_hf):
    assert fake_hf.models["Qwen/Qwen3-1.7B"]["gated"] is False
    assert run_check(tmp_path)[0]["ok"] is True


@pytest.mark.parametrize("model,rev,part", [
    ("Qwen/Qwen3-1.7B", "main", "40-character"), ("Qwen/Qwen3-1.7B", MODEL_SHA[:10], "40-character"), ("Qwen/Qwen3-1.7B", "g" * 40, "40-character"),
    ("Qwen/Nope", MODEL_SHA, "not found on Hugging Face, or it is private"), ("Qwen", MODEL_SHA, "not a Hugging Face model id"),
    ("Qwen/Qwen3-1.7B", "d" * 40, "has no revision")])
def test_model_problems(tmp_path, fake_hf, model, rev, part):
    rep, _, _ = run_check(tmp_path, Model=model, Model_revision=rev)
    assert names(rep) == ["Model exists on Hugging Face"] and part in details(rep)
    assert not any(c[0] in ("dataset_info", "list") for c in fake_hf.calls)            # stops before the data checks


def test_model_revision_must_resolve_to_that_exact_commit(tmp_path, fake_hf, monkeypatch):
    class Api:
        def model_info(self, repo_id, revision=None, **kw):
            from types import SimpleNamespace
            return SimpleNamespace(sha="e" * 40)
    monkeypatch.setattr(hf, "HfApi", Api)
    assert "not exactly a commit" in hf.model_problem("a/b", "f" * 40)


def test_model_hf_down_is_our_problem(tmp_path, fake_hf):
    fake_hf.fail = ConnectionError("down")
    rep, md, _ = run_check(tmp_path)
    assert names(rep) == ["Model exists on Hugging Face"] and "not your fault" in md and "problem on our side" in md


def test_model_missing_fields_are_form_failures(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Model_revision="_No response_")
    assert names(rep) == ["Form is filled in"] and "Model revision" in details(rep)


# ---- Reviewers ----

def test_reviewers_all_exist_with_at_signs_and_commas(tmp_path, fake_hf, fake_github):
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames="@test-author, other-reviewer")
    assert rep["ok"] is True and fake_github.calls == ["test-author", "other-reviewer"]


def test_reviewers_unknown_names_are_listed(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames="test-author ghost-1, @ghost-2")
    assert names(rep) == ["Reviewer usernames exist on GitHub"]
    d = details(rep)
    assert "`ghost-1`" in d and "`ghost-2`" in d and "`test-author`" not in d
    assert not any(c[0] in ("dataset_info", "list") for c in fake_hf.calls)               # form-level check, before the dataset


def test_reviewer_with_bad_shape_is_not_sent_to_github(tmp_path, fake_hf, fake_github):
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames="../../x")
    assert names(rep) == ["Reviewer usernames exist on GitHub"] and fake_github.calls == []


def test_reviewers_github_down_is_a_note(tmp_path, fake_hf, fake_github):
    fake_github.down = True
    rep, md, _ = run_check(tmp_path)
    assert rep["ok"] is True and any("GitHub could not be reached" in n for n in rep["notes"])


def test_too_many_reviewers(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Reviewer_GitHub_usernames=" ".join(f"u{i}" for i in range(11)))
    assert names(rep) == ["Reviewer usernames exist on GitHub"] and "at most 10" in details(rep)


# ---- Author usernames ----

def test_authors_with_usernames_are_checked_like_reviewers(tmp_path, fake_hf, fake_github):
    rep, _, _ = run_check(tmp_path, Authors="Test Author, Test University, @test-author\nOther Person, Uni, @other-reviewer\nNo Account, Uni")
    assert rep["ok"] is True and fake_github.calls == ["test-author", "test-author", "other-reviewer"]
    assert any(c["name"] == "Author usernames exist on GitHub" and "Found on GitHub" in " ".join(c["details"]) for c in rep["checks"])


def test_authors_unknown_username_fails(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Authors="Test Author, Uni, @test-author\nGhost, Uni, @ghost-1")
    assert names(rep) == ["Author usernames exist on GitHub"]
    d = details(rep)
    assert "`ghost-1`" in d and "`test-author`" not in d and "without a GitHub account" in d


def test_authors_without_usernames_or_with_emails_ask_github_nothing(tmp_path, fake_hf, fake_github):
    rep, _, _ = run_check(tmp_path, Authors="Jane Doe, Uni, jane@example.com")
    assert rep["ok"] is True and fake_github.calls == ["test-author"]                 # only the reviewer
    assert "Author usernames exist on GitHub" not in [c["name"] for c in rep["checks"]]


def test_authors_github_down_is_a_note(tmp_path, fake_hf, fake_github):
    fake_github.down = True
    rep, _, _ = run_check(tmp_path, Authors="Jane, Uni, @janedoe")
    assert rep["ok"] is True and any("author usernames were not checked" in n for n in rep["notes"])


def test_too_many_author_usernames(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Authors="\n".join(f"A, U, @u{i}" for i in range(51)))
    assert names(rep) == ["Author usernames exist on GitHub"] and "at most 50" in details(rep)


def test_check_reviewers_function_is_injectable():
    assert github.check_reviewers(["a", "b", "c d"], exists=lambda n: {"a": True, "b": None}.get(n, False)) == (["c d"], ["b"])


def test_real_user_exists_never_touches_the_network_for_bad_names_and_maps_errors(monkeypatch):
    import io
    import json
    import urllib.error
    assert REAL_USER_EXISTS("a b") is False and REAL_USER_EXISTS("../x") is False

    def fake_urlopen(code=None, body=None, exc=None):
        def f(req, timeout=None):
            if exc:
                raise exc
            if code:
                raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
            return io.BytesIO(json.dumps(body).encode())
        return f
    for kw, want in [({"body": {"type": "User"}}, True), ({"body": {"type": "Organization"}}, False), ({"code": 404}, False),
                     ({"code": 403}, None), ({"exc": TimeoutError()}, None)]:
        monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen(**kw))
        assert REAL_USER_EXISTS("alice") is want


# ---- viewer link ----

def test_report_has_viewer_link_under_the_count(tmp_path, fake_hf):
    rep, md, _ = run_check(tmp_path)
    line = f"Browse all rollouts in the viewer: https://argus-benchmark.github.io/task-submissions/viewer/?hf={OTHER_SHA}/fixture_task"
    assert line in md
    lines = md.splitlines()
    assert "rollouts checked" in lines[lines.index(line) - 2]


def test_no_viewer_link_for_a_bad_name_or_sha():
    assert hf.viewer_browse_url("a" * 40, "ok_name.1") == "https://argus-benchmark.github.io/task-submissions/viewer/?hf=" + "a" * 40 + "/ok_name.1"
    assert hf.viewer_browse_url("a" * 39, "x") is None and hf.viewer_browse_url("a" * 40, "../x") is None and hf.viewer_browse_url(None, "x") is None
    r = {"task": "x/../y", "ok": True, "checks": [], "hf_sha": "a" * 40, "sampled": False, "notes": [],
         "rollouts": [{"file": "r.jsonl", "label": True, "calls": 1, "bytes": 1, "verdict": None, "viewer_url": None}]}
    assert "Browse all rollouts" not in report.render(r)
