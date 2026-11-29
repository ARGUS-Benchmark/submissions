"""Parse the submission form (the README of a task)."""
import re

from . import CANARY

OPTIONAL = ["Model organism training", "Notes"]
REQUIRED = ["Task name", "Authors", "Reviewer OpenReview ID", "Model", "Setting", "The misbehavior",
            "Naturalness", "Verification", "Rollouts on Hugging Face"]
_CANON = {n.lower(): n for n in REQUIRED + OPTIONAL}
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HEADING = re.compile(r"^[ \t]{0,3}(#{1,3})(?!#)[ \t]*(.*?)[ \t#]*$")
_OPT = re.compile(r"\(\s*optional\s*\)\s*$", re.I)
_FENCE = re.compile(r"^[ \t]{0,3}(```|~~~)")


def _key(title):
    title = _OPT.sub("", title).strip()
    return _CANON.get(re.sub(r"\s+", " ", title).lower(), title)


def parse(text):
    """heading -> body. HTML comments are removed first, so template placeholders count as empty."""
    text = _COMMENT.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    out, cur, buf, fence = {}, None, [], False

    def close():
        if cur is not None:
            body = "\n".join(buf).strip()
            if not out.get(cur):
                out[cur] = body

    for line in text.split("\n"):
        if _FENCE.match(line):
            fence = not fence
        m = None if fence else _HEADING.match(line)
        if m and len(m.group(1)) >= 2 and m.group(2):
            close()
            cur, buf = _key(m.group(2)), []
        elif m and len(m.group(1)) == 1:
            close()
            cur, buf = None, []
        elif cur is not None:
            buf.append(line)
    close()
    return out


def missing(fields):
    have = {k.lower(): v for k, v in fields.items()}
    return [r for r in REQUIRED if not have.get(r.lower(), "").strip()]


def has_canary(text):
    squash = lambda s: re.sub(r"\s+", " ", s)
    return squash(CANARY) in squash(text)
