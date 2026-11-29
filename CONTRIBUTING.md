# Maintainer guide

How to run the review of a task submission. Submitters should read [README.md](README.md) instead.

A submission is a folder on Hugging Face (a Hugging Face pull request) plus a GitHub issue made with the form "ARGUS task submission".
CI comments on the issue. When an organizer adds the label `review`, a bot opens a pull request that adds the task to `tasks/`, and the review happens there.
You only ever act on GitHub: add `review`, @-mention two reviewers on the bot's pull request, merge it to accept, close it to reject.
The workflow `decide.yml` then merges or closes the Hugging Face pull request for you.

## One-time repository setup

- Settings > Actions > General > Workflow permissions: turn on "Allow GitHub Actions to create and approve pull requests". Without it the bot cannot open review pull requests.
- Create these labels first, because the workflows can only add labels that exist: `submission`, `checks passed`, `checks failed`, `review`.
  The issue form adds `submission` to every new issue. CI only runs on open issues that have it.
- Add the repository secret `HF_TOKEN` (see "The `HF_TOKEN` secret" below). Without it, merging a review pull request does not merge the Hugging Face pull request, and the `decide` run turns red.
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
the "Reviewer GitHub usernames" field of other submissions (CI checks that those users exist). Reviews are public and not anonymous. Reviewers can comment on the lines of `verifier.py`, `labels.json` and the README.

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
- `decide.yml` runs on `pull_request_target` (it has a write token and the secret `HF_TOKEN`), so it only ever checks out `main`. It reads the pull request body, the issue body and the README as text.
  It acts only for pull requests whose branch is `task/*` in this repository (not from a fork), and it merges the Hugging Face pull request only after the checks listed under Accept.
- The `verify` job installs `argus-ci` from the default branch (`pip install git+...@main#subdirectory=tools`), so a change to `tools/` takes effect for verification only once merged.

## Accept

Merge the bot's pull request `task/<task_name>`. That is all. Before you merge, read the last CI comment on the issue and check that the commit it shows for the Hugging Face data is the commit the reviewers saw
(the README of the bot's pull request links to it). Its text says "Closes #N", so the issue closes with it.

When the merge is done, the workflow `decide` runs (Actions > decide). It takes the pinned commit from `tasks/<task_name>/README.md` on `main` and the Hugging Face pull request from the link in the issue, and checks on Hugging Face that

- the pull request is still open (a draft is opened first, then merged),
- its head is still the pinned commit (the one CI checked and the reviewers saw),
- it has no merge conflicts, and
- it only changes files under `<task_name>/` (additions, deletions and renames are all looked at).

If all is well it merges the Hugging Face pull request ("Accepted: <link to the GitHub pull request>") and comments on the issue with a link to the data on Hugging Face.
If not, it merges nothing, comments on the pull request and on the issue what is wrong, and the run turns red.

### When `decide` reports a problem

The GitHub pull request is already merged at that point. Read the comment, then do one of these:

- The Hugging Face pull request changed after it was checked: look at what changed on Hugging Face. If it is fine, merge it there by hand. Otherwise ask the submitter to edit the issue (this runs CI again and updates the review pull request), and revert the merge on GitHub if the task should not be accepted yet.
- It changes files outside the task folder: do not merge. Ask the submitter to upload again with only the folder, and revert the GitHub merge.
- It is already merged or closed on Hugging Face: look at its page. If the files are on `main`, there is nothing to do.
- It could not be read, or merging failed (Hugging Face was down, the token is wrong or expired): fix the cause (see the secret below), then merge the Hugging Face pull request by hand, or run the workflow again (Actions > decide > the failed run > Re-run all jobs).
- The issue could not be found: the README on `main` (or the `Closes #N` line of the pull request) is wrong. Merge the Hugging Face pull request by hand.

To merge by hand, open the Hugging Face pull request and click Merge. Do it only after looking at the files it changes.

`decide` only acts on the Hugging Face pull request that the issue links. Older Hugging Face pull requests from earlier uploads of the same task are left open: close them by hand if you see them.

## Reject

Close the bot's pull request without merging, and say why in a comment (on the pull request or on the issue). The workflow `decide` closes the Hugging Face pull request ("Not accepted: <link>")
if it is still open and comments on the issue. The issue stays open: close it yourself when the discussion is over. If `decide` could not close the Hugging Face pull request, it says so; close it by hand on Hugging Face.
A pull request that was closed by mistake can be reopened on GitHub, but the Hugging Face pull request stays closed: ask the submitter to upload again and edit the issue.

## The `HF_TOKEN` secret

`decide.yml` needs write access to the Hugging Face dataset, which is stored as the repository secret `HF_TOKEN` (Settings > Secrets and variables > Actions).

- It is a fine-grained Hugging Face token. It has write access to the dataset `argus-benchmark/submissions` and permission to manage its discussions and pull requests, and nothing else (no other repositories, no organization settings).
- Only `decide.yml` uses it, and only in the one step that merges or closes the Hugging Face pull request. The other workflows (check, verify, report, review-pr) never see it.
  `decide.yml` runs on `pull_request_target` from `main`, only for branches `task/*` of this repository, and never checks out or runs the code of a pull request.
  Do not give the token to any other workflow, and do not print it in logs.
- To rotate it: on Hugging Face (Settings > Access Tokens) create a new fine-grained token with write access to the dataset and the permission to manage discussions and pull requests, then replace the repository secret `HF_TOKEN` with it,
  and delete the old token on Hugging Face. Rotate it when a maintainer who could read it leaves, or when it may have leaked.
- A symptom of a wrong or expired token is a red `decide` run whose comment says that merging failed.
