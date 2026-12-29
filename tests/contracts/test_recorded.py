"""What the tool asks for and prints, kept as files, so that a change shows up in the review.

- `recorded/requests.txt`: the calls of each command to Adobe and to Notion. A call that is made
  twice, or once per suite in place of once per run, gives the right result and is only slower.
- `recorded/printed.txt`: the output of the commands that only print a fixed text.

To accept a change: RECORD=1 uv run pytest --no-cov tests/contracts/test_recorded.py, then read the diff."""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path

from aa_auto_sdr.core.exit_codes import ExitCode
from tests.contracts._harness import CLIENT_ACTIONS, RSID, RSID_2, Workspace
from tests.contracts.test_notion import NOTION_RUNS, run, start

RECORDED = Path(__file__).parent / "recorded"
# --help and --completion have tests of their own.
PRINTS = ("exit_codes", "notion_print_database_schema", "sample_config")
# Commands that take several suites, apart from --batch, which is in ACTIONS with two.
SEVERAL = {
    "stats": ("--stats", RSID, RSID_2),
    "inventory_summary": ("--inventory-summary", RSID, RSID_2),
    "watch": (RSID, RSID_2, "--watch", "--interval", "1h"),
}


def compare(name: str, text: str) -> None:
    path = RECORDED / name
    if os.environ.get("RECORD"):
        path.write_text(text, encoding="utf-8", newline="\n")
    assert path.read_text(encoding="utf-8").splitlines() == text.splitlines(), (
        f"{name} changed. If that is right, record it again: see the top of this file."
    )


def shown(calls: Counter[str]) -> str:
    return ", ".join(f"{name} {count}" for name, count in sorted(calls.items())) or "none"


def test_the_requests_of_each_command(ws: Workspace) -> None:
    lines = []
    runs = {name: tuple(ws.argv(name)) for name in CLIENT_ACTIONS}
    runs |= {f"{name}, 2 suites": argv for name, argv in SEVERAL.items()}
    for name, argv in sorted(runs.items()):
        ws.handle.reset_mock()
        result = ws.run([*argv], stdin="1\n")
        assert result.code == ExitCode.OK, result
        lines.append(f"{name}: {shown(Counter(call[0] for call in ws.handle.method_calls))}")
    for name in sorted(NOTION_RUNS):
        server, _ = start(ws, name)
        assert run(ws, name).code == ExitCode.OK
        calls = Counter(re.sub(r"/[^/]*\d[^/]*", "/ID", call.replace("/v1/", "/")) for call in server.calls)
        lines.append(f"{name}: {shown(calls)}")
    compare("requests.txt", "\n".join(lines) + "\n")


def test_the_text_of_each_command_that_only_prints(ws: Workspace) -> None:
    runs = {name: ws.argv(name) for name in PRINTS}
    runs |= {f"explain_exit_code {code.value}": ["--explain-exit-code", str(code.value)] for code in ExitCode}
    parts = []
    for name, argv in runs.items():
        result = ws.run(argv)
        assert result.code == ExitCode.OK, result
        parts.append(f"===== {name}\n{result.out}")
    compare("printed.txt", "\n".join(parts))
