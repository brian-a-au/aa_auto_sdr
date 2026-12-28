"""Batch SDR generation. Dispatches to sequential or parallel runner.

The runner is deliberately small: it doesn't print, it doesn't resolve
identifiers, it just iterates `rsids` and calls `pipeline.single.run_single`,
catching `AaAutoSdrError` subclasses to record per-RSID failures.

Optional `progress_callback(i, total, rsid)` and
`failure_callback(i, total, rsid, message)` let the CLI inject stdout/stderr
behavior without the runner knowing about printing — the runner is testable
without `capsys`."""

from __future__ import annotations

import dataclasses
import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from aa_auto_sdr.api.cache import ValidationCache
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.report_suite_index import ReportSuiteIndex
from aa_auto_sdr.api.vrs_source import VrsSource
from aa_auto_sdr.core.exceptions import AaAutoSdrError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.pipeline._results import output_bytes
from aa_auto_sdr.pipeline.models import BatchFailure, BatchResult, RunResult
from aa_auto_sdr.pipeline.sampling import sample_rsids
from aa_auto_sdr.pipeline.single import run_single
from aa_auto_sdr.pipeline.workers import run_parallel
from aa_auto_sdr.sdr.builder import ComponentFilter
from aa_auto_sdr.sdr.quality import QualityReportFormat, QualityRules

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True, slots=True)
class SampleOutcome:
    """The RSID list a run will process, plus how it was sampled.

    Shared by `run_batch` and the CLI's `--dry-run` preview so the preview
    lists the same report suites the real run would generate.
    """

    rsids: list[str]
    total_available: int
    sampled: bool = False
    sample_size: int | None = None
    sample_seed: int | None = None
    sample_strategy: str | None = None


def resolve_sample(
    rsids: list[str],
    *,
    sample_size: int | None,
    sample_seed: int | None,
    sample_stratified: bool,
) -> SampleOutcome:
    """Apply `--sample` to `rsids` and describe the result.

    A `sample_size` at or above the list length leaves the list untouched and
    reports `sampled=False`. Emits the one `batch_sampled` record, so whichever
    path samples logs it exactly once.
    """
    if sample_size is not None and sample_size < 1:
        raise ValueError(f"sample_size must be >= 1, got {sample_size}")

    total_available = len(rsids)
    if sample_size is None or sample_size >= total_available:
        return SampleOutcome(rsids=list(rsids), total_available=total_available)

    picked = sample_rsids(rsids, sample_size=sample_size, seed=sample_seed, stratified=sample_stratified)
    strategy = "stratified" if sample_stratified else "random"
    logger.info(
        "batch_sampled total_available=%d count=%d seed=%s strategy=%s",
        total_available,
        len(picked),
        sample_seed,
        strategy,
        extra={
            "count": len(picked),
            "count_total": total_available,
            "sample_size": sample_size,
            "sample_seed": sample_seed,
            "sample_strategy": strategy,
        },
    )
    return SampleOutcome(
        rsids=picked,
        total_available=total_available,
        sampled=True,
        sample_size=sample_size,
        sample_seed=sample_seed,
        sample_strategy=strategy,
    )


def run_batch(
    *,
    client: AaClient,
    rsids: list[str],
    formats: list[str],
    output_dir: Path,
    captured_at: datetime,
    tool_version: str,
    progress_callback: Callable[[int, int, str], None] | None = None,
    failure_callback: Callable[[int, int, str, str], None] | None = None,
    snapshot_dir: Path | None = None,
    component_filter: ComponentFilter | None = None,
    workers: int = 1,
    fail_fast: bool = False,
    cache: ValidationCache | None = None,
    audit_naming: bool = False,  # v1.9.0
    flag_stale: bool = False,  # v1.9.0
    sample_size: int | None = None,  # v1.10.0
    sample_seed: int | None = None,  # v1.10.0
    sample_stratified: bool = False,  # v1.10.0
    fail_on_quality: str | None = None,  # v1.12.0
    quality_report: QualityReportFormat | None = None,  # v1.12.0
    quality_rules: QualityRules | None = None,
    report_suites: list[dict[str, Any]] | ReportSuiteIndex | None = None,
    # v1.15.0 — git integration
    git_commit: bool = False,
    git_push: bool = False,
    git_message: str | None = None,
    # v1.16.0 — template-fill writer config
    template_path: Path | None = None,
    template_organization: str | None = None,
    # v1.18.0 — Notion writer per-run config
    notion_force_new: bool = False,
    notion_registry_database: str | None = None,
    no_notion_registry: bool = False,
    # v1.20.0 — Notion registry company threading
    notion_company: str | None = None,
) -> BatchResult:
    """Sequential or parallel per-RSID SDR generation. Continue on error.

    workers=1 (default): existing sequential path, byte-equivalent to pre-v1.8.0.
    workers>=2: dispatches to pipeline.workers.run_parallel.

    fail_fast stops at the first failure on both paths; unattempted RSIDs are
    recorded as cancelled failures so accounting matches across the two paths.
    cache is shared with the quality engine on sequential and parallel paths.
    report_suites is the listing the caller resolved against; each build reads
    its report suite row from it (read-only, shared across workers) instead of
    making its own listing call. None keeps the per-suite call.

    v1.10.0: when ``sample_size`` is provided and strictly less than
    ``len(rsids)``, the input list is replaced by a sampled subset (random or
    stratified by RSID prefix). Sampling is deterministic given ``sample_seed``.
    The resulting BatchResult records ``sampled``/``sample_size``/
    ``sample_seed``/``total_available`` so banner + JSON consumers can show
    "showing N of M (sampled)".
    """
    if workers < 1:
        raise ValueError(f"workers must be >= 1, got {workers}")

    sample = resolve_sample(
        rsids,
        sample_size=sample_size,
        sample_seed=sample_seed,
        sample_stratified=sample_stratified,
    )
    rsids = sample.rsids

    vrs_source = VrsSource(client)
    if workers == 1:
        inner = _run_sequential(
            client=client,
            rsids=rsids,
            formats=formats,
            output_dir=output_dir,
            captured_at=captured_at,
            tool_version=tool_version,
            progress_callback=progress_callback,
            failure_callback=failure_callback,
            snapshot_dir=snapshot_dir,
            component_filter=component_filter,
            fail_fast=fail_fast,
            audit_naming=audit_naming,
            flag_stale=flag_stale,
            fail_on_quality=fail_on_quality,
            quality_report=quality_report,
            quality_rules=quality_rules,
            cache=cache,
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
    else:
        inner = run_parallel(
            rsids=rsids,
            workers=workers,
            client=client,
            cache=cache,
            vrs_source=vrs_source,
            report_suites=report_suites,
            fail_fast=fail_fast,
            formats=formats,
            output_dir=output_dir,
            captured_at=captured_at,
            tool_version=tool_version,
            snapshot_dir=snapshot_dir,
            component_filter=component_filter,
            progress_callback=progress_callback,
            failure_callback=failure_callback,
            audit_naming=audit_naming,
            flag_stale=flag_stale,
            fail_on_quality=fail_on_quality,
            quality_report=quality_report,
            quality_rules=quality_rules,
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

    # v1.12.0 — collect per-RSID quality verdicts.
    verdicts: dict[str, str] = {}
    for ok in inner.successes:
        if ok.quality_verdict:
            verdicts[ok.rsid] = ok.quality_verdict

    return dataclasses.replace(
        inner,
        sampled=sample.sampled,
        sample_size=sample.sample_size,
        sample_seed=sample.sample_seed,
        sample_strategy=sample.sample_strategy,
        total_available=sample.total_available,
        quality_verdicts=verdicts,
    )


def _run_sequential(
    *,
    client: AaClient,
    rsids: list[str],
    formats: list[str],
    output_dir: Path,
    captured_at: datetime,
    tool_version: str,
    progress_callback: Callable[[int, int, str], None] | None = None,
    failure_callback: Callable[[int, int, str, str], None] | None = None,
    snapshot_dir: Path | None = None,
    component_filter: ComponentFilter | None = None,
    fail_fast: bool = False,
    audit_naming: bool = False,  # v1.9.0
    flag_stale: bool = False,  # v1.9.0
    fail_on_quality: str | None = None,  # v1.12.0
    quality_report: QualityReportFormat | None = None,  # v1.12.0
    quality_rules: QualityRules | None = None,
    cache: ValidationCache | None = None,  # v1.12.0
    vrs_source: VrsSource | None = None,
    report_suites: list[dict[str, Any]] | ReportSuiteIndex | None = None,
    # v1.15.0 — git integration
    git_commit: bool = False,
    git_push: bool = False,
    git_message: str | None = None,
    # v1.16.0 — template-fill writer config
    template_path: Path | None = None,
    template_organization: str | None = None,
    # v1.18.0 — Notion writer per-run config
    notion_force_new: bool = False,
    notion_registry_database: str | None = None,
    no_notion_registry: bool = False,
    # v1.20.0 — Notion registry company threading
    notion_company: str | None = None,
) -> BatchResult:
    """Sequential per-RSID SDR generation. Continue on error unless fail_fast.

    Args:
      rsids: canonical RSIDs (caller is responsible for resolution + dedup).
      progress_callback: optional `(i, total, rsid)` called before each run.
      failure_callback: optional `(i, total, rsid, message)` called on per-RSID failure.
      fail_fast: stop at the first failure; the remaining RSIDs are recorded as
        cancelled failures so accounting matches the parallel fail-fast path.

    Returns BatchResult with per-RSID successes, failures, total wall-clock seconds,
    and total output bytes (across successful runs only).
    """
    batch_id = uuid.uuid4().hex[:8]
    successes: list[RunResult] = []
    failures: list[BatchFailure] = []
    total_bytes = 0
    started = time.monotonic()
    total = len(rsids)

    for index, rsid in enumerate(rsids, start=1):
        if progress_callback is not None:
            progress_callback(index, total, rsid)
        run_started = time.monotonic()
        logger.info(
            "rsid_start rsid=%s batch_id=%s (%s/%s)",
            rsid,
            batch_id,
            index,
            total,
            extra={"rsid": rsid, "batch_id": batch_id},
        )
        try:
            from aa_auto_sdr.sdr.quality import SeverityLevel as _SeverityLevel

            _foq = _SeverityLevel(fail_on_quality) if fail_on_quality else None
            result = run_single(
                client=client,
                rsid=rsid,
                formats=formats,
                output_dir=output_dir,
                captured_at=captured_at,
                tool_version=tool_version,
                snapshot_dir=snapshot_dir,
                component_filter=component_filter,
                audit_naming=audit_naming,
                flag_stale=flag_stale,
                fail_on_quality=_foq,
                quality_report=quality_report,
                quality_rules=quality_rules,
                cache=cache,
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
        except AaAutoSdrError as exc:
            message = str(exc)
            exit_code = exc.exit_code.value
            logger.error(
                "rsid_failure rsid=%s batch_id=%s error_class=%s",
                rsid,
                batch_id,
                type(exc).__name__,
                extra={
                    "rsid": rsid,
                    "batch_id": batch_id,
                    "exit_code": exit_code,
                    "error_class": type(exc).__name__,
                },
            )
            if failure_callback is not None:
                failure_callback(index, total, rsid, message)
            failures.append(
                BatchFailure(
                    rsid=rsid,
                    error_type=type(exc).__name__,
                    message=message,
                    exit_code=exit_code,
                ),
            )
            if fail_fast:
                failures.extend(
                    BatchFailure(
                        rsid=skipped,
                        error_type="CancelledError",
                        message="cancelled",
                        exit_code=ExitCode.GENERIC.value,
                    )
                    for skipped in rsids[index:]
                )
                break
            continue
        # Stamp the per-RSID wall-clock onto the RunResult (it's frozen, so
        # re-construct via dataclasses.replace). The banner ✓ row needs this.
        result = dataclasses.replace(result, duration_seconds=time.monotonic() - run_started)
        successes.append(result)
        total_bytes += output_bytes(result)
        logger.info(
            "rsid_complete rsid=%s batch_id=%s duration_ms=%s count=%s",
            rsid,
            batch_id,
            int(result.duration_seconds * 1000),
            len(result.outputs),
            extra={
                "rsid": rsid,
                "batch_id": batch_id,
                "duration_ms": int(result.duration_seconds * 1000),
                "count": len(result.outputs),
            },
        )

    elapsed = time.monotonic() - started
    logger.info(
        "batch_summary batch_id=%s ok=%s failed=%s duration_ms=%s",
        batch_id,
        len(successes),
        len(failures),
        int(elapsed * 1000),
        extra={
            "batch_id": batch_id,
            "count": len(successes),
            "count_failed": len(failures),
            "duration_ms": int(elapsed * 1000),
        },
    )
    return BatchResult(
        successes=successes,
        failures=failures,
        total_duration_seconds=elapsed,
        total_output_bytes=total_bytes,
        batch_id=batch_id,
    )
