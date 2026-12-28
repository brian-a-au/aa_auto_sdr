"""Helpers for text: a value that can be missing, and text that goes into a file name."""

from __future__ import annotations

import re

# Windows refuses these in a file name, or, for ":", writes the text where no
# folder listing shows it. They are refused or replaced everywhere, so that one
# identifier gives one file name on every system.
NOT_IN_A_FILE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def text_or(value: object, default: str) -> str:
    """`str(value)`, or `default` when the value is None.

    `str(row.get(key, default))` gives the text "None" for a key that is
    present and null, since the default counts only for a missing key."""
    return default if value is None else str(value)
