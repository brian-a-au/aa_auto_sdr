"""Verify version is exposed and follows expected format."""

import json
import re
from pathlib import Path

import aa_auto_sdr


def test_version_is_exposed() -> None:
    assert hasattr(aa_auto_sdr, "__version__")


def test_version_matches_semver_dev() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:[ab]\d+|rc\d+)?", aa_auto_sdr.__version__)


def test_version_is_current_release() -> None:
    assert aa_auto_sdr.__version__ == "1.27.1"


def test_known_differences_names_the_current_release() -> None:
    """`tool_version` in known-differences.json is the release that the list describes."""
    path = Path(__file__).resolve().parent.parent / "known-differences.json"
    assert json.loads(path.read_text(encoding="utf-8"))["tool_version"] == aa_auto_sdr.__version__
