"""decide: what happens on Hugging Face when a maintainer merges or closes the review pull request on GitHub.

Merged -> check the Hugging Face pull request once more (it must still be at the commit the review pull request was made from, which is
the commit the check ran on), then merge it. Closed without merge -> close the Hugging Face pull request.
Runs in decide.yml with the Hugging Face token. It reads the issue body, the review pull request body and tasks/<name>/README.md from main
as data, and never runs submitted code. Anything that does not check out is reported in a comment and the exit code is 1: nothing is merged on a doubt."""
import re
import sys
from pathlib import Path

from . import HF_REPO, form, hf, report

PIN = re.compile(r"Submitted in issue #(\d+)\. Data: https://huggingface\.co/datasets/" + re.escape(HF_REPO) + r"/tree/([0-9a-f]{40})/(\S+)")
CLOSES = re.compile(r"(?im)^\s*Closes #(\d+)\s*$")
HF_BASE = f"https://huggingface.co/datasets/{HF_REPO}"
ACCEPTED, REJECTED, PROBLEM = "accepted", "rejected", "problem"


class Problem(Exception):
    """Something does not check out. The message is for the maintainers and says what to do."""


def _code(s, n=150):
    """`s` as an inline code span: whitespace and control characters collapsed, no backticks, capped. Safe to put in a comment (no mentions, no markup)."""
    s = "".join(" " if (c.isspace() or ord(c) < 32 or ord(c) == 127) else c for c in str(s)).replace("`", "'")
    s = " ".join(s.split())
    return "`" + (s[:n] + " ..." if len(s) > n else s) + "`"


def read_pin(readme):
    """(issue number, sha, name) from the README line `Submitted in issue #N. Data: ...tree/<sha>/<name>`, or None."""
    m = PIN.search(readme or "")
    return (int(m.group(1)), m.group(2), m.group(3)) if m else None


def find_issue(pr_body, readme=None):
    """The issue number. Merged case: from the README on main (and it must agree with `Closes #N` in the pull request, if that is there).
    Closed case (readme None): from `Closes #N` in the pull request body. Raises Problem."""
    found = CLOSES.findall(pr_body or "")
    closes = {int(found[-1])} if found else set()      # the bot writes its own line last; the form text above it may contain anything
    if readme is not None:
        pin = read_pin(readme)
        if not pin:
            raise Problem("The README of the task on main has no line `Submitted in issue #N. Data: ...`, so the issue could not be found.")
        if closes and pin[0] not in closes:
            raise Problem(f"The README says the task was submitted in issue #{pin[0]}, but the pull request says it closes "
                          + ", ".join(f"#{n}" for n in sorted(closes)) + ".")
        return pin[0]
    if not closes:
        raise Problem("The pull request body has no line `Closes #N`, so the issue could not be found.")
    return closes.pop()


def _links(repo, pr, name):
    return f"https://github.com/{repo}/pull/{pr}", f"{HF_BASE}/tree/main/{name}"


def _hf_pr_of(issue_fields, name):
    """The Hugging Face pull request number in the issue's link. Raises Problem if the issue does not point at one."""
    if issue_fields.get("Task name", "").strip() != name:
        raise Problem(f"The Task name in the issue is {_code(issue_fields.get('Task name', ''), 100)}, not `{name}`.")
    try:
        ref = hf.parse_link(issue_fields.get("Rollouts on Hugging Face", ""), name)
    except hf.LinkError:
        raise Problem("The link in \"Rollouts on Hugging Face\" is not a Hugging Face pull request link.") from None
    n = hf.pr_number(ref)
    if n is None:
        raise Problem("The link in \"Rollouts on Hugging Face\" is not a Hugging Face pull request "
                      "(.../discussions/N), so there is nothing to merge automatically.")
    return n


def accept(name, hf_pr, pin_sha, repo, pr):
    """Verify the Hugging Face pull request, then merge it. -> comment text. Raises Problem with the reason."""
    gh_link, data = _links(repo, pr, name)
    try:
        details = hf.pr_details(hf_pr)
    except (hf.LinkError, hf.HFUnavailable) as e:
        raise Problem(f"The Hugging Face pull request #{hf_pr} could not be read: {e}") from e
    if not getattr(details, "is_pull_request", True):
        raise Problem(f"Hugging Face discussion #{hf_pr} is not a pull request.")
    status = getattr(details, "status", None)
    if status not in ("open", "draft"):          # an upload with --create-pr (or from Python) starts as a draft: that is fine
        raise Problem(f"The Hugging Face pull request #{hf_pr} is already {status}, so it was not merged here. "
                      f"Look at {HF_BASE}/discussions/{hf_pr}: if its files are already on main, there is nothing to do; otherwise ask the submitter to upload again.")
    if getattr(details, "conflicting_files", None):
        raise Problem(f"The Hugging Face pull request #{hf_pr} has merge conflicts ({', '.join(_code(f, 100) for f in details.conflicting_files[:5])}). "
                      "Ask the submitter to upload again, or resolve it on Hugging Face by hand.")
    try:
        head = hf.resolve(hf.Ref(HF_REPO, f"refs/pr/{hf_pr}", name))
    except (hf.LinkError, hf.HFUnavailable) as e:
        raise Problem(f"The head of Hugging Face pull request #{hf_pr} could not be read: {e}") from e
    if head != pin_sha:
        raise Problem(f"The Hugging Face pull request #{hf_pr} changed after the commit that was checked and reviewed (reviewed `{pin_sha}`, now `{head}`), "
                      "so it was not merged. Ask the submitter to edit the issue so it is checked again and review again, or merge it by hand after looking at what changed.")
    try:
        paths = hf.changed_paths(details)
    except hf.DiffUnavailable as e:
        raise Problem(f"The files that the Hugging Face pull request #{hf_pr} changes could not be listed ({e}), so it was not merged. "
                      f"Check that it only touches `{name}/`, then merge it by hand: {HF_BASE}/discussions/{hf_pr}") from e
    bad = hf.outside(paths, name)
    if bad:
        raise Problem(f"The Hugging Face pull request #{hf_pr} changes files outside `{name}/`: "
                      + ", ".join(_code(p) for p in bad[:10]) + (f" and {len(bad) - 10} more" if len(bad) > 10 else "")
                      + ". It was not merged. Ask the submitter to upload again with only the task folder.")
    try:
        if status == "draft":
            hf.HfApi().change_discussion_status(HF_REPO, hf_pr, "open", repo_type="dataset")
        hf.HfApi().merge_pull_request(HF_REPO, hf_pr, repo_type="dataset", comment=f"Accepted: {gh_link}")
    except Exception as e:
        raise Problem(f"Merging the Hugging Face pull request #{hf_pr} failed ({type(e).__name__}: {report.san(str(e), 200)}). "
                      f"Merge it by hand at {HF_BASE}/discussions/{hf_pr} (the GitHub pull request is already merged).") from e
    return (f"Accepted. The review pull request {gh_link} was merged and the Hugging Face pull request "
            f"{HF_BASE}/discussions/{hf_pr} was merged after checking it. The data is on Hugging Face: {data}")


def reject(name, hf_pr, repo, pr):
    """Close the Hugging Face pull request if it is open or a draft. -> comment text. Raises Problem if it could not be closed."""
    gh_link, _ = _links(repo, pr, name)
    base = f"The review pull request {gh_link} was closed without merging, so the task was not accepted."
    if hf_pr is None:
        return base + " The issue does not link a Hugging Face pull request, so nothing was closed on Hugging Face. The issue is closed as rejected."
    try:
        details = hf.pr_details(hf_pr)
        status = getattr(details, "status", None)
        if status in ("open", "draft"):
            hf.HfApi().change_discussion_status(HF_REPO, hf_pr, "closed", repo_type="dataset", comment=f"Not accepted: {gh_link}")
            done = f"The Hugging Face upload {HF_BASE}/discussions/{hf_pr} was closed."
        else:
            done = f"The Hugging Face pull request {HF_BASE}/discussions/{hf_pr} was already {status}, so it was left as it is."
    except Exception as e:
        raise Problem(f"The review pull request was closed without merging, but the Hugging Face pull request #{hf_pr} could not be closed "
                      f"({type(e).__name__}: {report.san(str(e), 200)}). Close it by hand: {HF_BASE}/discussions/{hf_pr}") from e
    return base + " " + done + " The issue is closed as rejected."


def decide(merged, name, issue, pr, issue_body, readme, repo):
    """-> (outcome, comment text). Never raises Problem: it becomes outcome PROBLEM."""
    hf_pr = None
    try:
        why = form.name_problem(name)
        if why:
            raise Problem(why)
        fields = form.parse(issue_body or "")
        if merged:
            pin = read_pin(readme)
            if not pin or pin[0] != issue or pin[2] != name:
                raise Problem(f"The README of `tasks/{name}` on main does not say it was submitted in issue #{issue} with the data in the folder `{name}`.")
            hf_pr = _hf_pr_of(fields, name)
            text = accept(name, hf_pr, pin[1], repo, pr)
            return ACCEPTED, text
        try:
            hf_pr = _hf_pr_of(fields, name)
        except Problem:
            hf_pr = None
        return REJECTED, reject(name, hf_pr, repo, pr)
    except Problem as e:
        what = "Accepting" if merged else "Closing"
        who = "the Hugging Face upload was not merged" if merged else "the Hugging Face upload may still be open"
        return PROBLEM, (f"{what} task `{name}` needs a maintainer: {who}.\n\n{e}\n\n"
                         f"The review pull request is https://github.com/{repo}/pull/{pr}. This message is from the `decide` workflow, whose run is marked as failed.")


def cmd_decide(args):
    name, repo = args.task, args.repo
    if not re.fullmatch(r"[0-9]+", str(args.issue)) or not re.fullmatch(r"[0-9]+", str(args.pr)):
        print("decide: --issue and --pr must be digits", file=sys.stderr)
        return 2
    issue, pr = int(args.issue), int(args.pr)
    body = Path(args.issue_body).read_text(encoding="utf-8", errors="replace")
    readme = None
    if args.merged == "true" and args.readme and Path(args.readme).exists():
        readme = Path(args.readme).read_text(encoding="utf-8", errors="replace")
    outcome, text = decide(args.merged == "true", name, issue, pr, body, readme, repo)
    Path(args.out).write_text(text + "\n", encoding="utf-8")
    if args.out_outcome:
        Path(args.out_outcome).write_text(outcome + "\n")
    print(f"decide: {outcome}: {text.splitlines()[0][:200]}")
    return 1 if outcome == PROBLEM else 0


def cmd_issue_number(args):
    """Print the issue number, for the workflow. Merged: --readme given (tasks/<name>/README.md on main); closed: only --pr-body."""
    body = Path(args.pr_body).read_text(encoding="utf-8", errors="replace") if args.pr_body else ""
    readme = None
    if args.readme:
        p = Path(args.readme)
        readme = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    try:
        print(find_issue(body, readme))
    except Problem as e:
        print(f"issue-number: {e}", file=sys.stderr)
        return 1
    return 0
