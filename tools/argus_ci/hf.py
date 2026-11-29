"""Hugging Face side of a submission: parse the link, pin it to a commit, list and download files."""
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlparse

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub import errors as hf_errors

from . import HF_REPO, VIEWER_BASE

BACKOFF = (1, 4, 10)        # seconds to wait before attempts 2 and 3 (the last entry is unused); tests set zeros
EXAMPLE = f"https://huggingface.co/datasets/{HF_REPO}/discussions/<number>"


class LinkError(Exception):
    """The link in the README is wrong: the submitter must fix it."""


class HFUnavailable(Exception):
    """Hugging Face did not answer: our problem, not the submitter's."""


@dataclass(frozen=True)
class Ref:
    repo_id: str
    revision: str
    path: str


def _bad(why):
    return LinkError(f"{why} Paste the link of your Hugging Face pull request into the field \"Rollouts on Hugging Face\", "
                     f"for example {EXAMPLE} (a link to a folder at a revision also works: "
                     f"https://huggingface.co/datasets/{HF_REPO}/tree/<revision>/<task_name>).")


def parse_link(url, task_name):
    m = re.search(r"https?://[^\s<>()\[\]\"']+", url or "")
    if not m:
        raise _bad("No link found.")
    link = m.group(0).rstrip(".,;:!?)")             # punctuation that follows a link in a sentence is not part of it
    u = urlparse(link)
    if (u.hostname or "").lower() not in ("huggingface.co", "www.huggingface.co", "hf.co"):
        raise _bad(f"`{link}` is not a huggingface.co link.")
    segs = [unquote(s) for s in u.path.split("/") if s]
    if len(segs) < 3 or segs[0] != "datasets":
        raise _bad(f"`{link}` is not a link to a Hugging Face dataset.")
    repo_id = f"{segs[1]}/{segs[2]}"
    if repo_id.lower() != HF_REPO.lower():
        raise _bad(f"The link points to the dataset `{repo_id}`, but rollouts must be uploaded to `{HF_REPO}`.")
    rest = segs[3:]
    if not rest:
        return Ref(HF_REPO, "main", task_name)
    kind, rest = rest[0], rest[1:]
    if kind == "discussions":
        if not rest or not rest[0].isdigit():
            raise _bad("The link needs the number of the pull request (.../discussions/<number>).")
        return Ref(HF_REPO, f"refs/pr/{int(rest[0])}", task_name)
    if kind in ("tree", "blob", "resolve"):
        if not rest:
            raise _bad("The link has no revision after /" + kind + "/.")
        if rest[0] == "refs" and len(rest) >= 3 and rest[1] in ("pr", "convert") and rest[2].isdigit():
            rev, rest = "/".join(rest[:3]), rest[3:]
        else:
            rev, rest = rest[0], rest[1:]
        cut = [i for i, s in enumerate(rest) if s in ("rollouts", "artifacts")]
        if cut:
            rest = rest[:cut[0]]
        elif kind != "tree" and rest:
            rest = rest[:-1]                           # a link to one file: use its folder
        return Ref(HF_REPO, rev, "/".join(rest) if rest else task_name)
    raise _bad(f"Cannot use the link `{link}`.")


def _retry(fn, what):
    err = None
    for i in range(3):
        try:
            return fn()
        except hf_errors.EntryNotFoundError:
            raise
        except (hf_errors.RepositoryNotFoundError, hf_errors.RevisionNotFoundError):
            raise
        except hf_errors.HfHubHTTPError as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (401, 403, 404):
                raise
            err = e
        except Exception as e:                         # connection errors, timeouts, server errors
            err = e
        if i < 2:
            time.sleep(BACKOFF[i])
    raise HFUnavailable(f"Hugging Face did not answer while trying to {what} ({type(err).__name__}). "
                        "This is not your fault: the check could not run. A maintainer will re-run it; you can also edit the issue to re-run it.") from err


def resolve(ref):
    try:
        return _retry(lambda: HfApi().dataset_info(ref.repo_id, revision=ref.revision).sha, "read the dataset")
    except (hf_errors.RepositoryNotFoundError, hf_errors.RevisionNotFoundError, hf_errors.HfHubHTTPError) as e:
        raise LinkError(f"Hugging Face has no revision `{ref.revision}` of `{ref.repo_id}` (or it is not public). "
                        f"Check the link, for example {EXAMPLE}.") from e


def list_files(ref, sha):
    """[(repo path, size in bytes)] of every file under ref.path at commit sha."""
    def go():
        return [(f.path, int(f.size or 0)) for f in HfApi().list_repo_tree(ref.repo_id, path_in_repo=ref.path, recursive=True,
                                                                           revision=sha, repo_type="dataset")
                if getattr(f, "size", None) is not None]
    try:
        return _retry(go, "list the files")
    except hf_errors.EntryNotFoundError:
        return []
    except hf_errors.HfHubHTTPError as e:
        raise LinkError(f"Hugging Face refused to list `{ref.path}` at `{sha}`.") from e


def top_folders(ref, sha, limit=10):
    """Best effort, never raises: names of the top-level folders at commit `sha`. For a pull request or a commit, the folders that are
    not on main (those are the submitter's); if there are none, all of them. At most `limit` names."""
    def names(rev):
        return sorted(f.path for f in HfApi().list_repo_tree(ref.repo_id, recursive=False, revision=rev, repo_type="dataset")
                      if getattr(f, "size", None) is None and "/" not in f.path)
    try:
        top = names(sha)
        if ref.revision != "main":
            new = sorted(set(top) - set(names("main")))
            top = new or top
        return top[:limit]
    except Exception:
        return []


def download(ref, sha, dest, files):
    """Download repo paths `files` (each under ref.path) to dest/<path relative to ref.path>, one file at a time."""
    dest = Path(dest)
    base = PurePosixPath(ref.path)
    jobs = []
    for f in files:
        p = PurePosixPath(f)
        if ".." in p.parts or p.is_absolute() or not p.is_relative_to(base):
            raise ValueError(f"refusing to download `{f}`: not inside `{ref.path}`")
        jobs.append((f, dest.joinpath(*p.relative_to(base).parts)))
    for f, target in jobs:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as stage:         # one file at a time, so disk use stays at one extra file
            try:
                got = _retry(lambda: hf_hub_download(ref.repo_id, filename=f, revision=sha, repo_type="dataset", local_dir=stage),
                             f"download `{f}`")
            except (hf_errors.HfHubHTTPError, hf_errors.EntryNotFoundError) as e:
                raise LinkError(f"Hugging Face refused to send `{f}` at `{sha}`.") from e
            shutil.move(got, target)


def viewer_url(sha, path, file):
    """Viewer link for one rollout, pinned to commit `sha`."""
    raw = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{sha}/{quote(path)}/rollouts/{quote(file)}"
    return VIEWER_BASE + "?url=" + quote(raw, safe="")
