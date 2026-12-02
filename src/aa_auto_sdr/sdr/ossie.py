"""Apache Ossie model and portability report for one report suite.

Pure: an `SdrDocument` goes in and two plain dicts come out. Nothing is read
from Adobe and nothing is written to disk; `output/writers/ossie.py` does the
writing.

The model is description only. An Adobe Analytics component has no SQL table
behind it here, so no expression has `sql`. Every expression is a
`nonportable_dialects` entry in the `ADOBE_ANALYTICS` dialect, and every
Adobe-only property is under `nonportable_extensions` with the same token.

`cja_auto_sdr` writes the same format. The two tools share no code, but the
naming rule, the key names and the report shape here are kept the same as
there on purpose.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

MAX_NAME_LENGTH = 128
_FALLBACK = "component"
_NON_LETTER_PREFIX = "c_"
_NOT_ALLOWED = re.compile(r"[^a-z0-9_]+")
_UNDERSCORES = re.compile(r"_+")


def slugify(adobe_id: str) -> str:
    """Return the identifier form of one Adobe ID (`variables/evar1` -> `evar1`).

    The part after the last `/` is lower-cased, every run of other characters
    becomes one `_`, and a name that does not start with a letter gets the
    prefix `c_`. An ID with no usable character gives `component`.
    """
    tail = str(adobe_id).rstrip("/").rsplit("/", 1)[-1].lower()
    slug = _UNDERSCORES.sub("_", _NOT_ALLOWED.sub("_", tail)).strip("_")
    if not slug:
        return _FALLBACK
    if not ("a" <= slug[0] <= "z"):
        slug = _NON_LETTER_PREFIX + slug
    return slug[:MAX_NAME_LENGTH].rstrip("_")


def assign_names(adobe_ids: Iterable[str]) -> dict[str, str]:
    """Give every Adobe ID in one name space a unique name.

    IDs are handled in sorted order, so the result never depends on input
    order. The first ID of a slug keeps the slug. Once every plain slug is
    given out, each remaining ID gets `_2`, `_3` and so on, skipping any name
    already in use, and the slug is cut so the name stays within 128
    characters.
    """
    ordered = sorted({str(adobe_id) for adobe_id in adobe_ids})
    slugs = {adobe_id: slugify(adobe_id) for adobe_id in ordered}

    names: dict[str, str] = {}
    taken: set[str] = set()
    waiting: list[str] = []
    for adobe_id in ordered:
        slug = slugs[adobe_id]
        if slug in taken:
            waiting.append(adobe_id)
        else:
            taken.add(slug)
            names[adobe_id] = slug

    for adobe_id in waiting:
        slug = slugs[adobe_id]
        number = 2
        while True:
            suffix = f"_{number}"
            candidate = slug[: MAX_NAME_LENGTH - len(suffix)].rstrip("_") + suffix
            if candidate not in taken:
                break
            number += 1
        taken.add(candidate)
        names[adobe_id] = candidate
    return names
