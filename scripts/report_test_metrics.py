"""Read the coverage and the test count from saved pytest output.

Writes a table for the step summary, and `coverage=` and `tests=` lines that
the update-badges workflow reads. Prints a warning and writes no metrics when
one of the two values is missing, and exits 0, since the tests have passed.

Usage: report_test_metrics.py PYTEST_OUTPUT COLLECT_OUTPUT --summary FILE --metrics FILE"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


def parse(pytest_output: str, collect_output: str) -> tuple[int | None, int | None]:
    """(coverage percent, number of tests), None for a value that is not there."""
    # The last row of the coverage table: `TOTAL  9200  12  99%`. A decimal is cut off.
    coverage = re.search(r"^TOTAL\s.*?(\d+)(?:\.\d+)?%\s*$", pytest_output, re.MULTILINE)
    # `pytest -q` with coverage prints no `N passed` line, so the count comes from --collect-only.
    tests = re.search(r"(\d+) tests? collected", collect_output)
    return (int(coverage.group(1)) if coverage else None, int(tests.group(1)) if tests else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pytest_output", type=Path)
    parser.add_argument("collect_output", type=Path)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--metrics", type=Path, required=True)
    args = parser.parse_args(argv)
    coverage, tests = parse(
        args.pytest_output.read_text(encoding="utf-8", errors="replace"),
        args.collect_output.read_text(encoding="utf-8", errors="replace"),
    )
    if coverage is None or tests is None:
        print(f"::warning::Could not read the coverage ({coverage}) or the test count ({tests}) from the pytest output")
        table = "_Could not read the metrics from the pytest output. See the run log._\n"
    else:
        table = f"| Metric | Value |\n|---|---|\n| Coverage | **{coverage}%** |\n| Tests collected | **{tests}** |\n"
        args.metrics.write_text(f"coverage={coverage}\ntests={tests}\n", encoding="utf-8")
    with args.summary.open("a", encoding="utf-8") as handle:
        handle.write(f"## Test metrics\n\n{table}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
