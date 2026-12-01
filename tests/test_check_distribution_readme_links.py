"""Artifact-level checks for the PyPI README link policy."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_distribution_readme_links.py"


def _metadata(description: str) -> str:
    return (
        "Metadata-Version: 2.4\n"
        "Name: example-package\n"
        "Version: 1.0.0\n"
        "Description-Content-Type: text/markdown\n"
        f"\n{description}\n"
    )


def _write_wheel(path: Path, description: str) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("example_package-1.0.0.dist-info/METADATA", _metadata(description))


def _write_sdist(path: Path, description: str) -> None:
    payload = _metadata(description).encode()
    info = tarfile.TarInfo("example_package-1.0.0/PKG-INFO")
    info.size = len(payload)
    with tarfile.open(path, "w:gz") as archive:
        archive.addfile(info, io.BytesIO(payload))


def _run(*artifacts: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *(str(artifact) for artifact in artifacts)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_accepts_absolute_and_fragment_links_in_matching_artifacts(tmp_path: Path) -> None:
    description = (
        "[Guide](https://github.com/example/project/blob/main/docs/GUIDE.md)\n"
        "[Section](#section)\n"
        '<img src="https://example.com/badge.svg" alt="badge">'
    )
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    sdist = tmp_path / "example_package-1.0.0.tar.gz"
    _write_wheel(wheel, description)
    _write_sdist(sdist, description)

    result = _run(wheel, sdist)

    assert result.returncode == 0, result.stderr
    assert "distribution README links OK" in result.stdout


def test_rejects_relative_markdown_and_html_targets(tmp_path: Path) -> None:
    description = '[Guide](docs/GUIDE.md)\n<img src="assets/logo.svg" alt="logo">'
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    _write_wheel(wheel, description)

    result = _run(wheel)

    assert result.returncode == 1
    assert "docs/GUIDE.md" in result.stderr
    assert "assets/logo.svg" in result.stderr
    assert "repository-relative" in result.stderr


def test_rejects_wheel_and_sdist_description_drift(tmp_path: Path) -> None:
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    sdist = tmp_path / "example_package-1.0.0.tar.gz"
    _write_wheel(wheel, "[Guide](https://example.com/wheel)")
    _write_sdist(sdist, "[Guide](https://example.com/sdist)")

    result = _run(wheel, sdist)

    assert result.returncode == 1
    assert "descriptions differ" in result.stderr


def test_rejects_non_ascii_wheel_and_sdist_description_drift(tmp_path: Path) -> None:
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    sdist = tmp_path / "example_package-1.0.0.tar.gz"
    _write_wheel(wheel, "Café")
    _write_sdist(sdist, "Cafè")

    result = _run(wheel, sdist)

    assert result.returncode == 1
    assert "descriptions differ" in result.stderr


def test_rejects_malformed_and_unsupported_schemes(tmp_path: Path) -> None:
    description = "[Malformed](https:docs/GUIDE.md)\n[Unsupported](file:README.md)"
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    _write_wheel(wheel, description)

    result = _run(wheel)

    assert result.returncode == 1
    assert "https:docs/GUIDE.md" in result.stderr
    assert "file:README.md" in result.stderr


def test_rejects_relative_reference_style_target(tmp_path: Path) -> None:
    description = "[Guide][guide]\n\n[guide]: docs/GUIDE.md"
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    _write_wheel(wheel, description)

    result = _run(wheel)

    assert result.returncode == 1
    assert "docs/GUIDE.md" in result.stderr


# Each case below is one Markdown form that a hand-made pattern can read wrong.
# PyPI renders the description as CommonMark, so a link counts only where
# CommonMark makes one. The first group holds no link at all. The regular
# expressions the script used before markdown-it-py flagged a link in each of
# these cases, so these tests show a fault of the old script.
NOT_A_LINK = {
    "indented_code_block": "Text.\n\n    [Guide](docs/GUIDE.md)\n",
    "closing_fence_with_text_after": "```\n``` not a close\n[Guide](docs/GUIDE.md)\n```\n",
    "inline_code_over_two_lines": "`code\n[Guide](docs/GUIDE.md)`\n",
    "escaped_opening_bracket": "\\[Guide](docs/GUIDE.md)\n",
    "fenced_code_block": '```\n[Guide](docs/GUIDE.md)\n<img src="assets/logo.svg">\n```\n',
}

# The old script already read these right. The tests only add coverage.
NOT_A_LINK_COVERAGE = {
    "span_between_brackets_and_parens": "[Guide]`code`(docs/GUIDE.md)\n",
}

# The second group holds a real relative link that must be found. The old
# script found both, so these tests only add coverage.
RELATIVE_LINK = {
    "backtick_in_info_string_is_no_fence": "```a`b\n[Guide](docs/GUIDE.md)\n",
    "reference_target_on_next_line": "[Guide][guide]\n\n[guide]:\n  docs/GUIDE.md\n",
}


@pytest.mark.parametrize(
    "description",
    [*NOT_A_LINK.values(), *NOT_A_LINK_COVERAGE.values()],
    ids=[*NOT_A_LINK, *NOT_A_LINK_COVERAGE],
)
def test_text_that_is_not_a_link_passes(tmp_path: Path, description: str) -> None:
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    _write_wheel(wheel, description)

    result = _run(wheel)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("description", RELATIVE_LINK.values(), ids=RELATIVE_LINK.keys())
def test_relative_link_is_found(tmp_path: Path, description: str) -> None:
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    _write_wheel(wheel, description)

    result = _run(wheel)

    assert result.returncode == 1
    assert "docs/GUIDE.md" in result.stderr


def test_non_ascii_targets_are_reported_as_written(tmp_path: Path) -> None:
    # The HTML target only adds coverage, as the old script read it right. The
    # Markdown target goes through markdown-it-py, which percent-encodes it
    # unless the script turns off its link normalization.
    description = (
        "Café résumé 日本語\n\n"
        '<a href="docs/HTMLÉ.md">Guide</a>\n\n'
        "[Guide](docs/GUIDÉ.md)\n\n"
        "[Ünï](https://example.com/ü)\n"
    )
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    sdist = tmp_path / "example_package-1.0.0.tar.gz"
    _write_wheel(wheel, description)
    _write_sdist(sdist, description)

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(wheel), str(sdist)],
        capture_output=True,
        check=False,
        # A Windows console encoding is not UTF-8. The release runs on Linux.
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )

    assert result.returncode == 1
    stderr = result.stderr.decode("utf-8")
    lines = stderr.splitlines()
    assert "  - docs/GUIDÉ.md" in lines
    assert "  - docs/HTMLÉ.md" in lines
    assert "%C3" not in stderr
    assert "descriptions differ" not in stderr


def test_absolute_http_https_mailto_and_anchor_targets_pass(tmp_path: Path) -> None:
    description = (
        "[A](http://example.com/a)\n"
        "[B](https://example.com/b)\n"
        "[C](mailto:someone@example.com)\n"
        "[D](#section)\n"
        "[E][e]\n\n[e]: http://example.com/e\n"
        '<a href="mailto:someone@example.com">mail</a>\n'
    )
    wheel = tmp_path / "example_package-1.0.0-py3-none-any.whl"
    _write_wheel(wheel, description)

    result = _run(wheel)

    assert result.returncode == 0, result.stderr
