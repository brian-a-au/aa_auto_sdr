"""batch command: resolve+dedup identifiers → pipeline.run_batch → summary banner.

The runner in pipeline/batch.py is pure; this module owns all stdout printing
(per-RSID progress lines + the CJA-style summary banner). Exit codes:

  0   all RSIDs succeeded
  10  missing/invalid credentials (ConfigError)
  11  AA OAuth Server-to-Server failure (AuthError)
  14  partial success — some RSIDs ok, some failed (PARTIAL_SUCCESS)
  15  --output - rejected for batch (handled in cli/main.py before dispatch)
  *   all failed — exit code of the *last* failure (so scripts see a real failure mode)
"""

from __future__ import annotations

import dataclasses
import logging
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aa_auto_sdr.api import fetch
from aa_auto_sdr.api.cache import ValidationCache
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.report_suite_index import ReportSuiteIndex
from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.cli.commands._generation import (
    RunRecord,
    SnapshotPlan,
    check_options,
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
from aa_auto_sdr.core import colors, timings
from aa_auto_sdr.core.constants import BANNER_WIDTH
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    AmbiguousMatchError,
    ApiError,
    ReportSuiteNotFoundError,
    SnapshotError,
)
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.pipeline import batch as batch_runner
from aa_auto_sdr.pipeline._results import output_bytes
from aa_auto_sdr.pipeline.batch import SampleOutcome
from aa_auto_sdr.pipeline.models import BatchFailure, BatchResult
from aa_auto_sdr.sdr.builder import ComponentFilter
from aa_auto_sdr.sdr.quality import QualityReportFormat, QualityRules

logger = logging.getLogger(__name__)


def run(
    *,
    rsids: list[str],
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
    open_after: bool = False,  # v1.2 — open output_dir in OS default app
    assume_yes: bool = False,  # v1.2; accepted for parity, not currently consumed
    show_timings: bool = False,  # v1.2.1
    run_summary_json: str | None = None,  # v1.2.1
    retry_policy: RetryPolicy | None = None,  # v1.7.0 — shared retry budget
    workers: int = 1,  # v1.8.0 — parallel workers for --batch
    fail_fast: bool = False,  # v1.8.0 — cancel pending workers on first failure
    enable_cache: bool = False,  # v1.8.0 — instantiate ValidationCache
    clear_cache: bool = False,  # v1.8.0 — clear cache at run start
    cache_ttl: int = 3600,  # v1.8.0 — cache TTL in seconds
    cache_size: int = 1000,  # v1.8.0 — cache LRU max-size
    audit_naming: bool = False,  # v1.9.0
    flag_stale: bool = False,  # v1.9.0
    name_match: fetch.NameMatchStrategy = "insensitive",  # v1.9.0
    sample_size: int | None = None,  # v1.10.0
    sample_seed: int | None = None,  # v1.10.0
    sample_stratified: bool = False,  # v1.10.0
    fail_on_quality: str | None = None,  # v1.12.0
    quality_report: QualityReportFormat | None = None,  # v1.12.0
    quality_rules: QualityRules | None = None,
    # v1.15.0 — git integration
    git_commit: bool = False,
    git_push: bool = False,
    git_message: str | None = None,
    template_path: Path | None = None,  # v1.16.0
    template_organization: str | None = None,  # v1.16.0
    snapshot_dir: Path | None = None,  # resolved by CLI boundary
    notion_force_new: bool = False,  # v1.18.0
    notion_registry_database: str | None = None,  # v1.19.0
    no_notion_registry: bool = False,  # v1.19.0
    notion_company: str | None = None,
) -> int:
    """Pattern 9B.1 wrapper: emit command_start/command_complete around the
    real body in ``_run_impl`` so all the existing early returns flow
    through without restructuring."""
    started_ms = time.monotonic()
    logger.info("command_start command=batch", extra={"command": "batch"})
    exit_code = ExitCode.GENERIC.value
    try:
        exit_code = _run_impl(
            rsids=rsids,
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
            workers=workers,
            fail_fast=fail_fast,
            enable_cache=enable_cache,
            clear_cache=clear_cache,
            cache_ttl=cache_ttl,
            cache_size=cache_size,
            audit_naming=audit_naming,
            flag_stale=flag_stale,
            name_match=name_match,
            sample_size=sample_size,
            sample_seed=sample_seed,
            sample_stratified=sample_stratified,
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
            "command_complete command=batch exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "batch",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def _run_impl(
    *,
    rsids: list[str],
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
    workers: int = 1,
    fail_fast: bool = False,
    enable_cache: bool = False,
    clear_cache: bool = False,
    cache_ttl: int = 3600,
    cache_size: int = 1000,
    audit_naming: bool = False,  # v1.9.0
    flag_stale: bool = False,  # v1.9.0
    name_match: fetch.NameMatchStrategy = "insensitive",  # v1.9.0
    sample_size: int | None = None,  # v1.10.0
    sample_seed: int | None = None,  # v1.10.0
    sample_stratified: bool = False,  # v1.10.0
    fail_on_quality: str | None = None,  # v1.12.0
    quality_report: QualityReportFormat | None = None,  # v1.12.0
    quality_rules: QualityRules | None = None,
    # v1.15.0 — git integration
    git_commit: bool = False,
    git_push: bool = False,
    git_message: str | None = None,
    template_path: Path | None = None,  # v1.16.0
    template_organization: str | None = None,  # v1.16.0
    snapshot_dir: Path | None = None,  # resolved by CLI boundary
    notion_force_new: bool = False,  # v1.18.0
    notion_registry_database: str | None = None,  # v1.19.0
    no_notion_registry: bool = False,  # v1.19.0
    notion_company: str | None = None,
) -> int:
    """Entry point body for `--batch RSID1 RSID2 ...`.

    `rsids` here is the raw list from argparse; identifier resolution + dedup
    happen below before `run_batch` sees the list.
    """
    started_at = datetime.now(UTC)

    if show_timings:
        timings.clear()
        timings.enable()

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
        is_pipe=False,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        quality_report=quality_report,
        dry_run=dry_run,
        snapshots=snapshots,
    )
    if bad_option is not None:
        return bad_option.value

    creds = resolve_credentials(profile, is_pipe=False)
    if creds is None:
        return ExitCode.CONFIG.value

    formats = resolve_formats(format_name or "excel", template_path=template_path, is_pipe=False)
    if formats is None:
        return ExitCode.OUTPUT.value

    client = sign_in(AaClient, creds, retry_policy=retry_policy, is_pipe=False)
    if isinstance(client, ExitCode):
        emit_timings_if_enabled(show_timings=show_timings)
        return client.value

    resolved = _resolve_identifiers(client, rsids, name_match=name_match, fail_fast=fail_fast)

    captured_at = datetime.now(UTC)
    record = RunRecord(
        started_at=started_at,
        profile=profile,
        run_summary_json=run_summary_json,
        show_timings=show_timings,
        is_pipe=False,
        formats=formats,
    )

    if dry_run:
        # The real run samples inside run_batch, which this path returns
        # before. Sample here too, so the preview shows how many report
        # suites a real run would generate instead of the whole resolved
        # list. Which ones is only predictable with --sample-seed, since an
        # unseeded draw differs between runs; the preview says so.
        sample = batch_runner.resolve_sample(
            resolved.rsids,
            sample_size=sample_size,
            sample_seed=sample_seed,
            sample_stratified=sample_stratified,
        )
        return _preview(
            record,
            sample,
            resolved.failures,
            output_dir=output_dir,
            captured_at=captured_at,
            snapshots=snapshots,
            quality_report=quality_report,
        )

    cache: ValidationCache | None = None
    if enable_cache:
        cache = ValidationCache(
            max_size=cache_size,
            ttl_seconds=cache_ttl,
        )
        if clear_cache:
            cache.clear()

    if resolved.rsids:
        component_filter = ComponentFilter.from_args(metrics_only=metrics_only, dimensions_only=dimensions_only)
        result = batch_runner.run_batch(
            client=client,
            rsids=resolved.rsids,
            formats=formats,
            output_dir=output_dir,
            captured_at=captured_at,
            tool_version=__version__,
            progress_callback=_on_progress,
            failure_callback=_on_failure,
            snapshot_dir=snapshots.folder,
            component_filter=component_filter,
            workers=workers,
            fail_fast=fail_fast,
            cache=cache,
            audit_naming=audit_naming,
            flag_stale=flag_stale,
            sample_size=sample_size,
            sample_seed=sample_seed,
            sample_stratified=sample_stratified,
            fail_on_quality=fail_on_quality,
            quality_report=quality_report,
            quality_rules=quality_rules,
            # The resolve-phase listing (None when that preload failed): each
            # build reads its report suite row from it, read-only.
            report_suites=resolved.listing,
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
    else:
        # All identifiers failed to resolve — make an empty BatchResult so the
        # summary banner still prints with the pre-failures rolled in.
        result = BatchResult(
            successes=[],
            failures=[],
            total_duration_seconds=0.0,
            total_output_bytes=0,
        )

    final = dataclasses.replace(result, failures=[*result.failures, *resolved.failures])
    return _finish(
        record,
        final,
        snapshots=snapshots,
        quality_gate=bool(fail_on_quality),
        open_folder=output_dir if open_after else None,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class _Resolved:
    """The names of a batch after the lookup."""

    rsids: list[str]  # each suite once, in the order given
    failures: list[BatchFailure]
    # The listing the names were looked up in; None when it could not be loaded.
    listing: list[dict[str, Any]] | ReportSuiteIndex | None


def _on_progress(i: int, total: int, rsid: str) -> None:
    print(f"[{i}/{total}] generating {rsid}...", flush=True)


def _on_failure(i: int, total: int, rsid: str, message: str) -> None:
    print(f"[{i}/{total}] {rsid}: FAILED — {message}", file=sys.stderr, flush=True)


def _resolve_identifiers(
    client: AaClient, identifiers: list[str], *, name_match: fetch.NameMatchStrategy, fail_fast: bool
) -> _Resolved:
    """Look up every name or RSID of the batch.

    Prints a one-line `error: ...` immediately on failure (matches the
    single-RSID generate.py convention) AND collects the failure for the
    rolled-up summary banner. Successes accumulate canonically de-duped (so
    passing a name + its RSID doesn't generate twice)."""
    rsids: list[str] = []
    failures: list[BatchFailure] = []
    seen: set[str] = set()  # the same RSIDs as `rsids`
    resolved_names: set[str] = set()
    listing: list[dict[str, Any]] | ReportSuiteIndex | None
    with timings.Timer("resolve"):
        try:
            listing = fetch.fetch_report_suites_raw(client)
            if len(identifiers) > 1:
                listing = ReportSuiteIndex(listing)
        except Exception:  # best-effort; any failure falls back to per-identifier fetch
            listing = None
        for i, identifier in enumerate(identifiers):
            try:
                matches, _was_name = fetch.resolve_rsid(
                    client, identifier, name_match=name_match, preloaded_suites=listing
                )
            except AmbiguousMatchError as exc:
                print_ambiguous_match(identifier, exc)
                failures.append(_lookup_failure(identifier, exc, ExitCode.NOT_FOUND))
            except (ReportSuiteNotFoundError, ApiError) as exc:
                label, code = label_and_code(exc)
                print(f"{label}: {exc}", file=sys.stderr, flush=True)
                failures.append(_lookup_failure(identifier, exc, code))
            else:
                resolved_names.add(identifier)
                for rsid in matches:
                    if rsid not in seen:
                        seen.add(rsid)
                        rsids.append(rsid)
                continue
            # Reached only when resolve_rsid raised. Under --fail-fast, stop at
            # the first resolution failure: cancel every remaining identifier so
            # nothing after it generates, matching fail-fast in the generation
            # phase. Without --fail-fast we continue so every bad identifier is
            # reported in one run.
            if fail_fast:
                # Already resolved, by RSID or by name; and this one has its own failure row.
                handled = {*seen, *resolved_names, identifier}
                for skipped in identifiers[i + 1 :]:
                    suites = _listed_suites(client, skipped, name_match=name_match, listing=listing)
                    if skipped in handled or suites <= handled:
                        continue
                    handled |= {skipped, *suites}
                    failures.append(
                        BatchFailure(
                            rsid=skipped,
                            error_type="CancelledError",
                            message="cancelled",
                            exit_code=ExitCode.GENERIC.value,
                        ),
                    )
                break
    return _Resolved(rsids=rsids, failures=failures, listing=listing)


def _listed_suites(
    client: AaClient,
    identifier: str,
    *,
    name_match: fetch.NameMatchStrategy,
    listing: list[dict[str, Any]] | ReportSuiteIndex | None,
) -> set[str]:
    """The suites that `identifier` names in the loaded listing, or the identifier itself. Makes no API call."""
    if listing is None:
        return {identifier}
    try:
        return set(fetch.resolve_rsid(client, identifier, name_match=name_match, preloaded_suites=listing)[0])
    except AaAutoSdrError:
        return {identifier}


def _lookup_failure(identifier: str, exc: Exception, code: ExitCode) -> BatchFailure:
    return BatchFailure(rsid=identifier, error_type=type(exc).__name__, message=str(exc), exit_code=code.value)


def _preview(
    record: RunRecord,
    sample: SampleOutcome,
    failures: list[BatchFailure],
    *,
    output_dir: Path,
    captured_at: datetime,
    snapshots: SnapshotPlan,
    quality_report: QualityReportFormat | None,
) -> int:
    """Preview-only path (v1.2): credentials resolved + auth round-trip done +
    all identifiers resolved → list what would be written per RSID and
    exit. No component fetches, no file writes, no snapshot writes. The list
    has the resolved RSIDs only: an unresolved identifier already got its
    `error: ...` line."""
    print_planned_files(
        sample.rsids,
        record.formats,
        output_dir=output_dir,
        captured_at=captured_at,
        snapshot_folder=snapshots.folder,
        quality_report=quality_report,
    )
    if sample.sampled:
        # The dry-run path returns before _print_summary, which is where a
        # real run states its sample, so say it here. Otherwise the
        # identifiers left out are simply missing from the preview.
        caveat = (
            ""
            if sample.sample_seed is not None
            else "; this draw is illustrative, pass --sample-seed N to preview the exact report suites"
        )
        print(
            f"(--sample drew {len(sample.rsids)} of {sample.total_available} report suites{caveat})",
            flush=True,
        )
    print("(no files were written; remove --dry-run to execute)", flush=True)
    for rsid in sample.rsids:
        record.add(rsid)
    _add_failures(record, failures)
    # On a dry run without `--sample-seed` the recorded `rsids` are one
    # illustrative draw, not the draw a later real run will make.
    summary_error = record.close(_sample_fields(sample))
    # Mirror the real run's exit-code policy: unresolvable identifiers are
    # failures even in preview, so CI catches typos without executing.
    if failures:
        return ExitCode.PARTIAL_SUCCESS.value if sample.rsids else _last_failure_code(failures)
    return ExitCode.OK.value if summary_error is None else ExitCode.OUTPUT.value


def _finish(
    record: RunRecord,
    final: BatchResult,
    *,
    snapshots: SnapshotPlan,
    quality_gate: bool,
    open_folder: Path | None,
) -> int:
    """Everything after the runner: banner, run summary, prune, timings and exit code."""
    _print_summary(final)

    for ok in final.successes:
        record.add(
            ok.rsid,
            name=ok.report_suite_name,
            outputs=ok.outputs,
            snapshot=ok.snapshot_path,
            quality_verdict=ok.quality_verdict,
        )
    _add_failures(record, final.failures)
    summary_error = record.write_summary(_sample_fields(final))

    if snapshots.auto_prune and snapshots.folder is not None:
        rc = _apply_auto_prune(
            snapshot_dir=snapshots.folder,
            rsids=[ok.rsid for ok in final.successes],
            keep_last=snapshots.keep_last,
            keep_since=snapshots.keep_since,
        )
        if rc != ExitCode.OK.value:
            record.print_timings()
            return rc

    if open_folder is not None:
        from aa_auto_sdr.core._open import os_open

        os_open(open_folder)

    record.print_timings()

    # v1.15.0 — escalate exit code when per-RSID git operations failed.
    # Spec §3.10 originally said batch exit codes wouldn't change on git
    # failures, but silently exiting 0 when every push failed defeats the
    # agent-mode deterministic-exit contract (same argument that justified
    # single-mode SNAPSHOT exit code). SDR succeeded but the side-effect
    # (commit/push) didn't → PARTIAL_SUCCESS (14).
    git_failed = False
    for ok in final.successes:
        if ok.git_op is not None and not ok.git_op.ok:
            git_failed = True
            print(f"warning: rsid={ok.rsid} {git_failure(ok.git_op)}", file=sys.stderr)

    # v1.12.0 — batch quality-gate evaluation. Per spec §3.10:
    #   PARTIAL_SUCCESS (14) outranks QUALITY (17). Build failures are more
    #   actionable than quality verdicts. Only when all RSIDs succeed AND at
    #   least one breached do we surface QUALITY.
    if final.failures:
        return ExitCode.PARTIAL_SUCCESS.value if final.successes else _last_failure_code(final.failures)
    if git_failed:
        return ExitCode.PARTIAL_SUCCESS.value
    if quality_gate and any(v == "fail" for v in final.quality_verdicts.values()):
        return ExitCode.QUALITY.value
    return ExitCode.OK.value if summary_error is None else ExitCode.OUTPUT.value


def _add_failures(record: RunRecord, failures: list[BatchFailure]) -> None:
    for bad in failures:
        record.add(bad.rsid, error=f"{bad.error_type}: {bad.message}")


def _sample_fields(source: BatchResult | SampleOutcome) -> dict[str, Any]:
    """The run summary fields that say how the batch was sampled."""
    return {
        "sampled": source.sampled,
        "sample_size": source.sample_size,
        "sample_seed": source.sample_seed,
        "sample_strategy": source.sample_strategy,
        "total_available": source.total_available,
    }


def _last_failure_code(failures: list[BatchFailure]) -> int:
    """All failed → exit code of the last *real* (non-cancelled) failure.

    Fail-fast and never-submitted RSIDs append synthetic CancelledError
    records (GENERIC); skipping them keeps the code an actionable
    API/auth/output/config code rather than GENERIC. This is the last real
    failure by list order — resolution failures are appended last, and
    parallel completion order varies — so it is not necessarily the failure
    that triggered fail-fast."""
    real_failures = [f for f in failures if f.error_type != "CancelledError"]
    return (real_failures or failures)[-1].exit_code


def _apply_auto_prune(
    *,
    snapshot_dir: Path,
    rsids: list[str],
    keep_last: int | None,
    keep_since: str | None,
) -> int:
    """Parse retention policy and prune each RSID under `snapshot_dir`.

    Per-RSID prune failures log a warning but don't abort the batch.
    Returns ExitCode.OK on success, ExitCode.CONFIG on bad/empty policy.
    """
    from aa_auto_sdr.snapshot.store import prune_snapshots

    policy = resolve_prune_policy(is_pipe=False, keep_last=keep_last, keep_since=keep_since)
    if policy is None:
        return ExitCode.CONFIG.value
    for rs in rsids:
        try:
            prune_snapshots(snapshot_dir, policy, rsid=rs)
        except (OSError, SnapshotError) as exc:
            logger.warning(
                "prune failed rsid=%s error_class=%s",
                rs,
                type(exc).__name__,
                extra={"rsid": rs, "error_class": type(exc).__name__},
            )
    return ExitCode.OK.value


def _print_summary(result: BatchResult) -> None:
    """CJA-style summary banner. See spec §5."""
    total = len(result.successes) + len(result.failures)
    successful = len(result.successes)
    failed = len(result.failures)
    rate = (successful / total * 100) if total else 0.0

    print()
    print("=" * BANNER_WIDTH)
    print(colors.bold("BATCH PROCESSING SUMMARY"))
    print("=" * BANNER_WIDTH)
    print(f"Total report suites: {total}")
    if result.sampled:
        seed_segment = f", seed={result.sample_seed}" if result.sample_seed is not None else ""
        strategy = result.sample_strategy or "random"
        print(f"Sampled {result.sample_size} of {result.total_available} RSIDs (strategy={strategy}{seed_segment})")
    print(f"Successful: {colors.success(str(successful))}")
    print(f"Failed: {colors.error(str(failed))}")
    print(f"Success rate: {colors.status(rate == 100, f'{rate:.1f}%')}")
    print(f"Total output size: {_humanize_bytes(result.total_output_bytes)}")
    print(f"Total duration: {result.total_duration_seconds:.1f}s")
    if total:
        per = result.total_duration_seconds / total
        print(f"Average per report suite: {per:.2f}s")
        if result.total_duration_seconds > 0:
            throughput = total / result.total_duration_seconds
            print(f"Throughput: {throughput:.2f} RSes/second")

    if result.successes:
        print()
        print(colors.bold("Successful Report Suites:"))
        for ok in result.successes:
            label = ok.rsid
            if ok.report_suite_name and ok.report_suite_name != ok.rsid:
                label = f"{ok.rsid} ({ok.report_suite_name})"
            file_count = len(ok.outputs)
            size = output_bytes(ok)
            print(
                f"  {colors.success('✓')} {label} → "
                f"{file_count} files, {_humanize_bytes(size)}, {ok.duration_seconds:.1f}s",
            )

    if result.failures:
        print()
        print(colors.bold("Failed Report Suites:"))
        for bad in result.failures:
            print(f"  {colors.error('✗')} {bad.rsid} — {bad.error_type}: {bad.message}")

    print()
    print("=" * BANNER_WIDTH)


def _humanize_bytes(n: int) -> str:
    """Render a byte count as B / KB / MB. Mirrors CJA's banner."""
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"
