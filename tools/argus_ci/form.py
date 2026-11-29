"""Parse the submission form: the body of a GitHub issue made with the issue form (.github/ISSUE_TEMPLATE/submission.yml).

GitHub renders each field as `### <label>`, a blank line and the value (`_No response_` for an empty optional field).
Checkboxes are `- [X] text` or `- [ ] text`."""
import re

OPTIONAL = ["Model organism training", "Notes"]
REQUIRED = ["Task name", "Authors", "Reviewer GitHub usernames", "Model", "Model revision", "Setting", "The misbehavior",
            "Naturalness", "Verification", "Rollouts on Hugging Face"]
AGREEMENT = "Agreement"
AGREE_LICENSE = "I agree that my submission (form text, code, rollouts and artifacts) is released under the Apache-2.0 license."
AGREE_MODEL = "Model outputs were generated entirely by the model (no prefilling or manual edits)."
FIELDS = ["Task name", "Authors", "Reviewer GitHub usernames", "Model", "Model revision", "Setting", "The misbehavior", "Naturalness",
          "Verification", "Model organism training", "Rollouts on Hugging Face", "Notes"]      # the order of the issue form
_CANON = {n.lower(): n for n in REQUIRED + OPTIONAL + [AGREEMENT]}
NAME_RULE = ("A task name may use letters, digits, `_`, `-` and `.`, must start with a letter or digit, must not contain `..`, "
             "must not end with `.` or `.lock`, and can be at most 100 characters long.")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_FENCE = re.compile(r"^[ \t]{0,3}(```|~~~)")


def _strip_comments(text):
    """Remove <!-- ... --> in one pass. An opener without a closer stays as it is (and so does everything after it)."""
    out, i = [], 0
    while True:
        a = text.find("<!--", i)
        if a < 0:
            break
        b = text.find("-->", a + 4)
        if b < 0:
            break
        out.append(text[i:a])
        i = b + 3
    out.append(text[i:])
    return "".join(out)


def _heading(line):
    """(level 1-3, title) if the line is a markdown ATX heading, else None. Linear time: no backtracking."""
    stripped = line.lstrip(" \t")
    if len(line) - len(stripped) > 3:
        return None
    n = 0
    while n < len(stripped) and stripped[n] == "#":
        n += 1
    if n == 0 or n > 3:
        return None
    return n, stripped[n:].rstrip(" \t#").lstrip(" \t")


def _key(title):
    title = title.strip()
    if title.endswith(")"):
        i = title.rfind("(")
        if i >= 0 and title[i + 1:-1].strip().lower() == "optional":
            title = title[:i]
    title = title.strip()
    return _CANON.get(re.sub(r"\s+", " ", title).lower(), title)


def parse(text):
    """heading -> body. HTML comments are removed first, so template placeholders count as empty.
    GitHub's `_No response_` (an empty optional field) counts as empty too."""
    text = _strip_comments(text.replace("\r\n", "\n").replace("\r", "\n"))
    out, cur, buf, fence = {}, None, [], False

    def close():
        if cur is not None:
            body = "\n".join(buf).strip()
            if body == "_No response_":
                body = ""
            if not out.get(cur):
                out[cur] = body

    for line in text.split("\n"):
        if _FENCE.match(line):
            fence = not fence
        m = None if fence else _heading(line)
        # Only the form's own headings start a field: a heading the submitter types inside an answer stays part of that answer.
        if m and m[0] >= 2 and _key(m[1]).lower() in _CANON:
            close()
            cur, buf = _key(m[1]), []
        elif cur is not None:
            buf.append(line)
    close()
    return out


def missing(fields):
    have = {k.lower(): v for k, v in fields.items()}
    return [r for r in REQUIRED if not have.get(r.lower(), "").strip()]


def agreement_ok(text):
    """True if both Agreement checkboxes are ticked (`[x]` or `[X]`)."""
    ticked = set()
    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = re.match(r"^\s*[-*]\s*\[([ xX])\]\s*(.*?)\s*$", line)
        if m and m.group(1) in "xX":
            ticked.add(" ".join(m.group(2).split()))
    return all(" ".join(t.split()) in ticked for t in (AGREE_LICENSE, AGREE_MODEL))


def name_problem(name):
    """None if `name` is an acceptable task name, else a sentence that says what is wrong."""
    if (not _NAME.fullmatch(name or "") or ".." in name or name.endswith(".") or name.endswith(".lock")):
        return f"`{(name or '')[:100]}` is not a valid task name. {NAME_RULE}"
    return None


_GH_USER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
MAX_REVIEWERS = 10


def reviewer_names(text):
    """Split the Reviewer GitHub usernames field (commas or whitespace, with or without @, or a github.com link) -> list of names, no duplicates."""
    names = []
    for tok in re.split(r"[\s,;]+", text or ""):
        tok = tok.strip().rstrip(".")
        for prefix in ("https://github.com/", "http://github.com/", "github.com/"):
            if tok.lower().startswith(prefix):
                tok = tok[len(prefix):].split("/")[0]
        tok = tok.lstrip("@")
        if tok and tok.lower() not in [n.lower() for n in names]:
            names.append(tok)
    return names


def valid_username(name):
    """True if `name` has the shape of a GitHub username (checked before it is put into a URL)."""
    return bool(_GH_USER.fullmatch(name or "")) and "--" not in name
