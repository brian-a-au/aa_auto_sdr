"""Shared batch outcome accounting for sequential, parallel, and CLI paths."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from aa_auto_sdr.pipeline.models import RunResult


def quality_report_file(output_dir: Path, *, rsid: str, captured_at: datetime, fmt: str) -> Path:
    """Where a run writes the quality report of a suite. The dry-run preview lists the same path."""
    return output_dir / f"quality_report_{rsid}_{captured_at.strftime('%Y%m%dT%H%M%S')}.{fmt}"


def output_bytes(result: RunResult) -> int:
    """Sum output sizes, tolerating files removed since generation."""
    total = 0
    for path in result.outputs:
        try:
            total += os.path.getsize(path)
        except OSError:
            continue
    return total
