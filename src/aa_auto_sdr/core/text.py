"""Text from a value that can be missing."""

from __future__ import annotations


def text_or(value: object, default: str) -> str:
    """`str(value)`, or `default` when the value is None.

    `str(row.get(key, default))` gives the text "None" for a key that is
    present and null, since the default counts only for a missing key."""
    return default if value is None else str(value)
