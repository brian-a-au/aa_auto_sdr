"""Atomic JSON I/O. Writes go through a temp file + rename to avoid torn writes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from aa_auto_sdr.core.atomic_io import atomic_write_text


def read_json(path: Path) -> Any:
    """Read and parse a JSON file. Raises FileNotFoundError or json.JSONDecodeError."""
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, payload: Any, *, indent: int = 2, private: bool = True) -> None:
    """Write a JSON payload atomically. Creates parent dirs as needed.

    Keys are sorted so that snapshot files diff cleanly across captures.

    A private file, e.g. a profile or a snapshot, always gets mode 0600. With
    `private=False` a new file follows the umask and a rewrite keeps the mode
    of the file it replaces, like every other report format.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if not private:
        text = json.dumps(payload, indent=indent, sort_keys=True, ensure_ascii=False)
        atomic_write_text(path, text + "\n", encoding="utf-8")
        return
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
