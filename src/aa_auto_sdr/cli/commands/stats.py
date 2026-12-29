"""--stats handler: per-RSID component counts.

Lighter than --describe-reportsuite — only counts, no metadata. Lists every
visible RSID when no positional arg is given."""

from __future__ import annotations

import json
import logging
import sys
import time
from typing import Any

from aa_auto_sdr.api import fetch
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.report_suite_index import ReportSuiteIndex
from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.cli.list_output import build_footer
from aa_auto_sdr.core import credentials
from aa_auto_sdr.core.exceptions import (
    AmbiguousMatchError,
    ApiError,
    AuthError,
    ConfigError,
    ReportSuiteNotFoundError,
)
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output._helpers import one_line

logger = logging.getLogger(__name__)

_VALID_FORMATS = ("table", "json")


def run(
    *,
    rsids: list[str],
    profile: str | None,
    format_name: str | None,
    retry_policy: RetryPolicy | None = None,
    name_match: fetch.NameMatchStrategy = "insensitive",  # v1.9.0
) -> int:
    started_ms = time.monotonic()
    logger.info("command_start command=stats", extra={"command": "stats"})
    exit_code = ExitCode.GENERIC.value
    try:
        fmt = format_name or "table"
        if fmt not in _VALID_FORMATS:
            print(
                f"error: --stats format must be json|table (got '{fmt}')",
                flush=True,
                file=sys.stderr,
            )
            exit_code = ExitCode.OUTPUT.value
            return exit_code

        try:
            creds = credentials.resolve(profile=profile)
        except ConfigError as exc:
            print(credentials.error_line(exc), flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code

        try:
            client = AaClient.from_credentials(creds, retry_policy=retry_policy)
        except AuthError as exc:
            print(f"auth error: {exc}", flush=True, file=sys.stderr)
            exit_code = ExitCode.AUTH.value
            return exit_code
        except ApiError as exc:
            # The company check failed without showing missing access: no answer
            # after the retries, or ProductCheckFailedError for a lasting 429 or
            # 5xx, another status, or an answer the tool cannot read.
            print(f"api error: {exc}", flush=True, file=sys.stderr)
            exit_code = ExitCode.API.value
            return exit_code

        # Resolve identifiers (or list all visible RSes when none given).
        canonical: list[str] = []
        names: dict[str, str] = {}  # filled by the full listing, so no suite is looked up again
        preloaded_suites: Any = None
        if rsids:
            try:
                preloaded_suites = fetch.fetch_report_suites_raw(client)
                if len(rsids) > 1:
                    preloaded_suites = ReportSuiteIndex(preloaded_suites)
            except Exception:  # best-effort; any failure falls back to per-identifier fetch
                preloaded_suites = None
            for ident in rsids:
                try:
                    resolved, _ = fetch.resolve_rsid(
                        client, ident, name_match=name_match, preloaded_suites=preloaded_suites
                    )
                    canonical.extend(rs for rs in resolved if rs not in canonical)
                except AmbiguousMatchError as exc:
                    print(
                        f"error: identifier '{ident}' is ambiguous; matched {len(exc.candidates)} report suites:",
                        file=sys.stderr,
                    )
                    for cand_rsid, cand_name in exc.candidates:
                        print(f"  - {cand_rsid}  ({cand_name})", file=sys.stderr)
                    print(
                        "Use a more specific identifier or pass `--name-match exact` (or the rsid directly).",
                        file=sys.stderr,
                    )
                    exit_code = ExitCode.NOT_FOUND.value
                    return exit_code
                except ReportSuiteNotFoundError as exc:
                    print(f"error: {exc}", flush=True, file=sys.stderr)
                    exit_code = ExitCode.NOT_FOUND.value
                    return exit_code
                except ApiError as exc:
                    print(f"api error: {exc}", flush=True, file=sys.stderr)
                    exit_code = ExitCode.API.value
                    return exit_code
        else:
            try:
                names = {s.rsid: s.name or s.rsid for s in fetch.fetch_report_suite_summaries(client)}
                canonical = list(names)
            except ApiError as exc:
                print(f"api error: {exc}", flush=True, file=sys.stderr)
                exit_code = ExitCode.API.value
                return exit_code

        from aa_auto_sdr.api.vrs_source import VrsSource

        vrs_source = VrsSource(client)
        rows: list[dict[str, Any]] = []
        for r in canonical:
            try:
                if r in names:
                    name = names[r]
                elif preloaded_suites is not None:
                    name = fetch.fetch_report_suite(client, r, preloaded_suites=preloaded_suites).name
                else:
                    name = fetch.fetch_report_suite(client, r).name
                vrs_outcome = fetch.fetch_virtual_report_suites(client, r, count_only=True, source=vrs_source)
                cls_outcome = fetch.fetch_classification_datasets(client, r, count_only=True)
                counts = {
                    "dimensions": len(fetch.fetch_dimensions(client, r)),
                    "metrics": len(fetch.fetch_metrics(client, r)),
                    "segments": len(fetch.fetch_segments(client, r)),
                    "calculated_metrics": len(fetch.fetch_calculated_metrics(client, r)),
                    "virtual_report_suites": len(vrs_outcome.data),
                    "classifications": len(cls_outcome.data),
                }
                fetch_status: dict[str, dict[str, Any]] = {}
                if vrs_outcome.status != "healthy":
                    fetch_status["virtual_report_suites"] = {
                        "status": vrs_outcome.status,
                        "expansion_level": vrs_outcome.expansion_level,
                    }
                if cls_outcome.status != "healthy":
                    fetch_status["classifications"] = {
                        "status": cls_outcome.status,
                        "expansion_level": cls_outcome.expansion_level,
                    }
                row: dict[str, Any] = {"rsid": r, "name": name, "counts": counts}
                if fetch_status:
                    row["fetch_status"] = fetch_status
                rows.append(row)
            except ReportSuiteNotFoundError as exc:
                print(f"error: {exc}", flush=True, file=sys.stderr)
                exit_code = ExitCode.NOT_FOUND.value
                return exit_code
            except ApiError as exc:
                print(f"api error on {r}: {exc}", flush=True, file=sys.stderr)
                exit_code = ExitCode.API.value
                return exit_code

        if fmt == "json":
            sys.stdout.write(json.dumps(rows, sort_keys=True, indent=2) + "\n")
        else:
            _print_table(rows)
        exit_code = ExitCode.OK.value
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=stats exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "stats",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def _print_table(rows: list[dict[str, Any]]) -> None:
    # Size the first column to the longest ID, so the counts stay aligned.
    width = max([24, *(len(r["rsid"]) for r in rows)])
    header = f"{'RSID':<{width}}  {'NAME':<30}  {'DIM':>5}  {'MET':>5}  {'SEG':>5}  {'CALC':>5}  {'VRS':>5}  {'CLS':>5}"
    print(header)
    for r in rows:
        c = r["counts"]
        fs = r.get("fetch_status") or {}
        # Build a copy of counts with asterisk markers for non-healthy components.
        cells: dict[str, Any] = dict(c)
        for ct in fs:
            if ct in cells:
                cells[ct] = f"{cells[ct]} *"
        name = one_line(r.get("name") or "")[:30]
        print(
            f"{r['rsid']:<{width}}  {name:<30}  {cells['dimensions']:>5}  {cells['metrics']:>5}  "
            f"{cells['segments']:>5}  {cells['calculated_metrics']:>5}  "
            f"{cells['virtual_report_suites']:>5}  {cells['classifications']:>5}",
        )
    # Footer: derived from each row's fetch_status field via the shared helper.
    footer = build_footer(rows)
    if footer:
        print()  # blank line separates table from footer
        for line in footer:
            print(line)
