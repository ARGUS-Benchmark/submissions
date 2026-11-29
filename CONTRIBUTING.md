# Maintainer guide

How to run the review of a task submission. Submitters should read [README.md](README.md) instead.

## Labels

Only these four are used:

- `task submission`: CI is green and the task is in review.
- `changes requested`: reviewers or organizers asked for changes.
- `accepted`: the organizers accepted the task.
- `rejected`: the organizers rejected it.

## Assign reviewers

When CI is green, add the label `task submission`. Then write one comment that @-mentions two people, for example
"Reviewers: @alice and @bob. Please post your review using REVIEW_TEMPLATE.md." Reviewers can be organizers, volunteers, or authors named in
the "Reviewer GitHub username" field of other submissions. Reviews are public and not anonymous.

## How CI is trusted

- `check.yml` runs on the pull request (read-only token, no secrets). Its `check` job never runs submitted code. Its `verify` job runs `verifier.py` and does not check out
  the repository, never sees `labels.json`, and its output (`argus-verdicts`) is treated as untrusted data.
- `comment.yml` runs the base branch's code with the write token, never checks out or runs the pull request, and is the only thing that writes the comment and the commit status
  `ARGUS submission check`. Its `finalize` step lists the pull request's files through the GitHub API (`pulls/N/files`, with the old name of renamed files).
  If the pull request touches anything outside one `tasks/<name>/` folder (in particular `.github/` or `tools/`), the artifacts are ignored and the comment only says a maintainer must review.
  Every string from a submission goes through one sanitizer before it is written into the comment.
- The commit status, not the result of the `check` workflow, is the authority. Require it in branch protection if you want CI to gate merging.
- `.github/CODEOWNERS` makes `.github/` and `tools/` the maintainers' files. For this to bind, branch protection on the default branch must require review from code owners (a repository setting, off by default).
- The `verify` job installs `argus-ci` from the default branch (`pip install git+...@main#subdirectory=tools`), so a change to `tools/` takes effect for verification only once merged.

## Re-run CI

CI reads the Hugging Face data at one commit and does not see later changes. After a submitter changes the data on Hugging Face, open the Actions tab,
open the latest run for the pull request, and click "Re-run all jobs". A new push to the pull request also works.

## Run an LLM verifier locally

CI does not run verifiers that call an LLM. To run one yourself, join the two halves of the submission (GitHub files and Hugging Face data) into one folder:

```
pip install ./tools
python -m argus_ci fetch --task-dir tasks/<name> --dest /tmp/joined
pip install argus-bench -r /tmp/joined/verifier-requirements.txt
argus-bench check-submission /tmp/joined --run --llm-base-url <url of an OpenAI-compatible server>
```

Only run submitted code on a machine you can afford to lose. Paste the result as a comment on the pull request.

## Merge

1. Read the last green CI comment and note the commit it shows for the Hugging Face data. Check that it is the commit the reviewers saw.
2. Merge the Hugging Face pull request.
3. In the GitHub pull request, set the README link "Rollouts on Hugging Face" to that commit.
4. Add the label `accepted` and merge the GitHub pull request.

For a rejected task, add `rejected`, say why in a comment, and close the pull request. Close the Hugging Face pull request too.
