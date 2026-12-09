"""Guard the shape of the PyPI release workflow.

The PyPI trusted publisher is registered for workflow `release.yml` and
environment `pypi`. A signed tag push is the release decision: it builds,
publishes, creates the GitHub Release and checks what was published, with no
approval step. Every gate is in the checks, build or check-dist job, and
publish needs the last two. The build job installs no development package. A
manual run is a dry run of those three jobs. These tests read the
workflow as text, since the project has no YAML dependency.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
TAG_PUSH_ONLY = "if: github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"

_spec = importlib.util.spec_from_file_location("extract_release_notes", ROOT / "scripts" / "extract_release_notes.py")
assert _spec is not None
assert _spec.loader is not None
notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(notes)


def _text() -> str:
    """The workflow without its full-line comments.

    A step or a key that is commented out is then not found, so a disabled
    gate fails the tests below. Comments at the end of a line stay."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(line for line in lines if not line.lstrip().startswith("#"))


def _top_level_block(name: str) -> str:
    match = re.search(rf"^{name}:\n(.*?)(?=^\S|\Z)", _text(), re.MULTILINE | re.DOTALL)
    assert match, f"release.yml has no top-level `{name}:` block"
    return match.group(1)


def _jobs() -> dict[str, str]:
    jobs = _top_level_block("jobs")
    parts = re.split(r"^  ([A-Za-z0-9_-]+):\n", jobs, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _job_lines(job: str) -> list[str]:
    """Return the job's own keys (four-space indent), not the steps' keys."""
    return [line.strip() for line in _jobs()[job].splitlines() if re.match(r"^    \S", line)]


def test_triggers_are_tag_push_and_manual_dry_run() -> None:
    on = _top_level_block("on")
    assert re.search(r"^  push:\n    tags:\n      - 'v\*\.\*\.\*'\n", on, re.MULTILINE)
    assert re.search(r"^  workflow_dispatch:", on, re.MULTILINE)
    assert "branches" not in on
    assert "release:" not in on


def test_jobs_are_build_publish_github_release_verify_release() -> None:
    assert list(_jobs()) == ["checks", "build", "check-dist", "publish", "github-release", "verify-release"]


def test_checks_and_build_run_for_every_trigger_with_read_only_contents() -> None:
    for job in ("checks", "build", "check-dist"):
        lines = _job_lines(job)
        assert not any(line.startswith("if:") for line in lines)
        assert "environment: pypi" not in lines
        assert re.search(r"^    permissions:\n      contents: read\n    \S", _jobs()[job], re.MULTILINE)


def test_every_release_check_still_runs_before_publish() -> None:
    """Each check that the build job ran before now runs in checks, build or check-dist."""
    jobs = _jobs()
    expected = {
        "checks": (
            "ruff check",
            "ruff format --check",
            "uv lock --check",
            "scripts/check_version_sync.py",
            "pytest",
        ),
        "build": (
            "- name: Verify tag matches package version",
            "- name: Verify tagged commit is on main",
            "- name: Verify tag is signed and annotated",
            "scripts/extract_release_notes.py",
            "uv build",
            "sha256sum",
            "actions/upload-artifact@",
        ),
        "check-dist": (
            "sha256sum -c",
            "scripts/check_distribution_readme_links.py",
            "--help",
            '"$venv/bin/aa_auto_sdr" -V',
        ),
    }
    for job, needles in expected.items():
        for needle in needles:
            assert needle in jobs[job], f"{job} job lost `{needle}`"


def test_build_job_installs_no_development_package() -> None:
    build = _jobs()["build"]
    for word in (
        "--dev",
        "--all-extras",
        "--extra",
        "uvx",
        "--group dev",
        "--only-dev",
        "--all-groups",
        "pip install",
        "ruff",
        "pytest",
    ):
        assert word not in build, f"build job has `{word}`"
    assert "uv sync --locked --only-group build --no-install-project" in build
    assert "uv build --no-build-isolation --out-dir dist/packages" in build
    assert "enable-cache: false" in build
    for line in build.splitlines():
        if "uv run" in line:
            assert "--no-project" in line, line
    assert re.search(r'^          version: "?0\.13\.6"?$', build, re.MULTILINE)
    assert "enable-cache: true" not in build


BUILD_UV_COMMANDS = (
    "uv sync --locked --only-group build --no-install-project",
    'uv run --no-project python scripts/extract_release_notes.py "$VERSION" dist/RELEASE_NOTES.md',
    "uv build --no-build-isolation --out-dir dist/packages",
)


def _step_names(job: str) -> list[str]:
    steps = re.split(r"^      - ", _jobs()[job], flags=re.MULTILINE)[1:]
    return [
        re.match(r"name: (.+)", step).group(1) if step.startswith("name:") else step.split("\n")[0] for step in steps
    ]


def test_build_job_runs_only_the_allowed_uv_commands() -> None:
    """Each uv or uvx command in build is one of the allowed lines, so no option can add a package."""
    commands = []
    for line in _jobs()["build"].splitlines():
        body = line.strip().removeprefix("run: ")
        if re.search(r"(^|[\s;&|($`])uvx?(\s|$)", body):
            commands.append(body)
    assert sorted(commands) == sorted(BUILD_UV_COMMANDS)


def test_every_setup_uv_step_pins_uv() -> None:
    found = 0
    for job, text in _jobs().items():
        for step in re.split(r"^      - ", text, flags=re.MULTILINE)[1:]:
            if "astral-sh/setup-uv@" in step:
                found += 1
                assert re.search(r'^          version: "0\.13\.6"$', step, re.MULTILINE), job
                if job in ("build", "check-dist"):
                    assert re.search(r"^          enable-cache: false$", step, re.MULTILINE), job
    assert found >= 3


@pytest.mark.parametrize(
    ("job", "upload"),
    [("publish", "Upload distributions to PyPI"), ("github-release", "Create GitHub release")],
)
def test_upload_jobs_verify_the_files_before_the_upload(job: str, upload: str) -> None:
    names = _step_names(job)
    assert names.index("Fetch distributions") < names.index("Verify distribution digests") < names.index(upload)


def test_build_group_holds_only_the_build_backend() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^build = \["hatchling"\]$', text, re.MULTILINE)


def test_nothing_follows_the_build_but_the_hashes_and_the_upload() -> None:
    steps = re.split(r"^      - ", _jobs()["build"], flags=re.MULTILINE)[1:]
    names = [
        re.match(r"name: (.+)", step).group(1) if step.startswith("name:") else step.split("\n")[0] for step in steps
    ]
    after = names[names.index("Build sdist and wheel") + 1 :]
    assert after == ["Generate SHA256SUMS", "Store verified distributions"]


def test_check_dist_checks_the_files_of_the_build_job() -> None:
    lines = _job_lines("check-dist")
    assert [line for line in lines if line.startswith("needs:")] == ["needs: build"]
    assert re.search(r"^    permissions:\n      contents: read\n    \S", _jobs()["check-dist"], re.MULTILINE)
    check = _jobs()["check-dist"]
    assert check.index("sha256sum -c") < check.index("check_distribution_readme_links.py")
    assert check.index("sha256sum -c") < check.index("Smoke test the installed wheel")
    assert "uv build" not in check
    assert "id-token" not in check


def test_readme_check_group_holds_only_what_the_check_needs() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^readme-check = \["markdown-it-py>=4\.0"\]$', text, re.MULTILINE)
    assert "--only-group dev" not in _jobs()["check-dist"]
    assert "uv run --locked --only-group readme-check" in _jobs()["check-dist"]


def test_publish_and_github_release_check_the_hash_of_sha256sums_from_build() -> None:
    build = _jobs()["build"]
    assert "sums_sha256: ${{ steps.sums.outputs.sums_sha256 }}" in build
    assert "sums=\"$(sha256sum ../SHA256SUMS | cut -d' ' -f1)\"" in build
    assert 'echo "sums_sha256=$sums" >> "$GITHUB_OUTPUT"' in build
    for job in ("publish", "github-release"):
        assert "needs.build.outputs.sums_sha256" in _jobs()[job]
        step = _step(job, "Verify distribution digests")
        assert "SUMS_SHA256: ${{ needs.build.outputs.sums_sha256 }}" in step
        assert '[ "$got" != "$SUMS_SHA256" ]' in step
        assert step.index('"$got" != "$SUMS_SHA256"') < step.index("sha256sum -c ../SHA256SUMS")
        assert '[ -z "$SUMS_SHA256" ]' in step
        assert "(cd dist/packages && find . -mindepth 1 -printf '%P\\n' | sort) > all-files.txt" in step
        assert "awk '{print $2}' dist/SHA256SUMS | sort > listed.txt" in step
        assert "cmp -s all-files.txt listed.txt" in step
        assert step.index("cmp -s all-files.txt listed.txt") < step.index("sha256sum -c ../SHA256SUMS")
        needs = [line for line in _job_lines(job) if line.startswith("needs:")]
        assert len(needs) == 1
        assert re.search(r"[\[ ]build[,\]]", needs[0] + "]")
    assert "needs: [build, publish]" in _job_lines("github-release")


def test_jobs_that_run_development_packages_have_only_contents_read() -> None:
    for job in ("checks", "check-dist"):
        text = _jobs()[job]
        assert re.search(r"^    permissions:\n      contents: read\n    \S", text, re.MULTILINE), job
        for scope in ("id-token", "actions:", "contents: write"):
            assert scope not in text, f"{job} has {scope}"


def test_github_release_checks_the_hash_of_the_release_notes() -> None:
    assert "notes_sha256: ${{ steps.sums.outputs.notes_sha256 }}" in _jobs()["build"]
    step = _step("github-release", "Verify release notes")
    assert "NOTES_SHA256: ${{ needs.build.outputs.notes_sha256 }}" in step
    assert '[ -z "$NOTES_SHA256" ] || [ "$got" != "$NOTES_SHA256" ]' in step
    text = _jobs()["github-release"]
    assert text.index("Verify release notes") < text.index("Create GitHub release")


def test_checks_job_gives_nothing_to_the_build() -> None:
    """The job that runs development packages has no output, and no job reads one from it."""
    assert "outputs:" not in _jobs()["checks"]
    assert "needs.checks" not in _text()


def test_build_needs_the_checks_job() -> None:
    lines = _job_lines("build")
    assert "needs: checks" in lines
    assert not any(line.startswith("if:") for line in lines)


def test_tag_check_runs_only_for_a_tag_push() -> None:
    step = _step("build", "Verify tag matches package version")
    assert "if: github.event_name == 'push'" in step
    assert '"$GITHUB_REF_NAME" != "v$VERSION"' in step


def _step(job: str, name: str) -> str:
    match = re.search(
        rf"^      - name: {re.escape(name)}\n(.*?)(?=\n      - |\Z)", _jobs()[job], re.MULTILINE | re.DOTALL
    )
    assert match, f"{job} job has no step `{name}`"
    return match.group(1)


def test_tagged_commit_must_be_on_main() -> None:
    step = _step("build", "Verify tagged commit is on main")
    assert "if: github.event_name == 'push'" in step
    assert 'compare/$GITHUB_SHA...main" --jq .status' in step
    assert '"$status" != "identical" ] && [ "$status" != "ahead"' in step
    # A failed call is tried again with a bound; a commit not on main fails at once.
    assert "for attempt in 1 2 3 4 5; do" in step
    assert 'timeout 30 gh api "repos/$GITHUB_REPOSITORY/compare/$GITHUB_SHA...main" --jq .status' in step
    assert "sleep 10" in step
    assert step.count("exit 1") == 2
    on_main_check = step.index('"$status" != "identical"')
    assert step.index("done") < on_main_check


def test_tag_must_be_signed_and_annotated() -> None:
    """The gate reads the tag ref and the tag object with the workflow token.

    It runs on every tag push: its only condition is the tag push, and it has
    no `continue-on-error`. A commented-out step is not found by `_step`."""
    step = _step("build", "Verify tag is signed and annotated")
    conditions = [line.strip() for line in step.splitlines() if line.strip().startswith("if:")]
    assert conditions == ["if: github.event_name == 'push'"]
    assert "continue-on-error" not in step
    assert "GH_TOKEN: ${{ github.token }}" in step
    assert 'api "repos/$GITHUB_REPOSITORY/git/ref/tags/$GITHUB_REF_NAME"' in step
    assert '[ "$(jq -r .object.type <<<"$ref")" != "tag" ]' in step
    assert 'api "repos/$GITHUB_REPOSITORY/git/tags/$(jq -r .object.sha <<<"$ref")"' in step
    assert '[ "$(jq -r .tag <<<"$tag")" != "$GITHUB_REF_NAME" ]' in step
    assert '[ "$(jq -r .object.sha <<<"$tag")" != "$GITHUB_SHA" ]' in step
    assert '[ "$(jq -r .verification.verified <<<"$tag")" != "true" ]' in step
    # A failed call is tried again with a bound; a wrong answer fails at once.
    assert "for attempt in 1 2 3 4 5; do" in step
    assert 'timeout 30 gh api "$1"' in step
    assert step.count("exit 1") == 4


def test_publish_needs_the_build_and_check_dist_jobs() -> None:
    """The upload runs only when every earlier job passed.

    Removing a `needs:` entry, or a condition that lets publish run when a job
    failed or was skipped, fails this test."""
    lines = _job_lines("publish")
    assert [line for line in lines if line.startswith("needs:")] == ["needs: [build, check-dist]"]
    assert [line for line in lines if line.startswith("if:")] == [TAG_PUSH_ONLY]
    for word in ("always()", "failure()", "cancelled()", "continue-on-error"):
        for job in _jobs().values():
            assert word not in job
    for job, gate in (
        ("build", "Verify tag matches package version"),
        ("build", "Verify tagged commit is on main"),
        ("build", "Verify tag is signed and annotated"),
        ("checks", "Test"),
        ("build", "Extract release notes"),
        ("build", "Build sdist and wheel"),
        ("check-dist", "Smoke test the installed wheel"),
    ):
        _step(job, gate)


def test_publish_runs_only_for_a_tag_push_in_pypi_environment() -> None:
    lines = _job_lines("publish")
    assert "needs: [build, check-dist]" in lines
    assert TAG_PUSH_ONLY in lines
    assert "environment: pypi" in lines
    publish = _jobs()["publish"]
    assert re.search(r"^    permissions:\n      id-token: write\n    \S", publish, re.MULTILINE)
    assert "sha256sum -c ../SHA256SUMS" in publish
    assert re.search(r"pypa/gh-action-pypi-publish@[0-9a-f]{40} ", publish)
    assert "packages-dir: dist/packages/" in publish


def test_github_release_runs_only_after_publish_for_a_tag_push() -> None:
    lines = _job_lines("github-release")
    assert "needs: [build, publish]" in lines
    assert TAG_PUSH_ONLY in lines
    release = _jobs()["github-release"]
    assert re.search(r"^    permissions:\n      contents: write\n    \S", release, re.MULTILINE)
    assert "sha256sum -c ../SHA256SUMS" in release
    assert re.search(r"softprops/action-gh-release@[0-9a-f]{40} ", release)
    assert "body_path: dist/RELEASE_NOTES.md" in release
    for path in ("dist/packages/*.whl", "dist/packages/*.tar.gz", "dist/SHA256SUMS"):
        assert path in release


def test_verify_release_checks_what_was_published() -> None:
    lines = _job_lines("verify-release")
    assert "needs: github-release" in lines
    assert TAG_PUSH_ONLY in lines
    release = _jobs()["verify-release"]
    assert re.search(r"^    permissions:\n      contents: read\n    \S", release, re.MULTILINE)
    assert "PACKAGE: aa-auto-sdr" in release
    assert "timeout-minutes: 40" in _job_lines("verify-release")
    digests = _step("verify-release", "Verify PyPI digests equal the built files")
    assert "https://pypi.org/pypi/$PACKAGE/$version/json" in digests
    assert "diff -u built-sums.txt pypi-sums.txt" in digests
    # It waits until PyPI lists every built file, with a bound on each try.
    assert "comm -23 built-names.txt pypi-names.txt" in digests
    assert "seq 1 20" in digests
    assets = _step("verify-release", "Verify GitHub release assets equal the built files")
    assert 'timeout 60 gh release download "$GITHUB_REF_NAME"' in assets
    assert "seq 1 5" in assets
    assert "echo SHA256SUMS" in assets
    assert "sha256sum -c SHA256SUMS" in assets
    assert "diff -u want.txt got.txt" in assets
    assert "cmp dist/SHA256SUMS published/SHA256SUMS" in assets
    provenance = _step("verify-release", "Verify PyPI provenance")
    assert "https://pypi.org/integrity/$PACKAGE/$version/$name/provenance" in provenance
    assert '.workflow == "release.yml"' in provenance
    assert '.kind == "GitHub"' in provenance
    assert ".repository == $repo" in provenance
    assert "seq 1 8" in provenance
    for step in (digests, provenance):
        assert "curl -fsS --connect-timeout 10 --max-time 30 " in step


def test_release_docs_name_no_approval_step() -> None:
    """The tag push publishes. No doc tells a person to approve an environment or a deployment."""
    for name in ("RELEASING.md", "AGENTS.md", "CONTRIBUTING.md", "CLAUDE.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"\bapprove (the|a|this) (deployment|environment|run)", text, re.IGNORECASE), name
        assert "required reviewer" not in text.replace("no required reviewer", ""), name
    releasing = (ROOT / "RELEASING.md").read_text(encoding="utf-8")
    assert "no required reviewer" in releasing
    assert 'git tag -s vX.Y.Z <merge commit> -m "Release vX.Y.Z"' in releasing


def test_only_publish_gets_an_id_token() -> None:
    jobs = _jobs()
    assert "id-token" not in jobs["checks"]
    assert "id-token" not in jobs["build"]
    assert "id-token" not in jobs["check-dist"]
    assert "id-token" not in jobs["github-release"]
    assert "id-token" not in jobs["verify-release"]
    assert re.search(r"^permissions: \{\}$", _text(), re.MULTILINE)


def test_every_action_is_pinned_by_commit() -> None:
    uses = re.findall(r"uses: (\S+)", _text())
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), f"{ref} is not pinned by commit SHA"


CHANGELOG = """# Changelog

Intro text.

## [1.2.4] — 2026-11-02

### Fixed
- Second fix.

## [1.2.3] — 2026-11-01

First release body.

### Added
- A thing.

## [1.2.2] — 2026-10-01
- Old.
"""


def test_extract_returns_only_the_requested_section() -> None:
    assert notes.extract(CHANGELOG, "1.2.3") == "First release body.\n\n### Added\n- A thing.\n"
    assert notes.extract(CHANGELOG, "1.2.2") == "- Old.\n"


def test_extract_does_not_match_a_version_prefix() -> None:
    with pytest.raises(ValueError, match=re.escape("no '## [1.2]' section")):
        notes.extract(CHANGELOG, "1.2")


def test_extract_rejects_an_empty_section() -> None:
    with pytest.raises(ValueError, match="is empty"):
        notes.extract("## [2.0.0] — 2026-11-03\n\n## [1.0.0]\n- x\n", "2.0.0")


def test_main_writes_notes_and_reports_missing_sections(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    output = tmp_path / "out" / "RELEASE_NOTES.md"
    assert notes.main(["1.2.4", str(output), "--changelog", str(changelog)]) == 0
    assert output.read_text(encoding="utf-8") == "### Fixed\n- Second fix.\n"
    assert notes.main(["9.9.9", str(output), "--changelog", str(changelog)]) == 1
    assert "no '## [9.9.9]' section" in capsys.readouterr().err


def test_current_version_has_release_notes() -> None:
    text = (ROOT / "src" / "aa_auto_sdr" / "core" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    assert match
    assert notes.extract((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), match.group(1)).strip()


def test_readme_link_check_runs_with_the_locked_dev_group() -> None:
    """The link check imports markdown-it-py, which only the dev group installs.

    `--no-project` with no synced environment would run it without that
    package, so both workflows must run it from the lockfile."""
    step = _step("check-dist", "Verify packaged README links")
    assert "uv run --locked --only-group readme-check python scripts/check_distribution_readme_links.py" in step
    gate = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text(encoding="utf-8")
    assert "uv run --locked --only-group dev python scripts/check_distribution_readme_links.py" in gate
