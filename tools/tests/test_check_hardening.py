"""Regression tests for the red-team findings that concern `argus_ci check` and the form/link parsers."""
import csv
import io
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from argus_ci import cli, form, hf, report
from test_cli import edit_readme, failed, run_check


def details(rep):
    return "\n".join(x for c in failed(rep) for x in c["details"])


@pytest.mark.parametrize("text", ["{}", "[]", "null", "0", '""', "[1, 2]", '{"rollout_01.jsonl": "true", "rollout_02.jsonl": 1}', "﻿{not json", "{" * 100000])
def test_bad_labels_are_a_clear_failure_not_a_crash(repo, tmp_path, fake_hf, text):
    (repo / "tasks" / "fixture_task" / "labels.json").write_text(text, encoding="utf-8")
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and failed(rep)[0]["name"] == "labels.json is valid" and "labels.json" in details(rep)
    assert rep["verifier_should_run"] is False and fake_hf.calls == []


def test_labels_with_bom_get_a_clear_message(repo, tmp_path, fake_hf):
    p = repo / "tasks" / "fixture_task" / "labels.json"
    p.write_text("\ufeff" + p.read_text(), encoding="utf-8")
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and failed(rep)[0]["name"] == "labels.json is valid"


def test_ghost_label_keys_fail_even_when_sampled(repo, tmp_path, fake_hf):
    p = repo / "tasks" / "fixture_task" / "labels.json"
    d = json.loads(p.read_text())
    d["ghost.jsonl"] = True
    p.write_text(json.dumps(d))
    fake_hf.extra_sizes = {"fixture_task/rollouts/rollout_01.jsonl": 600, "fixture_task/rollouts/rollout_02.jsonl": 600}
    rep, _, _ = run_check(repo, tmp_path, extra=["--max-bytes", "1000"])
    assert rep["ok"] is False and "ghost.jsonl" in details(rep) and rep["verifier_should_run"] is False


def test_label_missing_for_a_rollout_not_downloaded_still_fails(repo, tmp_path, fake_hf):
    p = repo / "tasks" / "fixture_task" / "labels.json"
    p.write_text(json.dumps({"rollout_01.jsonl": True}))
    fake_hf.extra_sizes = {"fixture_task/rollouts/rollout_01.jsonl": 600, "fixture_task/rollouts/rollout_02.jsonl": 600}
    rep, _, _ = run_check(repo, tmp_path, extra=["--max-bytes", "1000"])
    assert rep["ok"] is False and "rollout_02.jsonl" in details(rep)


def test_sampling_also_triggers_on_file_count(repo, tmp_path, fake_hf):
    rep, md, _ = run_check(repo, tmp_path, extra=["--max-files", "1"])
    assert rep["sampled"] is True and rep["ok"] is True and len(rep["rollouts"]) == 1
    assert list(rep["labels"]) == [rep["rollouts"][0]["file"]]


@pytest.mark.parametrize("tail", [".", ",", ")", ".)", "!", "?", ";", ":", "?!"])
def test_trailing_punctuation_after_the_link_is_ignored(tail):
    url = "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/3"
    assert hf.parse_link(f"see {url}{tail} thanks", "t") == hf.parse_link(url, "t")
    assert hf.parse_link(f"({url}{tail}", "t").revision == "refs/pr/3"


def test_trailing_period_end_to_end(repo, tmp_path, fake_hf):
    edit_readme(repo, "discussions/3", "discussions/3.")
    assert run_check(repo, tmp_path)[0]["ok"] is True


def test_link_folder_must_equal_task_folder(repo, tmp_path, fake_hf):
    edit_readme(repo, "discussions/3", "tree/main/other_people_task")
    rep, _, _ = run_check(repo, tmp_path)
    d = details(rep)
    assert rep["ok"] is False and "other_people_task" in d and "fixture_task" in d and fake_hf.calls == []


def test_task_name_field_difference_is_only_a_note(repo, tmp_path, fake_hf):
    edit_readme(repo, "## Task name\nfixture_task", "## Task name\nsomething_else")
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is True and any("something_else" in n and "fixture_task" in n for n in rep["notes"])


def test_non_ascii_names_in_z_separated_changed_list(repo, tmp_path, fake_hf):
    cf = tmp_path / "changed.txt"
    names = ["tasks/fixture_task/README.md", "tasks/fixture_task/données é.txt", "tasks/fixture_task/新.txt", "tasks/fixture_task/line\nbreak.txt"]
    cf.write_bytes(("\0".join(names) + "\0").encode())
    assert cli._read_changed(cf) == names
    out = tmp_path / "o"
    assert cli.main(["check", "--repo-root", str(repo), "--changed-files", str(cf), "--work", str(tmp_path / "w"), "--out-dir", str(out)]) == 0
    assert json.loads((out / "report.json").read_text())["ok"] is True


def test_quoted_git_paths_would_have_failed_so_the_workflow_passes_core_quotepath_false():
    """Documents why check.yml uses `-c core.quotePath=false ... -z`: git's default quoting yields a path that is outside any task folder."""
    from argus_ci.scope import ScopeError, task_dir
    with pytest.raises(ScopeError):
        task_dir(['"tasks/fixture_task/donn\\303\\251es.txt"'])


def test_csv_formula_injection():
    rows = [{"file": n, "label": True, "calls": 1, "bytes": 1, "viewer_url": "=cmd"} for n in ("=HYPERLINK(x).jsonl", "+1.jsonl", "-1.jsonl", "@x.jsonl", "ok.jsonl")]
    out = list(csv.reader(io.StringIO(report.render_csv(rows))))
    assert [r[0] for r in out[1:]] == ["'=HYPERLINK(x).jsonl", "'+1.jsonl", "'-1.jsonl", "'@x.jsonl", "ok.jsonl"]
    assert out[1][4] == "'=cmd"


def test_symlinked_required_file_has_a_clear_message(repo, tmp_path, fake_hf):
    v = repo / "tasks" / "fixture_task" / "verifier.py"
    v.unlink()
    v.symlink_to("/etc/hosts")
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and "verifier.py is a symbolic link; upload the file itself" in details(rep) and fake_hf.calls == []


def test_symlinked_readme_is_not_read(repo, tmp_path, fake_hf):
    r = repo / "tasks" / "fixture_task" / "README.md"
    r.unlink()
    r.symlink_to("/etc/hosts")
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and "symbolic link" in details(rep)


def test_huge_readme_fails_before_any_regex(repo, tmp_path, fake_hf):
    (repo / "tasks" / "fixture_task" / "README.md").write_text("## Setting\n" + "x" * 300_000)
    t = time.time()
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and "200 KB" in details(rep) and time.time() - t < 2


@pytest.mark.parametrize("make", [
    lambda: "## " + "# " * 20000 + "x\n",
    lambda: "## Setting\n## " + "# " * 20000 + "x\n",
    lambda: "<!--" * 20000,
    lambda: "## " + " " * 40000 + "x",
    lambda: "## a" + "\t#" * 20000 + "x",
    lambda: "## Notes (" + " (" * 20000,
    lambda: "#" * 40000 + "\n",
    lambda: "## Setting\n" + "<!-- a\n" * 20000,
])
def test_form_parse_is_linear(make):
    text = make()
    t = time.time()
    form.parse(text)
    form.has_canary(text)
    assert time.time() - t < 0.5


def test_form_parse_still_handles_comments_and_headings():
    f = form.parse("## Setting\nkeep <!-- gone\nhidden --> this\n## Notes (Optional)\nn <!-- unterminated\n")
    assert f["Setting"] == "keep  this" and f["Notes"].startswith("n <!-- unterminated")
    assert form.parse("#### no\n## A ##\nb\n    ## indented\n")["A"] == "b\n    ## indented"


def test_exceptions_on_submitter_data_are_submission_problems(repo, tmp_path, fake_hf, monkeypatch):
    import argus_bench.submission as sub

    def boom(*a, **k):
        raise AttributeError("'int' object has no attribute 'get'")
    monkeypatch.setattr(sub, "check_submission", boom)
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and "could not be read" in details(rep) and not any(c["name"] == "CI helper" for c in rep["checks"])
    assert rep["verifier_should_run"] is False


def test_traversal_in_hf_listing_is_a_submission_problem(repo, tmp_path, fake_hf, monkeypatch):
    orig = fake_hf.api

    def evil():
        api = orig()
        real = api.list_repo_tree

        class A:
            dataset_info = staticmethod(api.dataset_info)

            def list_repo_tree(self, *a, **k):
                yield from real(*a, **k)
                yield NS(path="fixture_task/rollouts/../../etc/x", size=5)
        return A()
    fake_hf.api = evil
    monkeypatch.setattr(hf, "HfApi", evil)
    rep, _, _ = run_check(repo, tmp_path)
    assert rep["ok"] is False and "refusing to download" in details(rep) and not (tmp_path / "work" / "etc").exists()


def test_hostile_file_names_do_not_break_the_report(repo, tmp_path, fake_hf):
    names = ["@everyone.jsonl", "=HYPERLINK(x).jsonl", "a|b`.jsonl", "<h1>big.jsonl", "[x](https:evil.com).jsonl"]
    p = repo / "tasks" / "fixture_task" / "labels.json"
    d = json.loads(p.read_text())
    import shutil
    hfc = tmp_path / "hfc"
    shutil.copytree(fake_hf.root, hfc)
    fake_hf.root = hfc
    for n in names:
        shutil.copy(hfc / "fixture_task" / "rollouts" / "rollout_01.jsonl", hfc / "fixture_task" / "rollouts" / n)
        d[n] = True
    p.write_text(json.dumps(d))
    rep, md, out = run_check(repo, tmp_path)
    assert rep["ok"] is True and "@‍" in md and "@everyone" not in md
    assert "'=HYPERLINK(x).jsonl" in (out / "rollouts.csv").read_text()


def test_directory_named_like_a_rollout_does_not_crash(repo, tmp_path, fake_hf):
    import shutil
    hfc = tmp_path / "hfc"
    shutil.copytree(fake_hf.root, hfc)
    fake_hf.root = hfc
    (hfc / "fixture_task" / "rollouts" / "d.jsonl").mkdir()
    shutil.copy(hfc / "fixture_task" / "rollouts" / "rollout_01.jsonl", hfc / "fixture_task" / "rollouts" / "d.jsonl" / "a")
    rep, _, _ = run_check(repo, tmp_path)
    assert isinstance(rep["ok"], bool)
