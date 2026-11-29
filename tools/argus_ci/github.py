"""GitHub side of the checks: does a username exist? Read-only, public data. Tests replace `user_exists`."""
import json
import os
import urllib.error
import urllib.request

from . import form


DISPLAY_NAMES = {}      # lower-case username -> the name on the profile, filled by user_exists


def user_exists(name, token=None):
    """True if `name` is a GitHub user, False if it is not (or is an organization), None if GitHub could not be asked (network, rate limit)."""
    if not form.valid_username(name):
        return False
    token = token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "argus-submissions-ci"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"https://api.github.com/users/{name}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read(1_000_000))
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except Exception:                                  # network, timeout, bad JSON
        return None
    if isinstance(data, dict) and data.get("type") == "User":
        if isinstance(data.get("name"), str) and data["name"].strip():
            DISPLAY_NAMES[name.lower()] = " ".join(data["name"].split())[:80]
        return True
    return False


def check_reviewers(names, exists=None):
    """-> (missing names, unknown names). `unknown` = GitHub could not be asked about them. `exists` defaults to user_exists."""
    exists = exists or user_exists
    missing, unknown = [], []
    for n in names:
        ok = exists(n) if form.valid_username(n) else False
        if ok is False:
            missing.append(n)
        elif ok is None:
            unknown.append(n)
    return missing, unknown
