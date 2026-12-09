# Dependabot review and auto-merge

This repository follows version 1 of the Dependabot standard (`standards/dependabot-v1.md` in bau-claude-skills).
Dependabot opens the pull requests. A review script decides whether one may merge with no person.
Only minor and patch updates of four trusted tools can merge this way: `ruff`, `pytest`, `pytest-cov` and `pytest-xdist`.
The owner merges every other update.
The review is a fixed set of rules. It does not read the source code of a package and it is not an AI review.

## Update groups

`.github/dependabot.yml` groups the updates, so that each week brings few pull requests. Every `uv` pull request changes
`uv.lock`, which runs the full test matrix and replaces the `uv` caches.

- `dev-minor-and-patch` holds minor and patch updates of exactly the four trusted tools. It is the first group, so a
  trusted tool never lands in the next one. The names in this group and the `--trusted` arguments of the two
  workflows must stay the same.
- `runtime-minor-and-patch` holds every other minor and patch update of `uv` packages. The owner merges it.
- `actions-minor-and-patch` holds minor and patch updates of GitHub Actions. The owner merges it.

A major update is in no group, so each one gets its own pull request. There is no group for security updates, so each
security update is its own pull request.

`uv` updates run on Monday and `github-actions` updates on Wednesday. A release must be public for 4 days (`uv`) or
7 days (`github-actions`) before Dependabot proposes it. The cooldown does not apply to security updates.

## Review policy

`scripts/dependabot_review.py` is a copy of the shared script of the standard. Do not edit it here.
`scripts/dependabot_review.SOURCE.json` records the commit and the SHA-256 of the shared script, and
`tests/meta/test_dependabot_review.py` fails when the copy differs. To update it, run `sync_dependabot.py` from
bau-claude-skills on this repository.

The script allows a merge with no person only when all of these hold:

- Dependabot opened the pull request from a `dependabot/uv/` branch of this repository, against `main`.
- Dependabot made every commit on the branch. A commit from the owner, e.g., from "Update branch", means that a person
  must review the update.
- The pull request changes only `uv.lock`, and the lockfile `revision` does not change.
- Every package that changes is a trusted tool and a direct development dependency. A package that a runtime
  dependency or an optional extra can reach is not allowed.
- Every version moves forward within the same major version. A prerelease, a postrelease and a move back are not allowed.
- Every file has the expected PyPI URL, name and SHA-256, matches the release data on PyPI, is not yanked, and has been
  on PyPI for at least 3 days.

When a rule about the kind of update does not hold, the check passes with the result "manual merge required". When a
file does not match PyPI, or the script cannot read a lockfile or an API, the check fails.

## Workflows and the trust boundary

`dependabot-policy.yml` runs on every pull request with a read-only token. It checks out the review script of the base
commit, so the script of the pull request never runs. It reads the lockfiles as data through the GitHub API and
installs nothing from the pull request.

`dependabot-auto-merge.yml` starts when one of the required workflows completes on a `dependabot/uv/` branch. It runs
the script of `main`, repeats the review, and merges with `gh pr merge --squash --match-head-commit` only when every
required check passed on the head commit and the branch is not behind `main`. It does not approve the pull request, does
not use `--auto` and does not use administrator rights. It uses the built-in `GITHUB_TOKEN`. Its concurrency setting is
on the job, so that a run for another workflow cannot cancel a run that waits to merge.

The required checks are `lint`, `test`, `check`, `gate`, `actionlint`, `lockfile`, `dependency-review`,
`dependabot-policy` and the two `analyze` checks of CodeQL. Both workflows pass each one with `--required-check`, and
`workflow_run.workflows` names every workflow that produces one of them.

## Keeping a pull request up to date

`main` requires an up-to-date branch. When an update is behind `main`, comment `@dependabot rebase` on it. Never use
"Update branch" or `gh pr update-branch`. They add a commit that Dependabot did not make, and the script then no longer
allows the pull request to merge with no person.

## Maintenance

To review an existing pull request, and to merge it when it is eligible and every required check passed:

```bash
gh workflow run dependabot-auto-merge.yml --ref main -f pr=122
```

To run the review by hand with no merge:

```bash
uv run --no-project --python 3.14 python scripts/dependabot_review.py \
  --repo brian-a-au/aa_auto_sdr --package aa-auto-sdr \
  --trusted ruff --trusted pytest --trusted pytest-cov --trusted pytest-xdist \
  --pr 122
```

A merge made with the built-in `GITHUB_TOKEN` starts no workflow on `main`. The checks ran on the pull request before
the merge, so the code on `main` is the code that they tested. A workflow that refreshes a badge may need a manual run.

To pause automatic merging, disable `dependabot-auto-merge.yml`. Change the list of trusted tools only through a
normal pull request, and only for a well-known development tool. The release tools, e.g., `hatchling` in the `build`
group, and the `readme-check` group are never trusted tools.
