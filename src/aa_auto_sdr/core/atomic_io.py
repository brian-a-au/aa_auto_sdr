"""Shared atomic file-output primitives."""

from __future__ import annotations

import errno
import io
import os
import secrets
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO

_STAGING_ATTEMPTS = 100


def _remove_staging_file(staged: Path) -> None:
    """Best-effort cleanup that never masks the write failure."""
    with suppress(OSError):
        staged.unlink(missing_ok=True)


def existing_mode_of(destination: Path) -> int | None:
    """The permission bits of the regular file at `destination`, or None when there is none."""
    try:
        destination_stat = destination.stat()
    except FileNotFoundError:
        return None
    return stat.S_IMODE(destination_stat.st_mode) if stat.S_ISREG(destination_stat.st_mode) else None


def _create_staging_path(destination: Path, *, suffix: str | None = None) -> Path:
    """Create and close a unique sibling file suitable for serialization."""
    existing_mode = existing_mode_of(destination)
    suffix = suffix or destination.suffix or ".tmp"
    prefix = f".{destination.stem}."
    for _ in range(_STAGING_ATTEMPTS):
        staged = destination.parent / f"{prefix}{secrets.token_hex(8)}{suffix}"
        try:
            fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o666)
        except FileExistsError:
            continue

        try:
            if existing_mode is not None:
                os.chmod(staged, existing_mode)
            os.close(fd)
        except BaseException:
            with suppress(OSError):
                os.close(fd)
            _remove_staging_file(staged)
            raise
        return staged

    raise FileExistsError(f"Unable to allocate staging file for {destination}")


@contextmanager
def write_errors(destination: Path) -> Iterator[None]:
    """Turn each way a write inside the block can fail into an OSError that names `destination`.

    The staging file behind it is not named, and text that is not valid Unicode is
    a failed write too, so a caller has one exception type to catch."""
    try:
        yield
    except UnicodeEncodeError as exc:
        raise OSError(errno.EILSEQ, str(exc), str(destination)) from exc
    except OSError as exc:
        if exc.errno is None:  # the text is a message of its own
            raise
        # OSError() picks the subclass that belongs to the number.
        raise OSError(exc.errno, exc.strerror, str(destination)) from exc


def atomic_write_path(destination: Path, serializer: Callable[[Path], None]) -> None:
    """Serialize to a sibling staging path, then atomically replace destination.

    The destination's parent must already exist. The staging path retains the
    destination suffix and is closed before ``serializer`` receives it.
    """
    # Direct writes historically followed output symlinks. Preserve that
    # successful-write behavior while staging beside the linked target so the
    # final replacement remains on the same filesystem.
    replacement = destination.resolve(strict=False) if os.path.islink(destination) else destination
    with write_errors(destination):
        staged = _create_staging_path(replacement, suffix=destination.suffix or ".tmp")
        try:
            serializer(staged)
            os.replace(staged, replacement)
        except BaseException:
            _remove_staging_file(staged)
            raise


def atomic_write_built(destination: Path, build: Callable[[IO[bytes]], None]) -> None:
    """Let a library write a file into memory, then write the bytes with :func:`atomic_write_path`.

    A library that writes to the path itself can leave the file open when it
    fails. Windows then refuses to delete the staging file, and it stays."""

    def write(staged: Path) -> None:
        buffer = io.BytesIO()
        build(buffer)
        staged.write_bytes(buffer.getbuffer())

    atomic_write_path(destination, write)


def atomic_write_text(
    destination: Path,
    content: str,
    *,
    encoding: str,
    errors: str | None = None,
    newline: str | None = None,
) -> None:
    """Write text through :func:`atomic_write_path` without creating parents.

    `encoding` has no default, so the type check finds a call that leaves it to the system."""

    def write(staged: Path) -> None:
        with staged.open("w", encoding=encoding, errors=errors, newline=newline) as handle:
            handle.write(content)

    atomic_write_path(destination, write)
