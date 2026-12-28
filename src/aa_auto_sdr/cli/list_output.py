"""Render a list of records to stdout, file, or stdout-pipe.

Three format paths:
  - implicit table (format_name=None) — fixed-width to stdout only
  - json — array of objects
  - csv — RFC4180 with UTF-8-BOM for files, no BOM for stdout

Honors output=None (stdout default), output=Path("-") (explicit stdout pipe),
output=Path(other) (file). Implicit table format rejects file output."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from aa_auto_sdr.cli._filters import check_filters
from aa_auto_sdr.core.atomic_io import atomic_write_text
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.stdout import write_stdout_exact
from aa_auto_sdr.output._helpers import csv_text, one_line, stringify_cell


def build_footer(records: list[dict[str, Any]]) -> list[str]:
    """Build per-record-per-component footer lines + a generic disclaimer.

    Reads each record's `fetch_status` field (a dict mapping plural component
    type names like "virtual_report_suites" / "classifications" to a dict
    `{status, expansion_level}`). Returns lines like
    `* <rsid> virtual_report_suites: fetch degraded` plus a closing disclaimer
    when at least one record has a non-healthy entry. Returns [] otherwise.

    Component types within a record are sorted alphabetically; the rsid prefix
    is omitted when the record has no `rsid` key. See spec §4.5.
    """
    lines: list[str] = []
    for r in records:
        fs = r.get("fetch_status") or {}
        for ct, meta in sorted(fs.items()):
            status = meta.get("status")
            if status == "degraded":
                reason = "fetch degraded"
            elif status == "partial":
                reason = f"fetch partial (expansion_level={meta.get('expansion_level')})"
            else:
                continue  # healthy (defensive — builder should have filtered)
            rsid = r.get("rsid", "")
            prefix = f"* {rsid} {ct}" if rsid else f"* {ct}"
            lines.append(f"{prefix}: {reason}")
    if lines:
        lines.append("* (counts marked with * may be inaccurate; see logs/SDR_*.log)")
    return lines


def annotate_cells(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For implicit-table rendering: rewrite annotated count cells to '<n> *'.

    Reads each record's `fetch_status` field; for each component_type listed,
    appends ' *' to that component's cell value (assumed to be a count).
    Returns a new list of dicts; original records are NOT mutated. Records
    without `fetch_status` pass through unchanged.

    The string-typed cell renders correctly under stats / list_output's
    fixed-width formatting via Python's :>N right-align spec. See spec §4.5.
    """
    out: list[dict[str, Any]] = []
    for r in records:
        fs = r.get("fetch_status") or {}
        if not fs:
            out.append(dict(r))  # shallow copy to avoid surprise mutations
            continue
        annotated = dict(r)
        for ct in fs:
            if ct in annotated:
                annotated[ct] = f"{annotated[ct]} *"
        out.append(annotated)
    return out


def _format_error(format_name: str | None, output: Path | None) -> str | None:
    """Why `render_records` cannot use this format and output, or None."""
    if format_name is None and output not in (None, Path("-")):
        return "implicit table format cannot be written to a file; use --format json or csv"
    if format_name not in (None, "json", "csv"):
        return f"unknown format {format_name!r}"
    return None


def reject_list_options(
    *,
    format_name: str | None,
    output: Path | None,
    sort_field: str | None = None,
    limit: int | None = None,
    sort_allowlist: tuple[str, ...] = (),
) -> int | None:
    """Print the error for options that the listing cannot use, before the sign-in.

    Returns the exit code, or None when the options are fine. The command
    without --sort and --limit leaves out the last three."""
    try:
        if sort_allowlist:
            check_filters(sort_field=sort_field or sort_allowlist[0], limit=limit, sort_field_allowlist=sort_allowlist)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr, flush=True)
        return ExitCode.USAGE.value
    if error := _format_error(format_name, output):
        print(f"error: {error}", file=sys.stderr, flush=True)
        return ExitCode.OUTPUT.value
    return None


def render_records(
    records: list[dict[str, Any]],
    *,
    format_name: str | None,
    output: Path | None,
    columns: list[str] | None,
    footers: list[str] | None = None,
) -> int:
    cols = columns if columns is not None else _derive_columns(records)

    is_pipe = output == Path("-")
    file_path = None if is_pipe else output

    if error := _format_error(format_name, output):
        print(f"error: {error}", file=sys.stderr, flush=True)
        return ExitCode.OUTPUT.value

    if format_name is None:
        # Implicit table — stdout only
        _print_table(records, cols)
        if footers:
            for line in footers:
                print(line)
        if not records:
            print("# 0 records", file=sys.stderr, flush=True)
        return ExitCode.OK.value

    if format_name == "json":
        body = json.dumps([_project(r, cols) for r in records], indent=2, default=str)
        if file_path is not None:
            target = file_path if file_path.suffix == ".json" else file_path.with_suffix(".json")
            if not _write_or_report(target, body + "\n", encoding="utf-8"):
                return ExitCode.OUTPUT.value
        else:
            print(body, flush=True)
        if not records:
            print("# 0 records", file=sys.stderr, flush=True)
        return ExitCode.OK.value

    body = csv_text([cols, *([r.get(c) for c in cols] for r in records)])
    if file_path is not None:
        target = file_path if file_path.suffix == ".csv" else file_path.with_suffix(".csv")
        if not _write_or_report(target, body, encoding="utf-8-sig"):
            return ExitCode.OUTPUT.value
    else:
        # No BOM for stdout; write the body as-is
        write_stdout_exact(body)
    if not records:
        print("# 0 records", file=sys.stderr, flush=True)
    return ExitCode.OK.value


def _derive_columns(records: list[dict[str, Any]]) -> list[str]:
    if not records:
        return []
    return list(records[0].keys())


def _project(record: dict[str, Any], cols: list[str]) -> dict[str, Any]:
    """Project record to columns, omitting keys absent from the record.

    Returns a dict with `cols` ordering for present keys only. Records that
    explicitly contain a key with value None still emit `c: None`; records
    that are silent on a key (key not in dict) skip it entirely.

    This honors the spec contract: optional fields like `fetch_status` (only
    populated for non-healthy records) appear in JSON output only when
    populated; absent in healthy-record dicts.
    """
    return {c: record[c] for c in cols if c in record}


def _print_table(records: list[dict[str, Any]], cols: list[str]) -> None:
    """Print a fixed-width table to stdout. Columns sized to widest cell."""
    if not cols:
        return
    str_rows = [{c: one_line(stringify_cell(r.get(c))) for c in cols} for r in records]
    widths = {c: max(len(c), max((len(row[c]) for row in str_rows), default=0)) for c in cols}
    header = "  ".join(c.ljust(widths[c]) for c in cols)
    sep = "  ".join("-" * widths[c] for c in cols)
    print(header)
    print(sep)
    for row in str_rows:
        print("  ".join(row[c].ljust(widths[c]) for c in cols))


def _write_or_report(path: Path, content: str, *, encoding: str) -> bool:
    """Write `content` to `path`; on failure print the error and return False (caller exits OUTPUT)."""
    try:
        _atomic_write_text(path, content, encoding=encoding)
    except OSError as exc:
        print(f"error: could not write {path}: {exc}", file=sys.stderr, flush=True)
        return False
    return True


def _atomic_write_text(path: Path, content: str, *, encoding: str) -> None:
    """Atomic file write that creates missing parent folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, content, encoding=encoding, newline="")
