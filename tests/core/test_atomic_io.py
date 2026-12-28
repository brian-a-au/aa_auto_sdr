from __future__ import annotations

import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock

import pytest

from aa_auto_sdr.core.atomic_io import atomic_write_path, atomic_write_text


def _staging_files(directory: Path) -> list[Path]:
    return [path for path in directory.iterdir() if path.name.startswith(".")]


def test_atomic_write_text_replaces_absent_destination(tmp_path: Path) -> None:
    target = tmp_path / "report.md"

    atomic_write_text(target, "complete\n", encoding="utf-8")

    assert target.read_text() == "complete\n"
    assert _staging_files(tmp_path) == []


@pytest.mark.parametrize("destination_exists", [False, True])
def test_atomic_write_path_cleans_partial_stage_on_callback_failure(
    tmp_path: Path,
    destination_exists: bool,
) -> None:
    target = tmp_path / "report.html"
    if destination_exists:
        target.write_bytes(b"original")
    failure = RuntimeError("serializer failed")

    def fail_after_partial_write(staged: Path) -> None:
        staged.write_bytes(b"partial")
        raise failure

    with pytest.raises(RuntimeError) as exc_info:
        atomic_write_path(target, fail_after_partial_write)

    assert exc_info.value is failure
    if destination_exists:
        assert target.read_bytes() == b"original"
    else:
        assert not target.exists()
    assert _staging_files(tmp_path) == []


@pytest.mark.parametrize("destination_exists", [False, True])
def test_atomic_write_path_cleans_completed_stage_on_replace_failure(
    tmp_path: Path,
    destination_exists: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.json"
    if destination_exists:
        target.write_bytes(b"original")
    failure = PermissionError("destination locked")

    def fail_replace(source: Path, destination: Path) -> None:
        raise failure

    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.os.replace", fail_replace)

    with pytest.raises(PermissionError) as exc_info:
        atomic_write_path(target, lambda staged: staged.write_bytes(b"complete"))

    assert exc_info.value is failure
    if destination_exists:
        assert target.read_bytes() == b"original"
    else:
        assert not target.exists()
    assert _staging_files(tmp_path) == []


def test_atomic_write_path_cleans_up_for_base_exception(tmp_path: Path) -> None:
    target = tmp_path / "report.txt"

    class AbortWrite(BaseException):
        pass

    def abort(staged: Path) -> None:
        staged.write_text("partial", encoding="utf-8")
        raise AbortWrite

    with pytest.raises(AbortWrite):
        atomic_write_path(target, abort)

    assert not target.exists()
    assert _staging_files(tmp_path) == []


def test_cleanup_failure_does_not_mask_serializer_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.txt"
    failure = RuntimeError("serializer failed")
    real_unlink = Path.unlink

    def fail_staging_unlink(path: Path, *, missing_ok: bool = False) -> None:
        if path.name.startswith("."):
            raise PermissionError("cleanup denied")
        real_unlink(path, missing_ok=missing_ok)

    def fail_serializer(staged: Path) -> None:
        staged.write_text("partial", encoding="utf-8")
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_staging_unlink)
        with pytest.raises(RuntimeError) as exc_info:
            atomic_write_path(target, fail_serializer)

    assert exc_info.value is failure
    assert not target.exists()
    for staged in _staging_files(tmp_path):
        staged.unlink()


def test_atomic_write_path_uses_closed_sibling_with_destination_suffix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.xlsx"
    closed_fds: list[int] = []
    real_close = os.close

    def record_close(fd: int) -> None:
        real_close(fd)
        closed_fds.append(fd)

    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.os.close", record_close)

    def serialize(staged: Path) -> None:
        assert staged.parent == target.parent
        assert staged.suffix == ".xlsx"
        assert closed_fds
        staged.write_bytes(b"workbook")

    atomic_write_path(target, serialize)

    assert target.read_bytes() == b"workbook"
    assert _staging_files(tmp_path) == []


def test_atomic_write_path_retries_staging_name_collision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.json"
    collision = tmp_path / ".report.collision.json"
    collision.write_bytes(b"belongs to another writer")
    tokens = iter(("collision", "available"))
    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.secrets.token_hex", lambda _length: next(tokens))

    atomic_write_text(target, "complete", encoding="utf-8")

    assert target.read_text() == "complete"
    assert collision.read_bytes() == b"belongs to another writer"


def test_atomic_write_path_reports_exhausted_staging_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.json"
    collision = tmp_path / ".report.collision.json"
    collision.touch()
    monkeypatch.setattr("aa_auto_sdr.core.atomic_io._STAGING_ATTEMPTS", 2)
    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.secrets.token_hex", lambda _length: "collision")

    with pytest.raises(FileExistsError, match="Unable to allocate staging file"):
        atomic_write_text(target, "complete", encoding="utf-8")

    assert not target.exists()


def test_atomic_write_path_cleans_stage_when_descriptor_close_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.txt"
    failure = OSError("close failed")
    real_close = os.close
    first_call = True

    def fail_first_close(fd: int) -> None:
        nonlocal first_call
        if first_call:
            first_call = False
            raise failure
        real_close(fd)

    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.os.close", fail_first_close)

    with pytest.raises(OSError) as exc_info:
        atomic_write_text(target, "complete", encoding="utf-8")

    assert exc_info.value is failure
    assert not target.exists()
    assert _staging_files(tmp_path) == []


def test_atomic_write_path_uses_distinct_stages_for_concurrent_writes(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    barrier = Barrier(2)
    paths: list[Path] = []
    paths_lock = Lock()

    def write(content: bytes) -> None:
        def serialize(staged: Path) -> None:
            staged.write_bytes(content)
            with paths_lock:
                paths.append(staged)
            barrier.wait(timeout=5)

        atomic_write_path(target, serialize)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(write, content) for content in (b"first", b"second")]
        failures: list[PermissionError] = []
        for future in futures:
            try:
                future.result(timeout=10)
            except PermissionError as exc:
                failures.append(exc)

    assert len(set(paths)) == 2
    # Windows can reject one simultaneous replacement of the same destination.
    # The per-file contract propagates that filesystem error while guaranteeing
    # that any successful replacement is whole and the losing stage is cleaned.
    assert not failures or os.name == "nt"
    assert len(failures) <= 1
    assert target.read_bytes() in {b"first", b"second"}
    assert _staging_files(tmp_path) == []


def test_atomic_write_path_follows_destination_symlink(tmp_path: Path) -> None:
    target_dir = tmp_path / "target"
    link_dir = tmp_path / "link"
    target_dir.mkdir()
    link_dir.mkdir()
    target = target_dir / "report-target"
    target.write_text("original")
    link = link_dir / "report.xlsx"
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    staged_paths: list[Path] = []

    def serialize(staged: Path) -> None:
        staged_paths.append(staged)
        staged.write_text("replacement", encoding="utf-8")

    atomic_write_path(link, serialize)

    assert link.is_symlink()
    assert link.read_text() == "replacement"
    assert target.read_text() == "replacement"
    assert staged_paths[0].parent == target_dir
    assert staged_paths[0].suffix == ".xlsx"
    assert _staging_files(target_dir) == []


def test_atomic_write_path_preserves_symlink_target_on_failure(tmp_path: Path) -> None:
    target = tmp_path / "target.md"
    target.write_text("original")
    link = tmp_path / "report.md"
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    failure = RuntimeError("serializer failed")

    def fail(staged: Path) -> None:
        staged.write_text("partial", encoding="utf-8")
        raise failure

    with pytest.raises(RuntimeError) as exc_info:
        atomic_write_path(link, fail)

    assert exc_info.value is failure
    assert link.is_symlink()
    assert target.read_text() == "original"
    assert _staging_files(tmp_path) == []


def test_atomic_write_path_does_not_create_missing_parent(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "report.txt"

    with pytest.raises(FileNotFoundError):
        atomic_write_text(target, "content", encoding="utf-8")

    assert not target.parent.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits are not portable to Windows")
def test_atomic_write_path_preserves_existing_destination_mode(tmp_path: Path) -> None:
    target = tmp_path / "shared.txt"
    target.write_text("original")
    target.chmod(0o640)

    atomic_write_text(target, "replacement", encoding="utf-8")

    assert stat.S_IMODE(target.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits are not portable to Windows")
def test_atomic_write_path_new_destination_matches_direct_creation_mode(tmp_path: Path) -> None:
    direct = tmp_path / "direct.txt"
    target = tmp_path / "atomic.txt"
    direct.write_text("direct")

    atomic_write_text(target, "atomic", encoding="utf-8")

    assert stat.S_IMODE(target.stat().st_mode) == stat.S_IMODE(direct.stat().st_mode)
