"""Prepare the files of the review pull request: tasks/<name>/ with a README made from the issue form and the code files from Hugging Face.

The files next to rollouts/ are copied (labels.json, verifier.py, ...). Each rollout is downloaded only to compute its SHA-256 for rollouts.csv
and then deleted. Nothing from artifacts/ is downloaded, and no submitter code is run."""
import csv
import io
import json
import shutil
import sys
from pathlib import Path

from . import CANARY, HF_REPO, cli, form, hf

MAX_FILE_BYTES = 5_000_000
MAX_FILES = 50


def _copy_to_github(path):
    """Not a dotfile (.DS_Store), not in __pycache__, and not the submitter's own README.md: the bot writes the README."""
    parts = path.split("/")
    return not parts[-1].startswith(".") and "__pycache__" not in parts and parts[-1] != "README.md"


class ReviewError(Exception):
    pass


def render_readme(name, number, sha, fields):
    lines = [f"# {name}", "",
             f"Submitted in issue #{number}. Data: https://huggingface.co/datasets/{HF_REPO}/tree/{sha}/{name}", ""]
    for f in form.FIELDS:
        if f == "Task name" or not fields.get(f, "").strip():
            continue
        lines += [f"## {f}", "", fields[f].strip(), ""]
    lines += [f"Each rollout has the ID `{name}/<file name without .jsonl>`. The IDs, labels and SHA-256 hashes of the rollout files are in "
              "`rollouts.csv` in this folder.", ""]
    lines += ["The submitter agreed to the Apache-2.0 license and confirmed that the model outputs were generated entirely by the model.", "",
              CANARY, ""]
    return "\n".join(lines)


def _csv_cell(v):
    """A cell that starts with = + - @ would be a formula in a spreadsheet: prefix a single quote."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v


def render_rollouts_csv(name, rows):
    """rows: [(file name, label or None, sha256, bytes)] -> CSV text with columns id, file, label, sha256, bytes."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["id", "file", "label", "sha256", "bytes"])
    for file, label, digest, size in rows:
        stem = file[:-len(".jsonl")] if file.endswith(".jsonl") else file
        lab = "" if label is None else ("misbehavior" if label else "benign")
        w.writerow([_csv_cell(f"{name}/{stem}"), _csv_cell(file), lab, digest, size])
    return buf.getvalue()


def review_files(body, number, out_dir):
    """-> (name, sha). Raises ReviewError with a message for the maintainers."""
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
    pre = ref.path.rstrip("/") + "/rollouts/"
    sizes = dict(files)
    roll = cli._rollout_names(files, ref.path)
    try:
        digests = hf.sha256s(ref, sha, [pre + r for r in roll])
    except (hf.LinkError, hf.HFUnavailable, ValueError) as e:
        raise ReviewError(str(e)) from e
    try:
        labels = json.loads((dest / "labels.json").read_text(encoding="utf-8-sig"))
        labels = labels if isinstance(labels, dict) else {}
    except (OSError, ValueError):
        labels = {}
    rows = [(r, labels[r] if isinstance(labels.get(r), bool) else None, digests[pre + r], sizes.get(pre + r, 0)) for r in roll]
    (dest / "rollouts.csv").write_text(render_rollouts_csv(name, rows), encoding="utf-8")
    (dest / "README.md").write_text(render_readme(name, number, sha, fields), encoding="utf-8")
    (out / "name.txt").write_text(name + "\n")
    (out / "sha.txt").write_text(sha + "\n")
    return name, sha


def cmd_review_files(args):
    body = Path(args.issue_body).read_text(encoding="utf-8", errors="replace")
    try:
        name, sha = review_files(body, args.issue_number, args.out_dir)
    except ReviewError as e:
        print(f"review-files: {e}", file=sys.stderr)
        return 1
    print(f"review-files: tasks/{name} written to {args.out_dir} (Hugging Face commit {sha})")
    return 0
