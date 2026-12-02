import pytest
from huggingface_hub import errors as hf_errors

from argus_ci import hf
from conftest import OTHER_SHA, SHA, _bare

B = "https://huggingface.co/datasets/argus-benchmark/submissions"


def test_parse_link_discussion_url():
    assert hf.parse_link(B + "/discussions/3", "t") == hf.Ref("argus-benchmark/submissions", "refs/pr/3", "t")


def test_parse_link_discussion_url_trailing_slash_and_tab():
    assert hf.parse_link(B + "/discussions/12/", "t").revision == "refs/pr/12"
    assert hf.parse_link(B + "/discussions/12/files#x", "t").revision == "refs/pr/12"


@pytest.mark.parametrize("link", [
    B, B + "/", B + "/tree/main", B + "/tree/main/my_task", B + "/tree/" + SHA + "/my_task/", B + "/blob/main/my_task/notes.txt",
    B + "/resolve/main/my_task/artifacts/x/y.bin", B + "/tree/refs%2Fconvert%2Fparquet/my_task", B + "/tree/refs/convert/parquet/my_task",
    B + "/commit/" + SHA, B + "/tree/refs%2Fpr%2Fabc/my_task"])
def test_parse_link_only_pull_requests_are_accepted(link):
    """A dataset-root, branch or commit link is not a pull request: it cannot be merged and skips the upload checks."""
    with pytest.raises(hf.LinkError) as e:
        hf.parse_link(link, "t")
    m = str(e.value)
    assert "pull request Hugging Face created for your upload" in m and "/discussions/<number>" in m
    assert "also works" not in m and "tree/<revision>" not in m                       # the old hint is gone


def test_parse_link_encoded_pr_ref():
    r = hf.parse_link(B + "/tree/refs%2Fpr%2F3/my_task", "t")
    assert (r.revision, r.path) == ("refs/pr/3", "my_task")


def test_parse_link_unencoded_pr_ref():
    r = hf.parse_link(B + "/tree/refs/pr/3/my_task/rollouts", "t")
    assert (r.revision, r.path) == ("refs/pr/3", "my_task")


def test_parse_link_tree_without_path_uses_task_name():
    assert hf.parse_link(B + "/tree/refs%2Fpr%2F3", "mine").path == "mine"


def test_parse_link_blob_and_resolve_file_links_of_a_pull_request():
    r = hf.parse_link(B + "/blob/refs%2Fpr%2F3/my_task/rollouts/r1.jsonl", "t")
    assert (r.revision, r.path) == ("refs/pr/3", "my_task")
    r = hf.parse_link(B + "/resolve/refs%2Fpr%2F3/my_task/artifacts/x/y.bin", "t")
    assert (r.revision, r.path) == ("refs/pr/3", "my_task")
    r = hf.parse_link(B + "/blob/refs%2Fpr%2F0003/my_task/notes.txt", "t")
    assert (r.revision, r.path) == ("refs/pr/3", "my_task")


def test_parse_link_whitespace_markdown_and_case():
    assert hf.parse_link("  <" + B.replace("argus-benchmark/submissions", "argus-benchmark/Submissions") + "/discussions/3>\n", "t").repo_id == "argus-benchmark/submissions"
    assert hf.parse_link("[my upload](" + B + "/discussions/3)", "t").revision == "refs/pr/3"
    assert hf.parse_link("Here: " + B + "/discussions/3 thanks", "t").revision == "refs/pr/3"


def test_parse_link_wrong_repo_message():
    with pytest.raises(hf.LinkError) as e:
        hf.parse_link("https://huggingface.co/datasets/someone/else/discussions/3", "t")
    m = str(e.value)
    assert "argus-benchmark/submissions" in m and "someone/else" in m and "/discussions/" in m


@pytest.mark.parametrize("bad", ["", "not a link", "https://example.com/datasets/argus-benchmark/submissions",
                                 "https://huggingface.co/argus-benchmark/submissions/discussions/3",   # a model repo, not a dataset
                                 "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/",
                                 "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/abc"])
def test_parse_link_bad_links_show_example(bad):
    with pytest.raises(hf.LinkError) as e:
        hf.parse_link(bad, "t")
    assert "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/" in str(e.value)


def test_resolve_returns_sha(fake_hf):
    assert hf.resolve(hf.Ref("argus-benchmark/submissions", "refs/pr/3", "fixture_task")) == OTHER_SHA


def test_resolve_unknown_revision_is_link_error(fake_hf):
    with pytest.raises(hf.LinkError) as e:
        hf.resolve(hf.Ref("argus-benchmark/submissions", "refs/pr/99", "fixture_task"))
    assert "refs/pr/99" in str(e.value)


def test_resolve_network_error_is_hf_unavailable(fake_hf):
    fake_hf.fail = ConnectionError("boom")
    with pytest.raises(hf.HFUnavailable) as e:
        hf.resolve(hf.Ref("argus-benchmark/submissions", "main", "fixture_task"))
    assert "not your fault" in str(e.value)
    assert len([c for c in fake_hf.calls if c[0] == "dataset_info"]) == 3      # retried


def test_resolve_server_error_is_hf_unavailable(fake_hf):
    fake_hf.fail = _bare(hf_errors.HfHubHTTPError, 503)
    with pytest.raises(hf.HFUnavailable):
        hf.resolve(hf.Ref("argus-benchmark/submissions", "main", "fixture_task"))


def test_resolve_retry_then_success(fake_hf):
    fake_hf.fail = ConnectionError("blip")
    fake_hf.fail_times = 2
    assert hf.resolve(hf.Ref("argus-benchmark/submissions", "main", "fixture_task")) == SHA


def test_list_files(fake_hf):
    ref = hf.Ref("argus-benchmark/submissions", "main", "fixture_task")
    files = hf.list_files(ref, SHA)
    assert [p for p, _ in files] == ["fixture_task/labels.json", "fixture_task/rollouts/rollout_01.jsonl", "fixture_task/rollouts/rollout_02.jsonl",
                                     "fixture_task/verifier-requirements.txt", "fixture_task/verifier.py"]
    assert all(isinstance(s, int) and s > 0 for _, s in files)


def test_list_files_missing_folder_is_empty(fake_hf):
    assert hf.list_files(hf.Ref("argus-benchmark/submissions", "main", "nope"), SHA) == []


def test_download_puts_files_relative_to_ref_path(fake_hf, tmp_path):
    ref = hf.Ref("argus-benchmark/submissions", "main", "fixture_task")
    hf.download(ref, SHA, tmp_path / "d", ["fixture_task/rollouts/rollout_01.jsonl"])
    assert (tmp_path / "d" / "rollouts" / "rollout_01.jsonl").read_text().startswith('{"header"')
    assert ("download", "fixture_task/rollouts/rollout_01.jsonl", SHA) in fake_hf.calls


def test_download_rejects_paths_outside_ref(fake_hf, tmp_path):
    ref = hf.Ref("argus-benchmark/submissions", "main", "fixture_task")
    with pytest.raises(ValueError):
        hf.download(ref, SHA, tmp_path, ["fixture_task/../../etc/passwd"])
    with pytest.raises(ValueError):
        hf.download(ref, SHA, tmp_path, ["other/rollouts/x.jsonl"])


def test_download_network_error(fake_hf, tmp_path):
    fake_hf.fail = TimeoutError("slow")
    with pytest.raises(hf.HFUnavailable):
        hf.download(hf.Ref("argus-benchmark/submissions", "main", "fixture_task"), SHA, tmp_path, ["fixture_task/rollouts/rollout_01.jsonl"])
