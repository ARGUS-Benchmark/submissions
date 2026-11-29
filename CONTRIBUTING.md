# Maintainer guide

How to run the review of a task submission. Submitters should read [README.md](README.md) instead.

A submission is a folder on Hugging Face (a Hugging Face pull request) plus a GitHub issue made with the form "ARGUS task submission".
CI comments on the issue. When an organizer adds the label `review`, a bot opens a pull request that adds the task to `tasks/`, and the review happens there.

## One-time repository setup

- Settings > Actions > General > Workflow permissions: turn on "Allow GitHub Actions to create and approve pull requests". Without it the bot cannot open review pull requests.
- Create these labels (workflows add labels that do not exist only if you create them first): `submission`, `checks passed`, `checks failed`, `review`.
  The issue form adds `submission` to every new issue. CI only runs on open issues that have it.
- Optional: in branch protection for `main`, require the status `ARGUS submission check`, so a task cannot be merged while its checks fail.
  The bot sets this status on its pull request from the latest check on the issue.

## Labels

- `submission`: added by the form. CI runs only for issues with this label.
- `checks passed` / `checks failed`: set by CI after each run. Only one of them is on the issue at a time.
- `review`: you add it when the checks pass and the task goes to review. It starts the bot.
- `task submission`: no longer used. You can delete it.

## Re-run CI

CI reads the Hugging Face data at one commit and does not see later changes. It runs when the issue is opened, edited or reopened.
To run it again, edit the issue (any change, for example adding a space), or open Actions > submission > Run workflow and enter the issue number.

## Assign reviewers

Add the label `review`. The bot opens the pull request `task/<task_name>` (watch Actions > review-pr if it does not appear).
Then write one comment in that pull request that @-mentions two people, for example
"Reviewers: @alice and @bob. Please post your review using REVIEW_TEMPLATE.md." Reviewers can be organizers, volunteers, or authors named in
the "Reviewer GitHub username" field of other submissions. Reviews are public and not anonymous. Reviewers can comment on the lines of `verifier.py`, `labels.json` and the README.

The branch `task/<task_name>` is rewritten from the issue every time the issue is edited. Do not push to it. If a fix is needed, ask the submitter to edit the issue,
or edit the issue yourself.

## Run an LLM verifier

CI does not run verifiers that call an LLM. To run one yourself:

```
pip install ./tools
python -m argus_ci fetch --link https://huggingface.co/datasets/argus-benchmark/submissions/discussions/12 --task <task_name> --dest /tmp/joined
pip install argus-bench -r /tmp/joined/verifier-requirements.txt
argus-bench check-submission /tmp/joined --run --llm-base-url <url of an OpenAI-compatible server>
```

`fetch` downloads the whole folder (all rollouts and artifacts, no sampling). `verifier_config.json` in the folder names the model and its revision.
Serve that model with vLLM, for example:

```
vllm serve <model from verifier_config.json> --revision <revision from verifier_config.json> --port 8000
```

and use `--llm-base-url http://localhost:8000/v1`. Only run submitted code on a machine you can afford to lose.
Post the result as a comment on the issue.

## How CI is trusted

- `submission.yml` runs the default branch's code. The `check` job (read-only token) reads the issue body and the Hugging Face folder. It never runs submitted code.
  The `verify` job runs `verifier.py`: it has no token (`permissions: {}`), does not check out the repository, never sees `labels.json`, and its output (`argus-verdicts`) is treated as untrusted data.
  The `report` job has the write token and only reads data: `finalize` validates the report, merges the verdicts, and every string from a submission goes through one sanitizer before it is written into the comment.
- Values from the issue (the task name, the body) reach shell scripts only through environment variables. The task name must match a strict pattern before it is used in a branch name or a path.
- `review-pr.yml` checks out `main`, copies the form text and a few small files from Hugging Face into a new branch, and pushes it. It never runs submitted code.
  `.github/CODEOWNERS` makes `.github/` and `tools/` the maintainers' files. For this to bind, branch protection on the default branch must require review from code owners (a repository setting, off by default).
- The `verify` job installs `argus-ci` from the default branch (`pip install git+...@main#subdirectory=tools`), so a change to `tools/` takes effect for verification only once merged.

## Merge

1. Read the last CI comment on the issue and note the commit it shows for the Hugging Face data. Check that it is the commit the reviewers saw (the bot pull request's README links to it).
2. Merge the Hugging Face pull request.
3. Merge the bot's pull request `task/<task_name>`. Its text says "Closes #N", so the issue closes with it.

## Reject

Say why in a comment on the issue. Close the Hugging Face pull request, the bot's pull request (if there is one) and the issue.
