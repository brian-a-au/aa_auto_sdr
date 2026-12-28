"""Discovery command handlers: --list-reportsuites, --list-virtual-reportsuites.

Both call into the AA SDK, normalize the response shape, run filter/sort/limit,
and render via list_output."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any

from aa_auto_sdr.api import fetch
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.cli._filters import apply_filters
from aa_auto_sdr.cli.list_output import reject_list_options, render_records
from aa_auto_sdr.core import credentials
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    ApiError,
    AuthError,
    ConfigError,
)
from aa_auto_sdr.core.exit_codes import ExitCode

logger = logging.getLogger(__name__)

_REPORTSUITES_SORT_ALLOWLIST = ("rsid", "name")
_VRS_SORT_ALLOWLIST = ("id", "name", "parent_rsid")


def _resolve_output(output: str | None) -> Path | None:
    if output is None:
        return None
    if output == "-":
        return Path("-")
    return Path(output)


def run_list_reportsuites(
    *,
    profile: str | None,
    format_name: str | None,
    output: str | None,
    name_filter: str | None,
    name_exclude: str | None,
    sort_field: str | None,
    limit: int | None,
    retry_policy: RetryPolicy | None = None,
) -> int:
    """List all report suites visible to the org."""
    started_ms = time.monotonic()
    logger.info(
        "command_start command=list_reportsuites",
        extra={"command": "list_reportsuites"},
    )
    exit_code = ExitCode.GENERIC.value
    try:
        refused = reject_list_options(
            format_name=format_name,
            output=_resolve_output(output),
            sort_field=sort_field,
            limit=limit,
            sort_allowlist=_REPORTSUITES_SORT_ALLOWLIST,
        )
        if refused is not None:
            exit_code = refused
            return exit_code

        try:
            creds = credentials.resolve(profile=profile)
        except ConfigError as e:
            print(credentials.error_line(e), flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code

        try:
            client = AaClient.from_credentials(creds, retry_policy=retry_policy)
        except AuthError as e:
            print(f"auth error: {e}", flush=True, file=sys.stderr)
            exit_code = ExitCode.AUTH.value
            return exit_code
        except ApiError as e:
            # The company check failed without showing missing access: no answer
            # after the retries, or ProductCheckFailedError for a lasting 429 or
            # 5xx, another status, or an answer the tool cannot read.
            print(f"api error: {e}", flush=True, file=sys.stderr)
            exit_code = ExitCode.API.value
            return exit_code

        try:
            summaries = fetch.fetch_report_suite_summaries(client)
        except ApiError as e:
            print(f"api error: {e}", flush=True, file=sys.stderr)
            exit_code = ExitCode.API.value
            return exit_code
        except AaAutoSdrError as e:
            print(f"error: {e}", flush=True, file=sys.stderr)
            exit_code = e.exit_code.value
            return exit_code
        # Convert to dicts for the existing renderer (which expects dict-shaped rows).
        suites = [{"rsid": s.rsid, "name": s.name or ""} for s in summaries]

        exit_code = _render_with_filters(
            suites,
            sort_allowlist=_REPORTSUITES_SORT_ALLOWLIST,
            format_name=format_name,
            output=output,
            name_filter=name_filter,
            name_exclude=name_exclude,
            sort_field=sort_field,
            limit=limit,
            columns=["rsid", "name"],
        )
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=list_reportsuites exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "list_reportsuites",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def run_list_virtual_reportsuites(
    *,
    profile: str | None,
    format_name: str | None,
    output: str | None,
    name_filter: str | None,
    name_exclude: str | None,
    sort_field: str | None,
    limit: int | None,
    retry_policy: RetryPolicy | None = None,
) -> int:
    """List all virtual report suites."""
    started_ms = time.monotonic()
    logger.info(
        "command_start command=list_virtual_reportsuites",
        extra={"command": "list_virtual_reportsuites"},
    )
    exit_code = ExitCode.GENERIC.value
    try:
        refused = reject_list_options(
            format_name=format_name,
            output=_resolve_output(output),
            sort_field=sort_field,
            limit=limit,
            sort_allowlist=_VRS_SORT_ALLOWLIST,
        )
        if refused is not None:
            exit_code = refused
            return exit_code

        try:
            creds = credentials.resolve(profile=profile)
        except ConfigError as e:
            print(credentials.error_line(e), flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code

        try:
            client = AaClient.from_credentials(creds, retry_policy=retry_policy)
        except AuthError as e:
            print(f"auth error: {e}", flush=True, file=sys.stderr)
            exit_code = ExitCode.AUTH.value
            return exit_code
        except ApiError as e:
            # The company check failed without showing missing access: no answer
            # after the retries, or ProductCheckFailedError for a lasting 429 or
            # 5xx, another status, or an answer the tool cannot read.
            print(f"api error: {e}", flush=True, file=sys.stderr)
            exit_code = ExitCode.API.value
            return exit_code

        try:
            summaries = fetch.fetch_virtual_report_suite_summaries(client)
        except ApiError as e:
            print(f"api error: {e}", flush=True, file=sys.stderr)
            exit_code = ExitCode.API.value
            return exit_code
        except AaAutoSdrError as e:
            print(f"error: {e}", flush=True, file=sys.stderr)
            exit_code = e.exit_code.value
            return exit_code
        # Convert to dicts for the existing renderer (which expects dict-shaped rows).
        normalized = [{"id": s.id, "name": s.name or "", "parent_rsid": s.parent_rsid} for s in summaries]

        exit_code = _render_with_filters(
            normalized,
            sort_allowlist=_VRS_SORT_ALLOWLIST,
            format_name=format_name,
            output=output,
            name_filter=name_filter,
            name_exclude=name_exclude,
            sort_field=sort_field,
            limit=limit,
            columns=["id", "name", "parent_rsid"],
        )
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=list_virtual_reportsuites exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "list_virtual_reportsuites",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def _render_with_filters(
    records: list[dict[str, Any]],
    *,
    sort_allowlist: tuple[str, ...],
    format_name: str | None,
    output: str | None,
    name_filter: str | None,
    name_exclude: str | None,
    sort_field: str | None,
    limit: int | None,
    columns: list[str],
) -> int:
    """Apply filters, then render. Catches ValueError from apply_filters."""
    chosen_sort = sort_field or sort_allowlist[0]
    try:
        filtered = apply_filters(
            records,
            name_filter=name_filter,
            name_exclude=name_exclude,
            sort_field=chosen_sort,
            limit=limit,
            sort_field_allowlist=sort_allowlist,
        )
    except ValueError as e:
        print(f"error: {e}", flush=True, file=sys.stderr)
        return ExitCode.USAGE.value

    return render_records(
        filtered,
        format_name=format_name,
        output=_resolve_output(output),
        columns=columns,
    )
