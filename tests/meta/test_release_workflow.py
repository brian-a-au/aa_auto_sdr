"""Guard the shape of the PyPI release workflow.

The PyPI trusted publisher is registered for workflow `release.yml` and
environment `pypi`. A signed tag push is the release decision: it builds,
publishes, creates the GitHub Release and checks what was published, with no
approval step. Every gate is in the build job, and publish needs it. A manual
run is a dry run of the build job only. These tests read the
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
    assert list(_jobs()) == ["build", "publish", "github-release", "verify-release"]


def test_build_runs_for_every_trigger_with_read_only_contents() -> None:
    lines = _job_lines("build")
    assert not any(line.startswith("if:") for line in lines)
    assert "environment: pypi" not in lines
    assert re.search(r"^    permissions:\n      contents: read\n    \S", _jobs()["build"], re.MULTILINE)


def test_build_keeps_every_release_check() -> None:
    build = _jobs()["build"]
    for needle in (
        "ruff check",
        "ruff format --check",
        "uv lock --check",
        "scripts/check_version_sync.py",
        "pytest",
        "scripts/extract_release_notes.py",
        "uv build",
        "scripts/check_distribution_readme_links.py",
        "--help",
        '"$venv/bin/aa_auto_sdr" -V',
        "- name: Verify tag matches package version",
        "- name: Verify tagged commit is on main",
        "- name: Verify tag is signed and annotated",
        "sha256sum",
        "actions/upload-artifact@",
    ):
        assert needle in build, f"build job lost `{needle}`"


def test_tag_check_runs_only_for_a_tag_push() -> None:
    build = _jobs()["build"]
    assert "Verify tag matches package version" in build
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


def test_publish_needs_the_build_job_with_every_gate() -> None:
    """The upload runs only when the build job passed, and the build job holds every gate.

    Removing `needs: build`, or a condition that lets publish run when build
    failed or was skipped, fails this test."""
    lines = _job_lines("publish")
    assert [line for line in lines if line.startswith("needs:")] == ["needs: build"]
    assert [line for line in lines if line.startswith("if:")] == [TAG_PUSH_ONLY]
    for word in ("always()", "failure()", "cancelled()", "continue-on-error"):
        assert word not in _jobs()["publish"]
        assert word not in _jobs()["build"]
    for gate in (
        "Verify tag matches package version",
        "Verify tagged commit is on main",
        "Verify tag is signed and annotated",
        "Extract release notes",
        "Test",
        "Build sdist and wheel",
        "Smoke test the installed wheel",
    ):
        _step("build", gate)


def test_publish_runs_only_for_a_tag_push_in_pypi_environment() -> None:
    lines = _job_lines("publish")
    assert "needs: build" in lines
    assert TAG_PUSH_ONLY in lines
    assert "environment: pypi" in lines
    publish = _jobs()["publish"]
    assert re.search(r"^    permissions:\n      id-token: write\n    \S", publish, re.MULTILINE)
    assert "sha256sum -c ../SHA256SUMS" in publish
    assert re.search(r"pypa/gh-action-pypi-publish@[0-9a-f]{40} ", publish)
    assert "packages-dir: dist/packages/" in publish


def test_github_release_runs_only_after_publish_for_a_tag_push() -> None:
    lines = _job_lines("github-release")
    assert "needs: publish" in lines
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
    assert "id-token" not in jobs["build"]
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
    step = _step("build", "Verify packaged README links")
    assert "uv run --locked python scripts/check_distribution_readme_links.py" in step
    gate = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text(encoding="utf-8")
    assert "uv run --locked --only-group dev python scripts/check_distribution_readme_links.py" in gate
