"""The license choice: parsing, the note in the comment, the label decision, and that it never changes pass or fail."""
import json

import pytest

from argus_ci import MARKER, finalize, form, report
from conftest import issue_body
from test_cli import run_check
from test_review import run_review

OPTIONS = ["Apache-2.0", "MIT", "CC-BY-4.0", "CC0-1.0", "CC-BY-SA-4.0", "CC-BY-NC-4.0", "CC-BY-NC-SA-4.0", "CC-BY-ND-4.0", "GPL-3.0",
           "Other (say which in the notes)"]
PERMISSIVE = OPTIONS[:4]


def lic(**over):
    return form.license_of(form.parse(issue_body(**over)))


# ---- parsing ----

@pytest.mark.parametrize("option", OPTIONS)
def test_every_option_is_parsed(option):
    assert lic(License=option) == option
    assert form.is_permissive(option) is (option in PERMISSIVE)


def test_options_are_those_of_the_issue_form():
    from pathlib import Path
    import re
    text = (Path(__file__).resolve().parents[2] / ".github" / "ISSUE_TEMPLATE" / "submission.yml").read_text()
    block = text.split("id: license")[1].split("validations:")[0]
    assert re.findall(r"^        - (.+)$", block, flags=re.M) == OPTIONS == form.LICENSES
    assert form.PERMISSIVE == PERMISSIVE


def test_other_is_not_permissive():
    assert lic(License="Other (say which in the notes)") == form.LICENSE_OTHER and not form.is_permissive(form.LICENSE_OTHER)


def test_a_missing_or_empty_field_is_apache():
    assert lic(License=None) == "Apache-2.0"                         # an issue from before the field existed
    assert lic(License="_No response_") == "Apache-2.0"
    assert lic(License="") == "Apache-2.0"
    assert form.license_of({}) == "Apache-2.0"


def test_spelling_variants_and_unknown_values():
    assert lic(License="  mit ") == "MIT" and lic(License="cc-by-4.0") == "CC-BY-4.0"
    assert lic(License="WTFPL") == "WTFPL" and not form.is_permissive("WTFPL")        # only by editing by hand: kept, and flagged


def test_the_license_field_is_never_required():
    assert "License" not in form.REQUIRED and form.missing(form.parse(issue_body(License=None))) == []


def test_agreement_accepts_the_new_and_the_old_wording():
    new = f"- [X] {form.AGREE_LICENSE}\n- [X] {form.AGREE_MODEL}"
    old = f"- [X] {form.AGREE_LICENSE_OLD}\n- [X] {form.AGREE_MODEL}"
    assert form.agreement_ok(new) and form.agreement_ok(old)
    assert not form.agreement_ok(f"- [ ] {form.AGREE_LICENSE}\n- [X] {form.AGREE_MODEL}")
    assert not form.agreement_ok(f"- [X] {form.AGREE_LICENSE_OLD}\n- [ ] {form.AGREE_MODEL}")


def test_the_license_heading_does_not_swallow_other_fields():
    f = form.parse(issue_body(License="MIT", Notes="### License\n\nGPL-3.0 maybe"))
    assert f["License"] == "MIT" and "GPL-3.0 maybe" in f["Notes"]


# ---- the comment ----

def rep(license_name=None, ok=True):
    r = {"task": "t", "ok": ok, "checks": [{"name": "Form is filled in", "ok": ok, "details": []}], "notes": [], "rollouts": []}
    if license_name is not None:
        r["license"] = license_name
    return r


@pytest.mark.parametrize("option", PERMISSIVE)
def test_no_note_for_a_permissive_license(option):
    assert "permissive" not in report.render(rep(option))


def test_no_note_without_a_license_in_the_report():
    assert report.license_note("Apache-2.0") is None and "permissive" not in report.render(rep())


@pytest.mark.parametrize("option", OPTIONS[4:9])
def test_note_for_a_non_permissive_license(option):
    md = report.render(rep(option))
    assert (f"Note: this task is licensed under {option}, which is not one of the permissive licenses "
            "(Apache-2.0, MIT, CC-BY-4.0, CC0-1.0). This does not block the submission; the organizers will note it.") in md
    assert md.index("permissive") < md.index("- **")              # visible: before the check list


def test_note_for_other_points_at_the_notes():
    md = report.render(rep(form.LICENSE_OTHER))
    assert "a license named in the Notes field (Other), which is not one of the permissive licenses" in md


def test_note_is_sanitized():
    md = report.render(rep("<b>@evil</b>`x`"))
    assert "<b>" not in md and "@evil" not in md.replace("@‍", "")


# ---- pass or fail, and the label ----

def fin(tmp_path, report_dict, verdicts=None):
    (tmp_path / "report.json").write_text(json.dumps(report_dict))
    vp = tmp_path / "verdicts.json"
    if verdicts is not None:
        vp.write_text(json.dumps(verdicts))
    return finalize.finalize_full(tmp_path / "report.json", vp)


@pytest.mark.parametrize("llm,label", [(False, "checks passed"), (True, "needs judge run")])
def test_non_permissive_does_not_change_the_result_label(tmp_path, llm, label):
    base = rep("MIT") | {"verifier_uses_llm": llm}
    results = {}
    for name in ("MIT", "CC-BY-NC-4.0", form.LICENSE_OTHER):
        md, state, desc, lab, nonperm = fin(tmp_path, base | {"license": name})
        results[name] = (state, desc, lab, nonperm)
        assert lab == label
    assert results["MIT"][:3] == results["CC-BY-NC-4.0"][:3] == results[form.LICENSE_OTHER][:3]
    assert [results[k][3] for k in results] == [False, True, True]


def test_a_failing_check_still_fails_and_still_carries_the_license(tmp_path):
    md, state, _, label, nonperm = fin(tmp_path, rep("GPL-3.0", ok=False))
    assert (state, label, nonperm) == ("failure", "checks failed", True) and "GPL-3.0" in md and "FAILED" in md


def test_old_report_without_a_license_is_permissive(tmp_path):
    assert fin(tmp_path, rep())[4] is False


def test_an_unreadable_report_sets_no_license_label(tmp_path):
    (tmp_path / "report.json").write_text("{")
    assert finalize.finalize_full(tmp_path / "report.json", tmp_path / "none.json")[4] is False


def test_status_file_has_the_label_decision(tmp_path, fake_hf):
    for name, want in (("Apache-2.0", False), ("CC-BY-NC-4.0", True)):
        d = tmp_path / name
        d.mkdir()
        _, _, out = run_check(d, License=name)
        class A:
            report = str(out / "report.json"); verdicts = str(d / "none.json"); out_md = str(d / "c.md"); out_status = str(d / "s.json")
        assert finalize.cmd_finalize(A) == 0
        assert json.loads((d / "s.json").read_text())["non_permissive"] is want
        assert json.loads((d / "s.json").read_text())["label"] in ("checks passed", "checks failed", "needs judge run")


# ---- end to end through the check ----

@pytest.mark.parametrize("option", OPTIONS)
def test_check_records_the_license_and_the_result_is_the_same(tmp_path, fake_hf, option):
    r, md, _ = run_check(tmp_path, License=option)
    assert r["license"] == option and r["ok"] is True and r["verifier_should_run"] is True
    assert ("permissive" in md) is (option not in PERMISSIVE)


def test_check_of_an_old_issue_without_the_field(tmp_path, fake_hf):
    r, md, _ = run_check(tmp_path, License=None, Agreement=f"- [X] {form.AGREE_LICENSE_OLD}\n- [X] {form.AGREE_MODEL}")
    assert r["license"] == "Apache-2.0" and r["ok"] is True and "permissive" not in md


def test_a_failed_form_gate_still_records_the_license(tmp_path, fake_hf):
    r, md, _ = run_check(tmp_path, License="CC-BY-ND-4.0", Setting="")
    assert r["ok"] is False and r["license"] == "CC-BY-ND-4.0" and "licensed under CC-BY-ND-4.0" in md


# ---- recorded with the task ----

@pytest.mark.parametrize("option,flagged", [("MIT", False), ("CC-BY-NC-4.0", True), (form.LICENSE_OTHER, True)])
def test_readme_and_pr_text_record_the_license(tmp_path, fake_hf, option, flagged):
    rc, out = run_review(tmp_path, License=option, Notes="Custom license: see LICENSE.")
    assert rc == 0
    text = (out / "tasks" / "fixture_task" / "README.md").read_text()
    assert f"## License\n\n{option}" in text and ("not one of the permissive licenses" in text) is flagged
    assert text.index("## Notes") < text.index("## License")


def test_readme_of_an_old_issue_says_apache(tmp_path, fake_hf):
    rc, out = run_review(tmp_path, License=None)
    assert rc == 0 and "## License\n\nApache-2.0\n" in (out / "tasks" / "fixture_task" / "README.md").read_text()
