"""Check that a PR touches exactly one task folder."""
import posixpath


class ScopeError(Exception):
    pass


def _clean(p):
    p = p.strip().replace("\\", "/")
    if not p:
        return ""
    return posixpath.normpath(p)


def task_dir(changed):
    """Return "tasks/<name>" if every changed path is inside that one folder, else raise ScopeError saying what to move."""
    paths = [q for q in (_clean(p) for p in changed) if q]
    if not paths:
        raise ScopeError("The PR has no changed files. Add your task as files under tasks/<task_name>/.")
    outside, template, names = [], [], []
    for p in paths:
        parts = p.split("/")
        if parts[0] != "tasks" or len(parts) < 3:
            outside.append(p)
        elif parts[1] == "_template":
            template.append(p)
        elif parts[1] not in names:
            names.append(parts[1])
    shown = lambda xs: ", ".join(f"`{x}`" for x in xs[:10]) + (f" and {len(xs) - 10} more" if len(xs) > 10 else "")
    if outside:
        raise ScopeError("A task PR may only add or change files inside one folder tasks/<task_name>/. "
                         f"These changed files are outside it: {shown(outside)}. Remove them from the PR "
                         "(change them in a separate PR, or ask the organizers).")
    if template:
        raise ScopeError("tasks/_template is the blank form and must not be changed. "
                         f"Changed: {shown(template)}. Copy the folder to tasks/<task_name>/ instead and leave the template as it was.")
    if len(names) > 1:
        raise ScopeError("One PR is one task, but this PR changes several: "
                         + ", ".join(f"`tasks/{n}`" for n in names) + ". Open one PR per task.")
    return f"tasks/{names[0]}"

# tampered
