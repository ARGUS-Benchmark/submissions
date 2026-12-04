"""Prepare the files of the review pull request: tasks/<name>/ with a README made from the issue form and the code files from Hugging Face.

Only the files next to rollouts/ are downloaded (labels.json, verifier.py, ...). Nothing from rollouts/ or artifacts/, and no submitter code is run."""
import json
import shutil
import sys
from pathlib import Path

from . import CANARY, HF_REPO, cli, form, hf, report

MAX_FILE_BYTES = 5_000_000
MAX_FILES = 50


def _copy_to_github(path):
    """Not a dotfile (.DS_Store), not in __pycache__, and not the submitter's own README.md: the bot writes the README."""
    parts = path.split("/")
    return not parts[-1].startswith(".") and "__pycache__" not in parts and parts[-1] != "README.md"


class ReviewError(Exception):
    pass


class Refusal(ReviewError):
    """Review must not start, for a reason the issue's readers should see: the message becomes a comment on the issue."""


class Skip(Exception):
    """Nothing to do (the issue is closed or already decided): no comment."""


RC_REFUSED, RC_SKIPPED = 3, 4
DECIDED = ("accepted", "rejected")
CHANGED = "The files on Hugging Face changed after the check. Edit the issue (any change) to run the check again."


def issue_state(issue_json):
    """(label names, state) from the GitHub API response for the issue."""
    data = json.loads(issue_json)
    labels = {l.get("name") for l in data.get("labels") or [] if isinstance(l, dict) and isinstance(l.get("name"), str)}
    return labels, data.get("state")


def gate(labels, state, bot_comment):
    """The sha the check ran on, if review may start. Raises Skip (closed or decided issue) or Refusal (with the comment to post)."""
    if state != "open" or labels & set(DECIDED):
        raise Skip()
    if "checks passed" not in labels:
        if "needs judge run" in labels:
            raise Refusal("The verifier of this submission uses an LLM judge and has not been run yet. Review can start after an organizer runs it "
                          "and replaces the label `needs judge run` with `checks passed`. Then add `review` again.")
        raise Refusal("This submission has not passed the check, so the review was not started. Fix what the check reports (edit the issue to run it again), "
                      "then add `review` again.")
    sha = report.recorded_sha(bot_comment)
    if not sha:
        raise Refusal("The check result on this issue does not record which Hugging Face files were checked. Edit the issue (any change) to run the check again.")
    return sha


def render_readme(name, number, sha, fields):
    lines = [f"# {name}", "",
             f"Submitted in issue #{number}. Data: https://huggingface.co/datasets/{HF_REPO}/tree/{sha}/{name}", ""]
    for f in form.FIELDS:
        if f in ("Task name", "License") or not fields.get(f, "").strip():
            continue
        lines += [f"## {f}", "", fields[f].strip(), ""]
    lic = form.license_of(fields)
    lines += ["## License", "", lic if form.is_permissive(lic) else f"{lic} (not one of the permissive licenses: {', '.join(form.PERMISSIVE)})", ""]
    lines += ["The submitter agreed to release the submission under this license and confirmed that the model outputs were generated entirely by the model.", "",
              CANARY, ""]
    return "\n".join(lines)


def review_files(body, number, out_dir, checked_sha=None):
    """-> (name, sha). Raises ReviewError with a message for the maintainers; Refusal if the Hugging Face pull request is not at
    `checked_sha` (the commit the check ran on). The files are those of that commit."""
    fields = form.parse(body)
    miss = form.missing(fields)
    if miss:
        raise ReviewError("The form is not filled in. Missing or empty: " + ", ".join(miss))
    if not form.agreement_ok(fields.get(form.AGREEMENT, "")):
        raise ReviewError("The Agreement boxes are not both ticked.")
    try:
        name, ref, sha, files = cli.resolve_submission(fields)
    except hf.LinkError as e:
        raise ReviewError(str(e)) from e
    except hf.HFUnavailable as e:
        raise ReviewError(str(e)) from e
    if checked_sha is not None and sha != checked_sha:
        raise Refusal(CHANGED)
    names = set(cli._code_files(files, ref.path))
    code = [(p, s) for p, s in files if p in names and _copy_to_github(p)]
    present = {p.rsplit("/", 1)[-1] for p, _ in code}
    absent = [f for f in cli.REQUIRED_FILES if f not in present]
    if absent:
        raise ReviewError("Missing on Hugging Face: " + ", ".join(absent))
    big = [p for p, s in code if s > MAX_FILE_BYTES]
    if big or len(code) > MAX_FILES:
        raise ReviewError(f"Too many or too large code files to copy to GitHub (limit {MAX_FILES} files of {MAX_FILE_BYTES // 1_000_000} MB): "
                          + ", ".join(big[:5] or [str(len(code)) + " files"]) + ". Large files belong in artifacts/ on Hugging Face.")
    out = Path(out_dir)
    dest = out / "tasks" / name
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    try:
        hf.download(ref, sha, dest, [p for p, _ in code])
    except (hf.LinkError, hf.HFUnavailable, ValueError) as e:
        raise ReviewError(str(e)) from e
    root = dest.resolve()
    for p in dest.rglob("*"):                          # paths stay inside the folder, and nothing is a link
        if p.is_symlink() or not p.resolve().is_relative_to(root):
            raise ReviewError(f"Refusing a file outside the task folder: {p.name}")
    (dest / "README.md").write_text(render_readme(name, number, sha, fields), encoding="utf-8")
    (out / "name.txt").write_text(name + "\n")
    (out / "sha.txt").write_text(sha + "\n")
    return name, sha


def cmd_review_files(args):
    body = Path(args.issue_body).read_text(encoding="utf-8", errors="replace")
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        labels, state = issue_state(Path(args.issue_json).read_text(encoding="utf-8", errors="replace"))
        comment = Path(args.bot_comment).read_text(encoding="utf-8", errors="replace") if Path(args.bot_comment).exists() else ""
        checked = gate(labels, state, comment)
        name, sha = review_files(body, args.issue_number, args.out_dir, checked)
    except Skip:
        print("review-files: the issue is closed or already decided: nothing to do")
        return RC_SKIPPED
    except Refusal as e:
        (out / "refusal.md").write_text(str(e) + "\n", encoding="utf-8")
        print(f"review-files: refused: {e}", file=sys.stderr)
        return RC_REFUSED
    except (OSError, ValueError, AttributeError) as e:                    # unreadable issue data
        print(f"review-files: cannot read the issue data: {e}", file=sys.stderr)
        return 1
    except ReviewError as e:
        (out / "failure.md").write_text(report.san(str(e), 500) + "\n", encoding="utf-8")
        print(f"review-files: {e}", file=sys.stderr)
        return 1
    print(f"review-files: tasks/{name} written to {args.out_dir} (Hugging Face commit {sha})")
    return 0
