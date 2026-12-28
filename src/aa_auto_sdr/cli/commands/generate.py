"""generate command: resolve creds → build client → run single pipeline."""

from __future__ import annotations

import json as _json
import logging
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aa_auto_sdr.api import fetch
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.api.vrs_source import VrsSource
from aa_auto_sdr.cli.commands._generation import (
    RunRecord,
    SnapshotPlan,
    check_options,
    emit_pipe_or_print,
    emit_timings_if_enabled,
    git_failure,
    label_and_code,
    print_ambiguous_match,
    print_planned_files,
    resolve_credentials,
    resolve_formats,
    resolve_prune_policy,
    sign_in,
)
from aa_auto_sdr.core import timings
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    AmbiguousMatchError,
    ApiError,
    OutputError,
    ReportSuiteNotFoundError,
    SnapshotError,
)
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.output.error_envelope import emit_error_envelope
from aa_auto_sdr.pipeline import single
from aa_auto_sdr.sdr.builder import ComponentFilter, build_sdr
from aa_auto_sdr.sdr.definitions import enrich_payload
from aa_auto_sdr.sdr.quality import QualityReportFormat, QualityRules, SeverityLevel

if TYPE_CHECKING:
    from aa_auto_sdr.pipeline.models import RunResult
    from aa_auto_sdr.sdr.document import SdrDocument

logger = logging.getLogger(__name__)


def run(
    *,
    rsid: str,
    output_dir: Path,
    format_name: str,
    profile: str | None,
    snapshot: bool = False,
    auto_snapshot: bool = False,
    auto_prune: bool = False,
    keep_last: int | None = None,
    keep_since: str | None = None,
    metrics_only: bool = False,  # v1.2
    dimensions_only: bool = False,  # v1.2
    dry_run: bool = False,  # v1.2 — preview-only; no component fetch, no writes
    open_after: bool = False,  # v1.2 — open first output in OS default app
    assume_yes: bool = False,  # v1.2; accepted for parity, not currently consumed
    show_timings: bool = False,  # v1.2.1
    run_summary_json: str | None = None,  # v1.2.1
    retry_policy: RetryPolicy | None = None,  # v1.7.0 — shared retry budget
    audit_naming: bool = False,  # v1.9.0
    flag_stale: bool = False,  # v1.9.0
    name_match: fetch.NameMatchStrategy = "insensitive",  # v1.9.0
    fail_on_quality: str | None = None,  # v1.12.0
    quality_report: QualityReportFormat | None = None,  # v1.12.0
    quality_rules: QualityRules | None = None,
    git_commit: bool = False,  # v1.15.0
    git_push: bool = False,  # v1.15.0
    git_message: str | None = None,  # v1.15.0
    template_path: Path | None = None,  # v1.16.0
    template_organization: str | None = None,  # v1.16.0
    snapshot_dir: Path | None = None,  # resolved by CLI boundary
    notion_force_new: bool = False,  # v1.18.0
    notion_registry_database: str | None = None,  # v1.19.0
    no_notion_registry: bool = False,  # v1.19.0
    notion_company: str | None = None,  # v1.20.0
) -> int:
    """Pattern 9B.1 wrapper: emit command_start/command_complete around the
    real body in ``_run_impl`` so all the existing early returns flow
    through without restructuring."""
    started_ms = time.monotonic()
    logger.info("command_start command=generate", extra={"command": "generate"})
    exit_code = ExitCode.GENERIC.value
    try:
        exit_code = _run_impl(
            rsid=rsid,
            output_dir=output_dir,
            format_name=format_name,
            profile=profile,
            snapshot=snapshot,
            auto_snapshot=auto_snapshot,
            auto_prune=auto_prune,
            keep_last=keep_last,
            keep_since=keep_since,
            metrics_only=metrics_only,
            dimensions_only=dimensions_only,
            dry_run=dry_run,
            open_after=open_after,
            assume_yes=assume_yes,
            show_timings=show_timings,
            run_summary_json=run_summary_json,
            retry_policy=retry_policy,
            audit_naming=audit_naming,
            flag_stale=flag_stale,
            name_match=name_match,
            fail_on_quality=fail_on_quality,
            quality_report=quality_report,
            quality_rules=quality_rules,
            git_commit=git_commit,
            git_push=git_push,
            git_message=git_message,
            template_path=template_path,
            template_organization=template_organization,
            snapshot_dir=snapshot_dir,
            notion_force_new=notion_force_new,
            notion_registry_database=notion_registry_database,
            no_notion_registry=no_notion_registry,
            notion_company=notion_company,
        )
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=generate exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "generate",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def _run_impl(
    *,
    rsid: str,
    output_dir: Path,
    format_name: str,
    profile: str | None,
    snapshot: bool = False,
    auto_snapshot: bool = False,
    auto_prune: bool = False,
    keep_last: int | None = None,
    keep_since: str | None = None,
    metrics_only: bool = False,
    dimensions_only: bool = False,
    dry_run: bool = False,
    open_after: bool = False,
    assume_yes: bool = False,  # noqa: ARG001 — accepted for parity, not currently consumed
    show_timings: bool = False,
    run_summary_json: str | None = None,
    retry_policy: RetryPolicy | None = None,
    audit_naming: bool = False,  # v1.9.0
    flag_stale: bool = False,  # v1.9.0
    name_match: fetch.NameMatchStrategy = "insensitive",  # v1.9.0
    fail_on_quality: str | None = None,  # v1.12.0
    quality_report: QualityReportFormat | None = None,  # v1.12.0
    quality_rules: QualityRules | None = None,
    git_commit: bool = False,  # v1.15.0
    git_push: bool = False,  # v1.15.0
    git_message: str | None = None,  # v1.15.0
    template_path: Path | None = None,  # v1.16.0
    template_organization: str | None = None,  # v1.16.0
    snapshot_dir: Path | None = None,  # resolved by CLI boundary
    notion_force_new: bool = False,  # v1.18.0
    notion_registry_database: str | None = None,  # v1.19.0
    no_notion_registry: bool = False,  # v1.19.0
    notion_company: str | None = None,  # v1.20.0
) -> int:
    started_at = datetime.now(UTC)
    severity = SeverityLevel(fail_on_quality) if fail_on_quality else None

    if show_timings:
        timings.clear()
        timings.enable()

    is_pipe = output_dir == Path("-")
    snapshots = SnapshotPlan(
        # --git-commit implies a snapshot.
        folder=snapshot_dir if snapshot or auto_snapshot or git_commit else None,
        git_commit=git_commit,
        git_push=git_push,
        git_message=git_message,
        auto_prune=auto_prune,
        keep_last=keep_last,
        keep_since=keep_since,
    )

    bad_option = check_options(
        is_pipe=is_pipe,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        quality_report=quality_report,
        dry_run=dry_run,
        snapshots=snapshots,
    )
    if bad_option is not None:
        return bad_option.value

    creds = resolve_credentials(profile, is_pipe=is_pipe)
    if creds is None:
        return ExitCode.CONFIG.value

    formats = resolve_formats(format_name, template_path=template_path, is_pipe=is_pipe)
    if formats is None:
        return ExitCode.OUTPUT.value

    client = sign_in(AaClient, creds, retry_policy=retry_policy, is_pipe=is_pipe)
    if isinstance(client, ExitCode):
        emit_timings_if_enabled(show_timings=show_timings)
        return client.value

    # resolve_rsid fills this with the listing it fetches, so each build below
    # reads its report suite row from it instead of listing again.
    listing: list[dict[str, Any]] = []
    rsids = _resolve_rsids(client, rsid, name_match=name_match, listing=listing, is_pipe=is_pipe)
    if isinstance(rsids, ExitCode):
        emit_timings_if_enabled(show_timings=show_timings)
        return rsids.value

    captured_at = datetime.now(UTC)
    record = RunRecord(
        started_at=started_at,
        profile=profile,
        run_summary_json=run_summary_json,
        show_timings=show_timings,
        is_pipe=is_pipe,
        formats=formats,
    )

    if dry_run:
        return _preview(
            record,
            rsids,
            output_dir=output_dir,
            captured_at=captured_at,
            snapshots=snapshots,
            quality_report=quality_report,
        )

    component_filter = ComponentFilter.from_args(metrics_only=metrics_only, dimensions_only=dimensions_only)
    report_suites = listing or None
    # One VRS listing for every matched suite. A single match has nothing to share.
    vrs_source = VrsSource(client) if len(rsids) > 1 else None

    if is_pipe:

        def build(canonical_rsid: str) -> SdrDocument:
            return build_sdr(
                client,
                canonical_rsid,
                captured_at=captured_at,
                tool_version=__version__,
                component_filter=component_filter,
                audit_naming=audit_naming,
                flag_stale=flag_stale,
                fail_on_quality=severity,
                quality_rules=quality_rules,
                vrs_source=vrs_source,
                report_suites=report_suites,
            )

        return _run_to_stdout(record, rsids, build=build, snapshots=snapshots, quality_gate=severity is not None)

    def run_one(canonical_rsid: str) -> RunResult:
        return single.run_single(
            client=client,
            rsid=canonical_rsid,
            formats=formats,
            output_dir=output_dir,
            captured_at=captured_at,
            tool_version=__version__,
            snapshot_dir=snapshots.folder,
            component_filter=component_filter,
            audit_naming=audit_naming,
            flag_stale=flag_stale,
            fail_on_quality=severity,
            quality_report=quality_report,
            quality_rules=quality_rules,
            vrs_source=vrs_source,
            report_suites=report_suites,
            git_commit=git_commit,
            git_push=git_push,
            git_message=git_message,
            template_path=template_path,
            template_organization=template_organization,
            notion_force_new=notion_force_new,
            notion_registry_database=notion_registry_database,
            no_notion_registry=no_notion_registry,
            notion_company=notion_company,
        )

    return _run_to_files(
        record,
        rsids,
        run_one=run_one,
        snapshots=snapshots,
        quality_gate=severity is not None,
        open_after=open_after,
    )


def _resolve_rsids(
    client: AaClient,
    identifier: str,
    *,
    name_match: fetch.NameMatchStrategy,
    listing: list[dict[str, Any]],
    is_pipe: bool,
) -> list[str] | ExitCode:
    """The RSIDs that `identifier` matches, or the exit code after printing the error.

    Fills `listing` with the report suite listing when the lookup fetches it."""
    try:
        with timings.Timer("resolve"):
            rsids, was_name_lookup = fetch.resolve_rsid(client, identifier, name_match=name_match, listing_out=listing)
    except AmbiguousMatchError as e:
        if is_pipe:
            # Pipe-path failures are one JSON envelope on stderr, like every
            # other error on this path. The candidates go into the message so
            # a caller can retry with one.
            listed = ", ".join(f"{cand_rsid} ({cand_name})" for cand_rsid, cand_name in e.candidates)
            emit_error_envelope(AmbiguousMatchError(f"{e}: {listed}", e.candidates), ExitCode.NOT_FOUND.value)
            return ExitCode.NOT_FOUND
        print_ambiguous_match(identifier, e)
        return ExitCode.NOT_FOUND
    except (ReportSuiteNotFoundError, ApiError) as e:
        label, code = label_and_code(e)
        emit_pipe_or_print(is_pipe=is_pipe, exc=e, message=f"{label}: {e}", exit_code=code.value)
        return code

    # The elif/else prints from earlier versions are removed; rsid_resolved
    # INFO covers them. The multi-name match is still printed for users.
    if not is_pipe and was_name_lookup and len(rsids) > 1:
        print(f"{identifier!r} matches {len(rsids)} report suites: {', '.join(rsids)}")
    logger.info(
        "rsid_resolved rsid=%s was_name_lookup=%s",
        rsids[0],
        was_name_lookup,
        extra={"rsid": rsids[0]},
    )
    return rsids


def _preview(
    record: RunRecord,
    rsids: list[str],
    *,
    output_dir: Path,
    captured_at: datetime,
    snapshots: SnapshotPlan,
    quality_report: QualityReportFormat | None,
) -> int:
    """Preview-only path (v1.2): credentials resolved + auth round-trip done +
    RSID resolved → list what would be written and exit. No component
    fetches (the heavy AA calls), no file writes, no snapshot writes."""
    print_planned_files(
        rsids,
        record.formats,
        output_dir=output_dir,
        captured_at=captured_at,
        snapshot_folder=snapshots.folder,
        quality_report=quality_report,
    )
    print("(no files were written; remove --dry-run to execute)", flush=True)
    for rsid in rsids:
        record.add(rsid)
    return ExitCode.OK.value if record.close() is None else ExitCode.OUTPUT.value


def _run_to_stdout(
    record: RunRecord,
    rsids: list[str],
    *,
    build: Callable[[str], SdrDocument],
    snapshots: SnapshotPlan,
    quality_gate: bool,
) -> int:
    """`--output -`: build every suite, then print one JSON value.

    The value is one object for one RSID and an array for a multi-match.
    Every error is one JSON envelope on stderr, and a suite that fails before
    the print leaves stdout empty."""

    def stop(rsid: str, exc: AaAutoSdrError, *, name: str | None = None) -> int:
        _, code = label_and_code(exc)
        record.add(rsid, name=name, error=str(exc))
        record.close()  # first, because the envelope is the last line on stderr
        emit_error_envelope(exc, code.value)
        return code.value

    docs: list[dict[str, Any]] = []
    gate_failed = False
    for rsid in rsids:
        try:
            with timings.Timer(f"build:{rsid}"):
                doc = build(rsid)
        except AaAutoSdrError as e:
            return stop(rsid, e)
        payload = doc.to_dict()
        # stdout matches the --format json file (derived definition
        # fields + references); the snapshot below keeps the plain payload.
        docs.append(enrich_payload(doc, payload))
        verdict = str((doc.quality or {}).get("summary", {}).get("verdict") or "")
        if quality_gate and verdict == "fail":
            gate_failed = True
        saved: Path | None = None
        if snapshots.folder is not None:
            from aa_auto_sdr.snapshot import store as snapshot_store

            try:
                saved = snapshot_store.save_snapshot(doc, snapshot_dir=snapshots.folder, payload=payload)
            except OutputError as e:
                return stop(rsid, e, name=doc.report_suite.name)
            except ValueError as e:
                # The data cannot be saved, e.g. a name that is not valid Unicode.
                error = OutputError(f"snapshot write failed for rsid={rsid} at {snapshots.folder}: {e}")
                return stop(rsid, error, name=doc.report_suite.name)
        record.add(rsid, name=doc.report_suite.name, snapshot=saved, quality_verdict=verdict)

    sys.stdout.write(_json.dumps(docs[0] if len(rsids) == 1 else docs, indent=2, default=str) + "\n")
    sys.stdout.flush()

    # Git step, after the document is on stdout, as the file path runs it
    # after each snapshot save. A failure is one envelope on stderr.
    if snapshots.git_commit and snapshots.folder is not None:
        from aa_auto_sdr.snapshot.git import git_commit_snapshot

        for rsid in rsids:
            with timings.Timer(f"git_commit:{rsid}"):
                git_op = git_commit_snapshot(
                    snapshots.folder,
                    rsid=rsid,
                    message=snapshots.git_message,
                    push=snapshots.git_push,
                )
            if not git_op.ok:
                record.close()
                emit_error_envelope(SnapshotError(git_failure(git_op)), ExitCode.SNAPSHOT.value)
                return ExitCode.SNAPSHOT.value

    if not _prune(snapshots, rsids, is_pipe=True):
        return record.close_with(ExitCode.CONFIG)

    summary_error = record.close()
    # v1.12.0 quality gate, pipe-path parity: the SDR JSON already streamed
    # to stdout; a failing verdict still turns the exit code into QUALITY
    # exactly like the file-output path.
    if gate_failed:
        return ExitCode.QUALITY.value
    if summary_error is not None:
        emit_error_envelope(summary_error, ExitCode.OUTPUT.value)
        return ExitCode.OUTPUT.value
    return ExitCode.OK.value


def _run_to_files(
    record: RunRecord,
    rsids: list[str],
    *,
    run_one: Callable[[str], RunResult],
    snapshots: SnapshotPlan,
    quality_gate: bool,
    open_after: bool,
) -> int:
    """Write the files of each suite in turn. The first failure ends the run."""
    first_output: Path | None = None
    for index, rsid in enumerate(rsids, start=1):
        if len(rsids) > 1:
            print(f"generating SDR {index}/{len(rsids)}: {rsid}")
        try:
            result = run_one(rsid)
        except AaAutoSdrError as e:
            label, code = label_and_code(e)
            print(f"{label}: {e}", file=sys.stderr, flush=True)
            record.add(rsid, error=str(e))
            return record.close_with(code)

        for path in result.outputs:
            print(f"wrote: {path}")
        if first_output is None and result.outputs:
            first_output = result.outputs[0]
        record.add(
            rsid,
            name=result.report_suite_name,
            outputs=result.outputs,
            snapshot=result.snapshot_path,
            quality_verdict=result.quality_verdict,
        )

        if result.git_op is not None and not result.git_op.ok:
            print(f"error: {git_failure(result.git_op)}", file=sys.stderr)
            return record.close_with(ExitCode.SNAPSHOT)

    if not _prune(snapshots, rsids, is_pipe=False):
        return record.close_with(ExitCode.CONFIG)

    if open_after and first_output is not None:
        from aa_auto_sdr.core._open import os_open

        os_open(first_output)

    summary_error = record.close()
    # v1.12.0 — quality gate (single-RSID, file-output path). The build itself
    # succeeded; if any successful RSID's verdict is "fail", return
    # ExitCode.QUALITY (17). Per spec §3.10 this is a soft signal — outputs
    # already wrote successfully.
    if quality_gate and any(row.succeeded and row.quality_verdict == "fail" for row in record.rows):
        return ExitCode.QUALITY.value
    # A failed summary write only upgrades an otherwise-OK exit.
    return ExitCode.OK.value if summary_error is None else ExitCode.OUTPUT.value


def _prune(snapshots: SnapshotPlan, rsids: list[str], *, is_pipe: bool) -> bool:
    """Run --auto-prune when it was asked for. Returns False after a CONFIG error."""
    if not snapshots.auto_prune or snapshots.folder is None:
        return True
    rc = _apply_auto_prune(
        is_pipe=is_pipe,
        snapshot_dir=snapshots.folder,
        rsids=rsids,
        keep_last=snapshots.keep_last,
        keep_since=snapshots.keep_since,
    )
    return rc == ExitCode.OK.value


def _apply_auto_prune(
    *,
    is_pipe: bool,
    snapshot_dir: Path,
    rsids: list[str],
    keep_last: int | None,
    keep_since: str | None,
) -> int:
    """Parse retention policy and prune each RSID under `snapshot_dir`.

    Returns ExitCode.OK on success, ExitCode.CONFIG on bad/empty policy.
    """
    from aa_auto_sdr.snapshot.store import prune_snapshots

    policy = resolve_prune_policy(is_pipe=is_pipe, keep_last=keep_last, keep_since=keep_since)
    if policy is None:
        return ExitCode.CONFIG.value
    for rs in rsids:
        try:
            prune_snapshots(snapshot_dir, policy, rsid=rs)
        except (OSError, SnapshotError) as exc:  # the report is written, so the run goes on, as in a batch
            logger.warning(
                "prune failed rsid=%s error_class=%s",
                rs,
                type(exc).__name__,
                extra={"rsid": rs, "error_class": type(exc).__name__},
            )
    return ExitCode.OK.value
