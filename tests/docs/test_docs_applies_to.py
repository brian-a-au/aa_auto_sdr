"""The "Applies to" column of the flag tables names no command that ignores the flag."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from tests.contracts._flags import _BATCH, IGNORED, options
from tests.docs._markdown import USER_DOCS, read, rel

# A word of the column -> forms in tests/contracts/_flags.py. One of them has to use the flag.
COMMANDS: dict[str, tuple[str, ...]] = {
    "generate": ("generate", "generate_stdout", "generate_notion"),
    "batch": ("batch",),
    "list": ("list_metrics", "list_reportsuites"),
    "stats": ("stats",),
    "inventory": ("inventory_summary",),
    "diff": ("diff",),
    "trending": ("trending_window",),
    "watch": ("watch", "watch_notion"),
    "snapshot": ("list_snapshots", "prune_snapshots"),
}


def problems(text: str) -> Iterator[str]:
    column = None
    for line in text.splitlines():
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
        if "Applies to" in cells:
            column = cells.index("Applies to")
        elif not cells:
            column = None
        elif column is not None and len(cells) > column:
            where = cells[column].lower()
            everywhere = bool(re.match(r"all\b(?! \()", where))  # "All (when needed)" makes no promise
            named = [w for w in COMMANDS if everywhere or re.search(rf"\b{w}\b", where)]
            for flag in set(re.findall(r"--[a-z-]+", cells[0])) & options().keys() - _BATCH:
                ignoring = [w for w in named if all(flag in IGNORED[form] for form in COMMANDS[w])]
                if ignoring:
                    yield f"{flag} is said to apply to {cells[column]!r}, and is ignored by: {', '.join(ignoring)}"


def test_no_flag_table_names_a_command_that_ignores_the_flag() -> None:
    found = [f"{rel(path)}: {problem}" for path in USER_DOCS for problem in problems(read(path))]
    assert not found, "Name the commands that use the flag:\n" + "\n".join(found)
    assert sum("| Applies to |" in read(path) for path in USER_DOCS) >= 2


@pytest.mark.parametrize(
    ("row", "wrong"),
    [
        ("| `--run-summary-json PATH \\| -` | All |", True),
        ("| `--filter STR` | Generate |", True),
        ("| `--run-summary-json PATH \\| -` | Generate/Batch |", False),
        ("| `--log-level` | All |", False),
        ("| `--profile NAME` | All (when needed) |", False),
    ],
)
def test_a_wrong_row_is_reported(row: str, wrong: bool) -> None:
    assert bool(list(problems(f"| Flag | Applies to |\n|---|---|\n{row}"))) == wrong
