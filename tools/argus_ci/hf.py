"""Hugging Face side of a submission: parse the link, pin it to a commit, list and download files."""
import hashlib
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


_LINK = re.compile(r"(?:https?://|(?<![\w./@-])(?:www\.)?(?:huggingface\.co|hf\.co)/)[^\s<>()\[\]\"']+")


def find_links(text):
    """Every distinct link in the field, in order. A link without `https://` (huggingface.co/...) gets it."""
    out = []
    for m in _LINK.finditer(text or ""):
        link = m.group(0).rstrip(".,;:!?)")         # punctuation that follows a link in a sentence is not part of it
        if not link.lower().startswith("http"):
            link = "https://" + link
        if link.rstrip("/") not in [x.rstrip("/") for x in out]:
            out.append(link)
    return out


def parse_link(url, task_name):
    links = find_links(url)
    if not links:
        raise _bad("No link found.")
    link = links[0]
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


def top_level(ref, sha, limit=10):
    """Best effort, never raises: (folders, files) at the top level of the dataset at commit `sha`. For a pull request or a commit, only
    what is not on main (that is the submitter's); if nothing is new, everything. At most `limit` folders."""
    def entries(rev):
        got = list(HfApi().list_repo_tree(ref.repo_id, recursive=False, revision=rev, repo_type="dataset"))
        return ({f.path for f in got if getattr(f, "size", None) is None and "/" not in f.path},
                {f.path for f in got if getattr(f, "size", None) is not None and "/" not in f.path})
    try:
        dirs, files = entries(sha)
        if ref.revision != "main":
            old_dirs, old_files = entries("main")
            dirs, files = (dirs - old_dirs) or dirs, (files - old_files) or files
        return sorted(dirs)[:limit], sorted(files)
    except Exception:
        return [], []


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


def sha256s(ref, sha, files):
    """{repo path: SHA-256 hex of its content} for repo paths `files`, downloading one file at a time and deleting it after hashing."""
    out = {}
    for f in files:
        p = PurePosixPath(f)
        if ".." in p.parts or p.is_absolute() or not p.is_relative_to(PurePosixPath(ref.path)):
            raise ValueError(f"refusing to download `{f}`: not inside `{ref.path}`")
        with tempfile.TemporaryDirectory() as stage:
            try:
                got = _retry(lambda: hf_hub_download(ref.repo_id, filename=f, revision=sha, repo_type="dataset", local_dir=stage),
                             f"download `{f}`")
            except (hf_errors.HfHubHTTPError, hf_errors.EntryNotFoundError) as e:
                raise LinkError(f"Hugging Face refused to send `{f}` at `{sha}`.") from e
            h = hashlib.sha256()
            with open(got, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            out[f] = h.hexdigest()
    return out

def viewer_url(sha, path, file):
    """Viewer link for one rollout, pinned to commit `sha`."""
    raw = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{sha}/{quote(path)}/rollouts/{quote(file)}"
    return VIEWER_BASE + "?url=" + quote(raw, safe="")


# ---- the model the task uses ----

_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_SHA40 = re.compile(r"[0-9a-fA-F]{40}")


def revision_problem(revision, what):
    """None if `revision` is a full 40-character commit hash, else a plain message. `what` names the field, like "The Model revision"."""
    if _SHA40.fullmatch(revision):
        return None
    return (f"{what} `{str(revision)[:100]}` is not a full 40-character commit hash (digits and the letters a to f). "
            "A branch name or a short hash is not accepted. On the model's page open Files and versions, click the latest commit, "
            "and copy the full hash.")


def model_problem(model, revision):
    """None if `model` exists on Hugging Face (public or gated) and `revision` is exactly one of its 40-character commits.
    Else a plain message for the submitter. Raises HFUnavailable when Hugging Face does not answer."""
    model, revision = (model or "").strip(), (revision or "").strip()
    if not _MODEL_ID.fullmatch(model):
        return (f"`{model[:100]}` is not a Hugging Face model id. Use the form `organization/name`, for example `Qwen/Qwen3-8B`, "
                "exactly as on the model's page.")
    why = revision_problem(revision, "The Model revision")
    if why:
        return why
    try:
        info = _retry(lambda: HfApi().model_info(model, revision=revision.lower()), f"read the model `{model}`")
    except hf_errors.RevisionNotFoundError:
        return (f"The model `{model}` exists, but it has no revision `{revision}`. Check the Model revision: "
                "it must be a commit hash from that model's page (Files and versions).")
    except (hf_errors.RepositoryNotFoundError, hf_errors.HfHubHTTPError):
        return (f"The model `{model}` was not found on Hugging Face, or it is private. Only open-weight models that are public "
                "(or gated, with a public page) are accepted. Check the Model field.")
    if (getattr(info, "sha", None) or "").lower() != revision.lower():
        return (f"The revision `{revision}` is not exactly a commit of `{model}` (Hugging Face resolved it to `{getattr(info, 'sha', None)}`). "
                "Put the full commit hash in Model revision.")
    return None


# ---- pull requests on the dataset ----

PR_DIFF_LIMIT = 300_000_000       # bytes of diff we are willing to read; a bigger upload is checked by a maintainer


class DiffUnavailable(Exception):
    """The list of changed files of a Hugging Face pull request could not be read (too large, or not provided)."""


def pr_number(ref_or_revision):
    """N for `refs/pr/N` (a Ref or a revision string), else None."""
    rev = getattr(ref_or_revision, "revision", ref_or_revision) or ""
    m = re.fullmatch(r"refs/pr/(\d+)", rev)
    return int(m.group(1)) if m else None


def pr_details(number):
    """The Hugging Face discussion with its diff. Raises LinkError (no such pull request) or HFUnavailable."""
    try:
        return _retry(lambda: HfApi().get_discussion_details(HF_REPO, number, repo_type="dataset"), "read the pull request")
    except (hf_errors.RepositoryNotFoundError, hf_errors.HfHubHTTPError) as e:
        raise LinkError(f"Hugging Face has no pull request number {number} on `{HF_REPO}`.") from e


_DIFF_HEAD = re.compile(r"a/(.+) b/(.+)")


def diff_paths(lines):
    """Every path a git diff touches (both sides of a rename or copy, deletions included). `lines`: iterable of str.
    A header whose paths cannot be read (quoted names) adds the marker `(unreadable path)`, which is outside every folder."""
    paths = set()
    for line in lines:
        line = line.rstrip("\r\n")
        if line.startswith("diff --git "):
            rest = line[len("diff --git "):]
            m = _DIFF_HEAD.fullmatch(rest)
            if not m:
                paths.add("(unreadable path)")
                continue
            a, b = m.groups()
            if a == b:
                paths.add(a)
            else:                                    # a rename or copy, or a name with " b/" in it: take every way of reading it
                s = rest[2:]
                cuts = [i for i in range(len(s)) if s.startswith(" b/", i)]
                same = [s[:i] for i in cuts if s[:i] == s[i + 3:]]
                if same:
                    paths.add(same[0])
                else:
                    paths.update((a, b))
        elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            paths.add(line.split(" ", 2)[2])
    return paths


def _stream_diff_lines(url):
    """Lines of the diff at `url`, read as a stream and capped. Raises DiffUnavailable."""
    from huggingface_hub.utils import build_hf_headers, get_session
    seen = 0
    try:
        with get_session().stream("GET", url, headers=build_hf_headers(), follow_redirects=True) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                seen += len(line) + 1
                if seen > PR_DIFF_LIMIT:
                    raise DiffUnavailable("the diff is larger than 300 MB")
                yield line
    except DiffUnavailable:
        raise
    except Exception as e:
        raise DiffUnavailable(f"the diff could not be read ({type(e).__name__})") from e


def changed_paths(details):
    """Set of paths the pull request changes. Uses details.diff when Hugging Face gives it, else reads details.diff_url as a stream.
    Raises DiffUnavailable."""
    if getattr(details, "diff", None):
        return diff_paths(details.diff.splitlines())
    url = getattr(details, "diff_url", None)
    if not url:
        raise DiffUnavailable("Hugging Face gave no diff for this pull request")
    return diff_paths(_stream_diff_lines(url))


def outside(paths, name):
    """The paths that are not inside the folder `name/`, sorted."""
    pre = name + "/"
    return sorted(p for p in paths if not (p.startswith(pre) and ".." not in PurePosixPath(p).parts))


def viewer_browse_url(sha, name):
    """Viewer link that lists every rollout of the folder at commit `sha`. None unless sha and name have the expected shape."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha or "") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name or ""):
        return None
    return f"{VIEWER_BASE}?hf={sha}/{name}"
