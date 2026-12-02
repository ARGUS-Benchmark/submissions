"""Regression tests for the red-team findings that concern `argus_ci check` and the form/link parsers."""
import csv
import io
import json
import shutil
import time
from types import SimpleNamespace as NS

import pytest

from argus_ci import form, hf, report
from conftest import LINK
from test_cli import details, failed, hf_file, run_check


@pytest.mark.parametrize("text", ["{}", "[]", "null", "0", '""', "[1, 2]", '{"rollout_01.jsonl": "true", "rollout_02.jsonl": 1}', "﻿{not json", "{" * 100000])
def test_bad_labels_are_a_clear_failure_not_a_crash(tmp_path, fake_hf, text):
    hf_file(fake_hf, "labels.json").write_text(text, encoding="utf-8")
    rep, _, _ = run_check(tmp_path)
    assert rep["ok"] is False and failed(rep)[0]["name"] == "labels.json is valid" and "labels.json" in details(rep)
    assert rep["verifier_should_run"] is False


def test_labels_with_bom_are_accepted(tmp_path, fake_hf):
    p = hf_file(fake_hf, "labels.json")
    p.write_text("﻿" + p.read_text(), encoding="utf-8")
    rep, _, _ = run_check(tmp_path)
    assert rep["ok"] is True, rep["checks"]
    assert not (rep["joined_dir"] and open(rep["joined_dir"] + "/labels.json", "rb").read().startswith(b"\xef\xbb\xbf"))   # argus-utils gets it without


def test_ghost_label_keys_fail_even_when_sampled(tmp_path, fake_hf):
    p = hf_file(fake_hf, "labels.json")
    d = json.loads(p.read_text())
    d["ghost.jsonl"] = True
    p.write_text(json.dumps(d))
    fake_hf.extra_sizes = {"fixture_task/rollouts/rollout_01.jsonl": 600, "fixture_task/rollouts/rollout_02.jsonl": 600}
    rep, _, _ = run_check(tmp_path, extra=["--max-bytes", "1000"])
    assert rep["ok"] is False and "ghost.jsonl" in details(rep) and rep["verifier_should_run"] is False


def test_label_missing_for_a_rollout_not_downloaded_still_fails(tmp_path, fake_hf):
    hf_file(fake_hf, "labels.json").write_text(json.dumps({"rollout_01.jsonl": True}))
    fake_hf.extra_sizes = {"fixture_task/rollouts/rollout_01.jsonl": 600, "fixture_task/rollouts/rollout_02.jsonl": 600}
    rep, _, _ = run_check(tmp_path, extra=["--max-bytes", "1000"])
    assert rep["ok"] is False and "rollout_02.jsonl" in details(rep)


def test_sampling_also_triggers_on_file_count(tmp_path, fake_hf):
    rep, md, _ = run_check(tmp_path, extra=["--max-files", "1"])
    assert rep["sampled"] is True and rep["ok"] is True and len(rep["rollouts"]) == 1
    assert list(rep["labels"]) == [rep["rollouts"][0]["file"]]


@pytest.mark.parametrize("tail", [".", ",", ")", ".)", "!", "?", ";", ":", "?!"])
def test_trailing_punctuation_after_the_link_is_ignored(tail):
    url = "https://huggingface.co/datasets/argus-benchmark/submissions/discussions/3"
    assert hf.parse_link(f"see {url}{tail} thanks", "t") == hf.parse_link(url, "t")
    assert hf.parse_link(f"({url}{tail}", "t").revision == "refs/pr/3"


def test_trailing_period_end_to_end(tmp_path, fake_hf):
    assert run_check(tmp_path, Rollouts_on_Hugging_Face=LINK + ".")[0]["ok"] is True


def test_link_folder_must_equal_task_name(tmp_path, fake_hf):
    rep, _, _ = run_check(tmp_path, Rollouts_on_Hugging_Face="https://huggingface.co/datasets/argus-benchmark/submissions/tree/refs%2Fpr%2F3/other_people_task")
    d = details(rep)
    assert rep["ok"] is False and "other_people_task" in d and "fixture_task" in d


def test_csv_formula_injection():
    rows = [{"file": n, "label": True, "calls": 1, "bytes": 1, "viewer_url": "=cmd"} for n in ("=HYPERLINK(x).jsonl", "+1.jsonl", "-1.jsonl", "@x.jsonl", "ok.jsonl")]
    out = list(csv.reader(io.StringIO(report.render_csv(rows))))
    assert [r[0] for r in out[1:]] == ["'=HYPERLINK(x).jsonl", "'+1.jsonl", "'-1.jsonl", "'@x.jsonl", "ok.jsonl"]
    assert out[1][4] == "'=cmd"


@pytest.mark.parametrize("make", [
    lambda: "### " + "# " * 20000 + "x\n",
    lambda: "### Setting\n### " + "# " * 20000 + "x\n",
    lambda: "<!--" * 20000,
    lambda: "### " + " " * 40000 + "x",
    lambda: "### a" + "\t#" * 20000 + "x",
    lambda: "### Notes (" + " (" * 20000,
    lambda: "#" * 40000 + "\n",
    lambda: "### Setting\n" + "<!-- a\n" * 20000,
    lambda: "### Agreement\n" + "- [ ] " * 20000,
    lambda: "- [" * 40000,
])
def test_form_parse_is_linear(make):
    text = make()
    t = time.time()
    form.parse(text)
    form.agreement_ok(text)
    assert time.time() - t < 0.5


def test_form_parse_still_handles_comments_and_headings():
    f = form.parse("## Setting\nkeep <!-- gone\nhidden --> this\n## Notes (Optional)\nn <!-- unterminated\n")
    assert f["Setting"] == "keep  this" and f["Notes"].startswith("n <!-- unterminated")
    assert form.parse("#### no\n## Notes ##\nb\n    ## indented\n")["Notes"] == "b\n    ## indented"


def test_exceptions_on_submitter_data_are_submission_problems(tmp_path, fake_hf, monkeypatch):
    import argus_utils.submission as sub

    def boom(*a, **k):
        raise AttributeError("'int' object has no attribute 'get'")
    monkeypatch.setattr(sub, "check_submission", boom)
    rep, _, _ = run_check(tmp_path)
    assert rep["ok"] is False and "could not be read" in details(rep) and not any(c["name"] == "CI helper" for c in rep["checks"])
    assert rep["verifier_should_run"] is False


def test_traversal_in_hf_listing_is_a_submission_problem(tmp_path, fake_hf, monkeypatch):
    orig = fake_hf.api

    def evil():
        api = orig()
        real = api.list_repo_tree

        class A:
            dataset_info = staticmethod(api.dataset_info)
            model_info = staticmethod(api.model_info)
            get_discussion_details = staticmethod(api.get_discussion_details)

            def list_repo_tree(self, *a, **k):
                yield from real(*a, **k)
                if k.get("recursive"):
                    yield NS(path="fixture_task/rollouts/../../etc/x", size=5)
        return A()
    monkeypatch.setattr(hf, "HfApi", evil)
    rep, _, _ = run_check(tmp_path)
    assert rep["ok"] is False and "refusing to download" in details(rep) and not (tmp_path / "work" / "etc").exists()


def test_hostile_file_names_do_not_break_the_report(tmp_path, fake_hf):
    names = ["@everyone.jsonl", "=HYPERLINK(x).jsonl", "a|b`.jsonl", "<h1>big.jsonl", "[x](https:evil.com).jsonl"]
    d = json.loads(hf_file(fake_hf, "labels.json").read_text())
    for i, n in enumerate(names):
        text = hf_file(fake_hf, "rollouts/rollout_01.jsonl").read_text().replace('"rollout_id": "rollout_01"', f'"rollout_id": "hostile_{i}"', 1)    # every rollout needs its own id
        hf_file(fake_hf, "rollouts/" + n).write_text(text)
        d[n] = True
    hf_file(fake_hf, "labels.json").write_text(json.dumps(d))
    rep, md, out = run_check(tmp_path)
    assert rep["ok"] is True and "@‍" in md and "@everyone" not in md
    assert "'=HYPERLINK(x).jsonl" in (out / "rollouts.csv").read_text()


def test_directory_named_like_a_rollout_does_not_crash(tmp_path, fake_hf):
    d = hf_file(fake_hf, "rollouts/d.jsonl")
    d.mkdir()
    shutil.copy(hf_file(fake_hf, "rollouts/rollout_01.jsonl"), d / "a")
    rep, _, _ = run_check(tmp_path)
    assert isinstance(rep["ok"], bool)


def test_issue_values_with_headings_and_html_do_not_crash_the_check(tmp_path, fake_hf):
    rep, md, _ = run_check(tmp_path, Setting="<!-- x -->\n#### sub\n```\n### not a field\n```\nok", Notes="plain note")
    assert rep["ok"] is True
