"""Atomic JSON I/O. Writes go through a temp file + rename to avoid torn writes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def read_json(path: Path) -> Any:
    """Read and parse a JSON file. Raises FileNotFoundError or json.JSONDecodeError."""
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, payload: Any, *, indent: int = 2) -> None:
    """Write a JSON payload atomically. Creates parent dirs as needed.

    Keys are sorted so that snapshot files diff cleanly across captures.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            # One write of a json.dumps() string, not json.dump(): dump()
            # streams through the pure-Python encoder one token at a time,
            # while dumps() can use the C encoder. Same bytes either way.
            fh.write(json.dumps(payload, indent=indent, sort_keys=True, ensure_ascii=False))
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_text_atomic(path: Path, text: str) -> None:
    """Write `text` atomically as UTF-8, with its line ends exactly as given.

    Creates parent dirs as needed. Unlike `write_json`, no line end is
    translated on Windows, so the same text gives the same bytes everywhere.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
