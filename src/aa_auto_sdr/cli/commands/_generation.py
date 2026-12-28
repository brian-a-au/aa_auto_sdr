"""The parts that `generate` and `batch` share: option checks, sign-in, the
dry-run file list, the run summary and the timings.

Both commands print errors to stderr. `generate --output -` prints one JSON
envelope instead, which is what `is_pipe` selects."""

from __future__ import annotations

import json as _json
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aa_auto_sdr.core import credentials, timings
from aa_auto_sdr.core.atomic_io import atomic_write_text
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    AmbiguousMatchError,
    ApiError,
    AuthError,
    ConfigError,
    OutputError,
)
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.run_summary import PerRsidResult, RunSummary
from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.output import registry
from aa_auto_sdr.output.error_envelope import emit_error_envelope
from aa_auto_sdr.pipeline._results import quality_report_file

if TYPE_CHECKING:
    from aa_auto_sdr.api.client import AaClient
    from aa_auto_sdr.api.resilience import RetryPolicy
    from aa_auto_sdr.sdr.quality import QualityReportFormat
    from aa_auto_sdr.snapshot.git import GitOpResult
    from aa_auto_sdr.snapshot.retention import RetentionPolicy

# The one record here belongs to `generate --output -`. The logger name is part
# of the JSON log output, so it stays the name of that command.
logger = logging.getLogger("aa_auto_sdr.cli.commands.generate")


def emit_timings_if_enabled(*, show_timings: bool) -> None:
    if not show_timings:
        return
    sys.stderr.write(timings.format_report())
    sys.stderr.flush()
    timings.disable()


def write_run_summary(
    *,
    run_summary_json: str | None,
    started_at: datetime,
    finished_at: datetime,
    profile: str | None,
    per_rsid: list[PerRsidResult],
    show_timings: bool,
    is_pipe: bool = False,
    extra: dict[str, Any] | None = None,
) -> OSError | None:
    """Write the run summary. Returns the write error, naming the user's path
    rather than the atomic-write staging file, or None on success.

    `extra` sets further RunSummary fields; batch passes its sample fields."""
    if not run_summary_json:
        return None
    summary = RunSummary(
        started_at=started_at.isoformat(),
        finished_at=finished_at.isoformat(),
        duration_seconds=(finished_at - started_at).total_seconds(),
        tool_version=__version__,
        profile=profile,
        rsids=per_rsid,
        timings=timings.report() if show_timings else [],
        **(extra or {}),
    )
    if run_summary_json == "-":
        # Compact single-line JSON on stdout — easier to consume from scripts and
        # plays nicely with `splitlines()[-1]` shaped pipelines.
        payload = _json.dumps(summary.to_dict(), sort_keys=True)
        sys.stdout.write(payload + "\n")
        sys.stdout.flush()
    else:
        payload = _json.dumps(summary.to_dict(), sort_keys=True, indent=2)
        try:
            atomic_write_text(Path(run_summary_json), payload + "\n", encoding="utf-8")
        except OSError as exc:
            reason = exc.strerror or str(exc)
            error = type(exc)(exc.errno, reason, run_summary_json) if exc.errno is not None else exc
            if is_pipe:
                # The caller emits the one error envelope, with the code the
                # run exits with; an envelope here could contradict it.
                logger.warning(
                    "run_summary_write_failed path=%s error_class=%s",
                    run_summary_json,
                    type(exc).__name__,
                    extra={"path": run_summary_json, "error_class": type(exc).__name__},
                )
            else:
                print(f"error: could not write run summary {run_summary_json}: {reason}", file=sys.stderr, flush=True)
            return error
        # Under --output - stdout carries only the SDR JSON.
        print(f"wrote run summary: {run_summary_json}", flush=True, file=sys.stderr if is_pipe else sys.stdout)
    return None


def emit_pipe_or_print(
    *,
    is_pipe: bool,
    exc: BaseException | None,
    message: str,
    exit_code: int,
) -> None:
    """Pipe-aware error emitter. On pipe path, write JSON envelope to stderr
    (master spec §6.2: pipe-path failures must keep stdout silent so downstream
    `jq` etc. sees empty input); otherwise print the human-readable message to
    stderr, matching the cja_auto_sdr convention that errors never pollute
    stdout."""
    if is_pipe:
        # Synthesize an exception when only a string message is available
        # (e.g. format-rejection paths that don't have an exception object).
        emit_error_envelope(exc if exc is not None else RuntimeError(message), exit_code)
    else:
        print(message, file=sys.stderr, flush=True)


@dataclass(frozen=True, slots=True)
class SnapshotPlan:
    """What the run does with snapshots. `folder` is None when it saves none."""

    folder: Path | None
    git_commit: bool
    git_push: bool
    git_message: str | None
    auto_prune: bool
    keep_last: int | None
    keep_since: str | None


@dataclass(slots=True)
class RunRecord:
    """The result row of each suite, and the summary and timings that end a run."""

    started_at: datetime
    profile: str | None
    run_summary_json: str | None
    show_timings: bool
    is_pipe: bool
    formats: list[str]
    rows: list[PerRsidResult] = field(default_factory=list)

    def add(
        self,
        rsid: str,
        *,
        name: str | None = None,
        error: str | None = None,
        outputs: Sequence[Path] = (),
        snapshot: Path | None = None,
        quality_verdict: str = "",
    ) -> None:
        """Add the row of one suite. A row with an `error` is a failure."""
        self.rows.append(
            PerRsidResult(
                rsid=rsid,
                name=name,
                succeeded=error is None,
                formats=list(self.formats),
                output_paths=[str(path) for path in outputs],
                snapshot_path=None if snapshot is None else str(snapshot),
                error=error,
                quality_verdict=quality_verdict,
            ),
        )

    def write_summary(self, extra: dict[str, Any] | None = None) -> OSError | None:
        """Write the summary, with the `extra` fields if any. Returns the write error."""
        return write_run_summary(
            is_pipe=self.is_pipe,
            run_summary_json=self.run_summary_json,
            started_at=self.started_at,
            finished_at=datetime.now(UTC),
            profile=self.profile,
            per_rsid=self.rows,
            show_timings=self.show_timings,
            extra=extra,
        )

    def print_timings(self) -> None:
        """Print the timings when --show-timings is set."""
        emit_timings_if_enabled(show_timings=self.show_timings)

    def close(self, extra: dict[str, Any] | None = None) -> OSError | None:
        """Write the summary, then print the timings. Returns the summary's write error."""
        error = self.write_summary(extra)
        self.print_timings()
        return error

    def close_with(self, code: ExitCode) -> int:
        """Close a run that already failed. A summary write error does not change its code."""
        self.close()
        return code.value


def check_options(
    *,
    is_pipe: bool,
    metrics_only: bool,
    dimensions_only: bool,
    quality_report: QualityReportFormat | None,
    dry_run: bool,
    snapshots: SnapshotPlan,
) -> ExitCode | None:
    """Reject options that cannot work together, before sign-in. None means they are fine."""
    if metrics_only and dimensions_only:
        msg = "error: --metrics-only and --dimensions-only are mutually exclusive"
        emit_pipe_or_print(is_pipe=is_pipe, exc=None, message=msg, exit_code=ExitCode.USAGE.value)
        return ExitCode.USAGE

    if is_pipe and quality_report:
        # Pure argument conflict: the quality report is a file artifact and
        # there is no stdout slot for it on the pipe path (stdout carries the
        # SDR JSON). Reject before the credential round-trip so a missing-creds
        # environment cannot mask this with CONFIG (10) instead of OUTPUT (15).
        msg = "error: --quality-report cannot be combined with --output - (use --output-dir <DIR>)"
        emit_pipe_or_print(is_pipe=is_pipe, exc=None, message=msg, exit_code=ExitCode.OUTPUT.value)
        return ExitCode.OUTPUT

    # Check the retention policy before sign-in, so a policy that the prune
    # step would reject fails before any fetch or write. Same condition,
    # message, and exit code as that step, which stays as a guard. A dry run
    # never reaches the prune step, so it is not checked here either.
    if (
        snapshots.auto_prune
        and snapshots.folder is not None
        and not dry_run
        and resolve_prune_policy(is_pipe=is_pipe, keep_last=snapshots.keep_last, keep_since=snapshots.keep_since)
        is None
    ):
        return ExitCode.CONFIG
    return None


def resolve_prune_policy(*, is_pipe: bool, keep_last: int | None, keep_since: str | None) -> RetentionPolicy | None:
    """Parse the retention policy for --auto-prune.

    Returns the active policy, or None after emitting the CONFIG error for a
    bad value or for a policy with no keep rule.
    """
    from aa_auto_sdr.snapshot.retention import parse_policy

    try:
        policy = parse_policy(keep_last=keep_last, keep_since=keep_since)
    except ConfigError as exc:
        msg = f"error: {exc}"
        emit_pipe_or_print(is_pipe=is_pipe, exc=exc, message=msg, exit_code=ExitCode.CONFIG.value)
        return None
    if not policy.is_active():
        msg = "error: --auto-prune requires --keep-last or --keep-since"
        emit_pipe_or_print(is_pipe=is_pipe, exc=None, message=msg, exit_code=ExitCode.CONFIG.value)
        return None
    return policy


def resolve_credentials(profile: str | None, *, is_pipe: bool) -> credentials.Credentials | None:
    """The credentials for this run, or None after printing the CONFIG error."""
    try:
        return credentials.resolve(profile=profile)
    except ConfigError as e:
        # The error line comes first in both forms, so that a tool that runs
        # this one as a child process can find it. A stdout run then gets the
        # JSON error envelope on the last line.
        print(credentials.error_line(e), file=sys.stderr, flush=True)
        if is_pipe:
            emit_pipe_or_print(is_pipe=True, exc=e, message="", exit_code=ExitCode.CONFIG.value)
        return None


def resolve_formats(format_name: str, *, template_path: Path | None, is_pipe: bool) -> list[str] | None:
    """The concrete formats to write, or None after printing the OUTPUT error."""
    try:
        formats = registry.resolve_formats(format_name)
    except KeyError as e:
        # An unknown --format value is a format error, not a generic failure.
        emit_pipe_or_print(is_pipe=is_pipe, exc=e, message=f"error: {e}", exit_code=ExitCode.OUTPUT.value)
        return None

    if template_path is not None:
        formats = registry.swap_excel_for_template(formats)

    if is_pipe and (len(formats) != 1 or formats[0] != "json"):
        msg = f"error: format {format_name!r} cannot be piped to stdout; use --output-dir <DIR> instead"
        emit_pipe_or_print(is_pipe=is_pipe, exc=None, message=msg, exit_code=ExitCode.OUTPUT.value)
        return None

    # Vestigial pre-flight (every concrete format has a writer in v0.2+)
    registry.bootstrap()
    for fmt in formats:
        try:
            registry.get_writer(fmt)
        except KeyError:
            msg = f"error: format '{fmt}' is not available in this build"
            emit_pipe_or_print(is_pipe=is_pipe, exc=None, message=msg, exit_code=ExitCode.OUTPUT.value)
            return None
    return formats


def sign_in(
    client_class: type[AaClient], creds: credentials.Credentials, *, retry_policy: RetryPolicy | None, is_pipe: bool
) -> AaClient | ExitCode:
    """The signed-in client, or the exit code after printing the error.

    Each command passes its own `AaClient`, so a test can replace it there."""
    try:
        with timings.Timer("auth"):
            return client_class.from_credentials(creds, retry_policy=retry_policy)
    except AuthError as e:
        emit_pipe_or_print(is_pipe=is_pipe, exc=e, message=f"auth error: {e}", exit_code=ExitCode.AUTH.value)
        return ExitCode.AUTH
    except ApiError as e:
        # The company check failed without showing missing access: no answer
        # after the retries, or ProductCheckFailedError for a lasting 429 or
        # 5xx, another status, or an answer the tool cannot read.
        emit_pipe_or_print(is_pipe=is_pipe, exc=e, message=f"api error: {e}", exit_code=ExitCode.API.value)
        return ExitCode.API


def print_ambiguous_match(identifier: str, exc: AmbiguousMatchError) -> None:
    """Print the candidates of a name that matches more than one report suite."""
    print(
        f"error: identifier '{identifier}' is ambiguous; matched {len(exc.candidates)} report suites:",
        file=sys.stderr,
    )
    for cand_rsid, cand_name in exc.candidates:
        print(f"  - {cand_rsid}  ({cand_name})", file=sys.stderr)
    print(
        "Use a more specific identifier or pass `--name-match exact` (or the rsid directly).",
        file=sys.stderr,
    )


def label_and_code(exc: AaAutoSdrError) -> tuple[str, ExitCode]:
    """The stderr label and the exit code for an error from one suite."""
    label = "api error" if isinstance(exc, ApiError) else "output error" if isinstance(exc, OutputError) else "error"
    return label, exc.exit_code


def git_failure(git_op: GitOpResult) -> str:
    return f"git {git_op.error_kind or 'operation'} failed: {git_op.error_message or '(no message)'}"


def print_planned_files(
    rsids: list[str],
    formats: list[str],
    *,
    output_dir: Path,
    captured_at: datetime,
    snapshot_folder: Path | None,
    quality_report: QualityReportFormat | None,
) -> None:
    """The file list of a dry run: what the real run would write for each suite."""
    print("DRY RUN — would generate:", flush=True)
    ext_map = {
        "excel": "xlsx",
        "excel-template": "xlsx",
        "json": "json",
        "html": "html",
        "markdown": "md",
        "csv": "csv",
    }
    for rsid in rsids:
        for fmt in formats:
            if fmt == "csv":
                # CSV mode produces one file per component type.
                print(f"  {output_dir / f'{rsid}.<component>.csv'}")
                print(f"  {output_dir / f'{rsid}._manifest.json'} (CSV completion manifest)")
            elif fmt == "notion":
                from aa_auto_sdr.output.notion_registry import REGISTRY_FILENAME

                print(
                    f"  {output_dir / REGISTRY_FILENAME} (Notion page registry; pages are written to Notion, not disk)"
                )
            elif fmt == "ossie":
                print(f"  {output_dir / f'{rsid}.ossie.json'}")
                print(f"  {output_dir / f'{rsid}.ossie.portability.json'} (Ossie portability report)")
            else:
                ext = ext_map.get(fmt, fmt)
                print(f"  {output_dir / f'{rsid}.{ext}'}")
        if snapshot_folder is not None:
            from aa_auto_sdr.snapshot.store import snapshot_path

            print(
                f"  {snapshot_path(snapshot_dir=snapshot_folder, rsid=rsid, captured_at_iso=captured_at.isoformat())}"
            )
        if quality_report is not None:
            print(f"  {quality_report_file(output_dir, rsid=rsid, captured_at=captured_at, fmt=quality_report)}")
