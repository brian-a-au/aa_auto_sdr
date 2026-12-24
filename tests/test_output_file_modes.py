"""Who can read the files that the tool writes.

Reports follow the umask, as any program's files do, and a rewrite keeps the
mode of the file it replaces. Snapshots and profiles stay owner-only."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aa_auto_sdr.cli.list_output import _atomic_write_text
from aa_auto_sdr.core.profiles import write_profile
from aa_auto_sdr.output.notion_registry import store_page_id
from aa_auto_sdr.pipeline.batch import run_batch
from tests.cli.test_shared_listings_and_guards import FakeHandle, _client

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows ignores the mode")


@pytest.fixture(autouse=True)
def _usual_umask():
    before = os.umask(0o022)
    yield
    os.umask(before)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _generate(out: Path, snapshots: Path) -> None:
    result = run_batch(
        client=_client(FakeHandle({"a": "A"})),
        rsids=["a"],
        formats=["excel", "csv", "json", "html", "markdown", "ossie"],
        output_dir=out,
        snapshot_dir=snapshots,
        captured_at=datetime(2026, 12, 1, tzinfo=UTC),
        tool_version="0",
    )
    assert not result.failures


def test_every_report_format_follows_the_umask(tmp_path: Path) -> None:
    _generate(tmp_path / "out", tmp_path / "snaps")
    modes = {path.name: _mode(path) for path in (tmp_path / "out").iterdir()}
    assert {"a.json", "a.ossie.json", "a.ossie.portability.json", "a.xlsx"} <= set(modes)
    assert set(modes.values()) == {0o644}


def test_a_rewrite_keeps_the_mode_of_the_report(tmp_path: Path) -> None:
    _generate(tmp_path / "out", tmp_path / "snaps")
    for name in ("a.json", "a.ossie.json"):
        (tmp_path / "out" / name).chmod(0o640)
    _generate(tmp_path / "out", tmp_path / "snaps")
    assert {_mode(tmp_path / "out" / name) for name in ("a.json", "a.ossie.json")} == {0o640}


def test_list_output_and_the_notion_registry_follow_the_umask(tmp_path: Path) -> None:
    _atomic_write_text(tmp_path / "new" / "list.csv", "x", encoding="utf-8")
    store_page_id(tmp_path / ".notion_pages.json", "rs1", "page")
    assert _mode(tmp_path / "new" / "list.csv") == 0o644
    assert _mode(tmp_path / ".notion_pages.json") == 0o644


def test_snapshots_and_profiles_stay_owner_only(tmp_path: Path) -> None:
    _generate(tmp_path / "out", tmp_path / "snaps")
    (snapshot,) = (tmp_path / "snaps").rglob("*.json")
    assert _mode(snapshot) == 0o600
    profile = write_profile("prod", {"org_id": "O"}, base=tmp_path)
    profile.chmod(0o644)
    assert _mode(write_profile("prod", {"org_id": "O"}, base=tmp_path)) == 0o600
