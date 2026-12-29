# Releasing

How to cut a release of `aa_auto_sdr` and publish it to PyPI.

A pushed `vX.Y.Z` tag starts
[`.github/workflows/release.yml`](.github/workflows/release.yml). The tag is
the release decision. The tag push publishes to PyPI with no further approval,
so the owner's go for the exact commit comes before the tag. The workflow
uploads to PyPI over OIDC [trusted publishing](https://docs.pypi.org/trusted-publishers/),
so no API token is stored anywhere. The PyPI project `aa-auto-sdr` trusts this
repository, the `release.yml` workflow, and the `pypi` GitHub environment. Keep
both names exactly as they are, or PyPI rejects the upload.

## What the workflow does

The workflow has these jobs, in this order. The first three also run for a
manual run, which publishes nothing.

1. `checks` runs `ruff check`, `ruff format --check`, `mypy`,
   `uv lock --check`, `scripts/check_version_sync.py`, and the full test suite
   on Python 3.14.
2. `build` runs when `checks` passed. It installs no development package. It
   does the following:
   - For a tag push, checks that the tag is `v` plus the version in
     `src/aa_auto_sdr/core/version.py`, and that the tagged commit is on
     `main`.
   - For a tag push, checks that the tag is a signed, annotated tag on this
     commit, and that GitHub shows its signature as verified. A plain
     `git tag` without `-s` stops the release here. A failed call to the
     GitHub API is tried again up to five times.
   - Takes the release notes from the version's section in `CHANGELOG.md`. The
     job fails if that section is missing or empty.
   - Builds the wheel and the source package with `uv build`.
   - Writes `SHA256SUMS` and stores the packages, the sums, and the release
     notes as the `dist` artifact.
3. `check-dist` checks the packages that `build` made:
   - The packaged README has no relative links, with
     `scripts/check_distribution_readme_links.py`.
   - The wheel installs into a new environment on every supported Python, and
     `--help`, `--exit-codes`, and `-V` run. The `-V` output must show the
     version.
4. `publish` runs only for a tag push, and only when `build` and `check-dist`
   passed. It runs in the `pypi` environment, which has no required reviewer.
   It checks the sums and uploads the same packages that `build` made to PyPI.
5. `github-release` runs after `publish`. It checks the sums and creates the
   GitHub Release. The release body is the `CHANGELOG.md` section, and the
   wheel, the source package, and `SHA256SUMS` are attached.
6. `verify-release` runs after `github-release`. It checks what was published:
   - The SHA-256 digests on PyPI equal the built files.
   - The GitHub Release holds the built files and `SHA256SUMS`, and the
     digests match.
   - PyPI holds a publish attestation for each file that names this
     repository and `release.yml`.

   A failure here uploads and deletes nothing. It means the published files
   need a look.

The `pypi` environment allows deployments only from tags that match `v*.*.*`.
No job waits for a person, so pushing the tag is the step that publishes.
Check the version, the changelog, and CI on `main`, and get the owner's go for
the merge commit, before you push it.
Two tag rulesets on GitHub guard the `v*` tags. "Restrict release tag
creation to owner" lets only the owner's account create a `v*` tag, so a tag
push from any other account is refused and publishes nothing. "Protect release
tags" stops anyone from deleting a `v*` tag, updating it, or moving it with a
force push, and it has no bypass.

## Steps

1. **Open a PR with the version bump and the changelog.**
   - In `src/aa_auto_sdr/core/version.py`, set `__version__` to the new `X.Y.Z`.
     This file is the single source of the version.
   - In `tests/test_version.py`, set the expected version to `X.Y.Z`.
   - Add a `## [X.Y.Z] — YYYY-MM-DD` section at the top of `CHANGELOG.md`.
   - `scripts/check_version_sync.py` runs in CI. It fails unless `version.py`,
     the `pyproject.toml` version setting, and the top `CHANGELOG.md` heading
     agree.

2. **Merge the PR.** `main` is protected, so the PR must pass the required
   checks first. Then merge it:
   ```bash
   gh pr merge <PR> --squash
   ```
   The repository allows only squash merges. The merge makes one commit on
   `main`, and that commit is the merge commit that step 4 tags.

3. **Optional dry run.** In the Actions tab, open the `release` workflow and
   click "Run workflow" on `main`. Only the `build` job runs, and nothing is
   uploaded. You can also run it from the terminal:
   ```bash
   gh workflow run release.yml --ref main
   ```

4. **Tag the merge commit and push the tag.** This publishes the release.
   Make a signed, annotated tag on the merge commit of the release PR:
   ```bash
   git checkout main && git pull
   git tag -s vX.Y.Z <merge commit> -m "Release vX.Y.Z"
   git tag -v vX.Y.Z
   git push origin vX.Y.Z
   ```
   The tag must be exactly `v` plus the version in `version.py`, on a commit
   that is on `main`.

5. **Watch the workflow run.** `build`, `publish`, `github-release`, and
   `verify-release` run one after another with no pause. To follow the run from the terminal:
   ```bash
   gh run list --workflow release.yml --limit 1
   gh run watch <RUN_ID>
   ```

6. **Check PyPI and the GitHub Release.**
   ```bash
   curl -s https://pypi.org/pypi/aa-auto-sdr/json \
     | python3 -c "import json,sys; print(json.load(sys.stdin)['info']['version'])"
   gh release view vX.Y.Z
   ```
   You can also open https://pypi.org/project/aa-auto-sdr/.

## Notes

- **No token.** Publishing uses OIDC trusted publishing. Never add a PyPI token
  to the repository or to the Actions secrets.
- **Do not create the GitHub Release by hand.** The `github-release` job creates
  it after the PyPI upload. A release that already exists for the tag makes the
  job update that release instead.
- **A run that fails before the upload has published nothing.** If the cause
  is outside the code, e.g., a network error, re-run the failed jobs from the
  Actions tab. If the code must change, fix it on `main` with a new PR, bump to
  the next patch version, and push a new tag. The "Protect release tags"
  ruleset blocks moving or deleting an existing tag.
- **A run where `github-release` fails has put the files on PyPI, with no
  GitHub Release or one without all its assets.** Read the job log first. Then
  use "Re-run failed jobs", not "Re-run all jobs". A rerun of the failed jobs
  runs `github-release` and then `verify-release` again. They take the `dist`
  artifact of the same run, so the GitHub Release gets the same files that
  went to PyPI. `publish` does not run again. A rerun of all jobs would build
  the packages again and run `publish` again. The upload step does not skip
  files that PyPI already has, so PyPI refuses the upload because the files
  already exist, `publish` fails, and the run stops before the GitHub Release.
  The rerun must happen while the run's artifacts are still kept. No real
  release of this repository has used a rerun of failed jobs after the upload
  yet.
- **A run where `verify-release` fails has put the files on PyPI and on the
  GitHub Release.** Read the job log first. If the cause is outside the code,
  e.g., PyPI was slow to list the files or a download timed out, use "Re-run
  failed jobs". It runs only `verify-release` again and uploads nothing. Do
  not use "Re-run all jobs", for the reason in the item above. If the check
  found a real difference, e.g., a digest on PyPI that is not the built one,
  do not rerun. The files on PyPI cannot be replaced. Find the cause, and
  release the next patch version.
- **PyPI versions cannot change.** You can never reuse a version number, even
  after a yank. If a publish is wrong, bump to the next patch and release again.
- **Docs-only and CI-only changes do not need a release.** Changes to
  documentation, workflows, and other files outside the package merge to `main`
  without a version bump or a PyPI upload. Bump the version only when the
  installed package changes.
