"""--watch command handler.

Wires the pure `pipeline/watch.py` orchestrator to real-world collaborators:
* a fetcher backed by `api/client.py::AaClient` + `sdr/builder.py::build_sdr`
* a snapshot store backed by `snapshot/store.py`
* a wall clock and `time.sleep`
* an emitter writing NDJSON to sys.stdout
* SIGINT/SIGTERM handlers that set a shared StopToken
"""

from __future__ import annotations

import argparse
import errno
import json
import logging
import os
import signal
import stat
import sys
import time
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aa_auto_sdr.cli.commands._shared import resolve_snapshot_dir
from aa_auto_sdr.core.exceptions import ApiError, AuthError, ConfigError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output.watch_event import StdoutEmitter
from aa_auto_sdr.pipeline.watch import (
    Clock,
    Emitter,
    Fetcher,
    NotionPublisher,
    Sleeper,
    SnapshotStore,
    StopToken,
    WatchContext,
    run_watch_loop,
)
from aa_auto_sdr.snapshot._duration import parse_duration

if TYPE_CHECKING:
    from aa_auto_sdr.api.client import AaClient
    from aa_auto_sdr.api.vrs_source import VrsSource
    from aa_auto_sdr.sdr.document import SdrDocument
    from aa_auto_sdr.snapshot.baseline import BaselineChoice

logger = logging.getLogger(__name__)


# --- Real collaborators ----------------------------------------------------


class _WallClock:
    def utcnow(self) -> datetime:
        return datetime.now(UTC)


class _RealSleeper:
    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)  # noqa: TID251 — the one watch wait


@dataclass
class _BuildSdrFetcher:
    """Adapter from build_sdr to the Fetcher protocol.

    Holds a long-lived AaClient (built once per watch invocation) and a
    tool_version string for the SdrDocument. The fetcher is what
    `run_one_cycle` calls every cycle.
    """

    client: AaClient
    tool_version: str
    vrs_source: VrsSource | None = None  # for the current cycle

    def begin_cycle(self) -> None:
        """Start a new organization-wide VRS listing, shared by this cycle's suites."""
        from aa_auto_sdr.api.vrs_source import VrsSource

        self.vrs_source = VrsSource(self.client)

    def fetch_snapshot(self, rsid: str) -> SdrDocument:
        from aa_auto_sdr.sdr.builder import build_sdr

        return build_sdr(
            client=self.client,
            rsid=rsid,
            captured_at=datetime.now(UTC),
            tool_version=self.tool_version,
            vrs_source=self.vrs_source,
        )


@dataclass
class _SnapshotStoreAdapter:
    snapshot_dir: Path

    def latest(self, rsid: str) -> dict[str, Any] | None:
        """The baseline envelope for the next comparison (see `baseline`)."""
        return self.baseline(rsid).envelope

    def baseline(
        self, rsid: str, *, impaired: Collection[str] | None = None, until: str | None = None
    ) -> BaselineChoice:
        """Newest usable snapshot whose scope covers a full capture.

        Watch always captures every family, so filtered snapshots (for
        example a `--metrics-only --snapshot` run sharing this store) are
        skipped and reported in `skipped`; snapshots without scope count as
        full captures. `impaired` names the families whose fetch was degraded
        in the current capture; when given, snapshots that are degraded in any
        other family are looked past too. `until` is the `captured_at` of the
        snapshot that watch still compares against; newer ones are left out."""
        from aa_auto_sdr.snapshot.baseline import select_covering

        return select_covering(self._usable_history(rsid, until=until), None, target_impaired=impaired)

    def _usable_history(self, rsid: str, *, until: str | None = None) -> Iterator[dict[str, Any]]:
        from aa_auto_sdr.core.exceptions import SnapshotCorruptError, SnapshotSchemaError
        from aa_auto_sdr.snapshot.retention import has_time_name, history_order
        from aa_auto_sdr.snapshot.store import captured_at_to_filename, load_snapshot

        # Unlike Path.glob, scandir preserves directory access failures. Only
        # an absent directory at open time means first-run history; incomplete
        # iteration must fail before loading a candidate or fetching the suite.
        history_dir = self.snapshot_dir / rsid
        try:
            entries = os.scandir(history_dir)
        except FileNotFoundError:
            # Windows can report a missing path when an ancestor is a file.
            # Validate only this failure path; stat preserves access errors.
            for path in (history_dir, *history_dir.parents):
                try:
                    mode = path.stat().st_mode
                except FileNotFoundError:
                    continue
                if not stat.S_ISDIR(mode):
                    raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(path)) from None
                break
            return
        with entries:
            paths = history_order(Path(entry.path) for entry in entries if Path(entry.name).match("*.json"))

        if until is not None:
            newest = captured_at_to_filename(until)
            paths = [path for path in paths if path.name <= newest or not has_time_name(path)]

        for path in reversed(paths):
            try:
                envelope = load_snapshot(path)
                _validate_watch_history(envelope)
                if envelope["rsid"] != rsid:
                    raise SnapshotSchemaError("watch snapshot RSID does not match requested report suite")
                yield envelope
            except (json.JSONDecodeError, UnicodeDecodeError, SnapshotCorruptError) as exc:
                reason = (
                    "invalid_json"
                    if isinstance(exc, json.JSONDecodeError)
                    else "invalid_utf8"
                    if isinstance(exc, UnicodeDecodeError)
                    else "malformed_envelope"
                )
                logger.warning(
                    "watch_snapshot_skipped rsid=%s file=%s error_class=%s; "
                    "using earlier history or establishing a baseline",
                    rsid,
                    path,
                    type(exc).__name__,
                    extra={"rsid": rsid, "snapshot_id": str(path), "error_class": type(exc).__name__, "reason": reason},
                )

    def save(self, rsid: str, doc: SdrDocument) -> tuple[Path, dict[str, Any]]:  # noqa: ARG002
        """Persist the SdrDocument and return (path, envelope_dict).

        `load_snapshot(path)` is the canonical envelope-from-disk path; calling
        it immediately after save guarantees the in-memory envelope matches the
        on-disk one. One extra disk read per cycle; <1 ms for typical sizes."""
        from aa_auto_sdr.snapshot.store import load_snapshot, save_snapshot

        path = save_snapshot(doc, snapshot_dir=self.snapshot_dir)
        envelope = load_snapshot(path)
        return path, envelope


def _validate_watch_history(envelope: dict[str, Any]) -> None:
    """Check only the identities and report-suite data needed by comparison.

    Shared loading permits minimal envelopes; watch needs usable history.
    Keep TypeError handling local to known hash/sort operations so unexpected
    loader or comparator failures remain cycle errors.
    """
    from aa_auto_sdr.core.exceptions import SnapshotCorruptError

    components = envelope["components"]
    if not isinstance(components.get("report_suite"), dict):
        raise SnapshotCorruptError("watch history requires report-suite data")
    for component_type in (
        "dimensions",
        "metrics",
        "segments",
        "calculated_metrics",
        "virtual_report_suites",
        "classifications",
    ):
        identities = []
        for row in components.get(component_type, []):
            if "id" not in row:
                raise SnapshotCorruptError("watch history component row is missing an identity")
            identity = row["id"]
            try:
                hash(identity)
            except TypeError as exc:
                raise SnapshotCorruptError("watch history component identity is not hashable") from exc
            identities.append(identity)
        try:
            sorted(identities)
        except TypeError as exc:
            raise SnapshotCorruptError("watch history component identities cannot be ordered") from exc


# --- Notion watch publisher ------------------------------------------------


@dataclass
class _NotionWatchPublisher:
    """Reads the snapshot envelope at `snapshot_path` and publishes it to Notion.

    Constructed only when ``--format notion`` is active. The `publish` method
    is called after eligible captures and on later successful captures while
    a publication remains pending.
    """

    client: Any  # notion_client.Client — typed Any to avoid heavy import at module load
    parent_page_id: str
    registry_path: Path
    database_id: str | None
    disable_registry: bool
    company: str
    known_pages: dict[str, str] = field(default_factory=dict)

    def publish(self, *, snapshot_path: Path, rsid: str) -> None:
        from aa_auto_sdr.cli.commands.push_to_notion import publish_payload_to_notion
        from aa_auto_sdr.core.json_io import read_json
        from aa_auto_sdr.output.notion_database import clear_data_source_cache

        # Watch runs for days, and the database can be repaired or changed meanwhile.
        clear_data_source_cache()
        payload = read_json(snapshot_path)
        publish_payload_to_notion(
            self.client,
            payload,
            parent_page_id=self.parent_page_id,
            registry_path=self.registry_path,
            force_new=False,
            database_id=self.database_id,
            disable_registry=self.disable_registry,
            company=self.company,
            known_pages=self.known_pages,
        )
        # The in-memory ID only bridges failed attempts when the local
        # registry could not be written. After success, reread the registry
        # on the next cycle so another command's force-new page is respected.
        self.known_pages.pop(rsid, None)


# --- Handler ---------------------------------------------------------------


def run(ns: argparse.Namespace, *, _injected: Any = None) -> int:
    """Dispatch entry for `--watch`. Returns an int exit code.

    `_injected` is a test seam: when set, it provides fakes for fetcher /
    store / clock / sleeper / emitter / max_cycles, bypassing real I/O.
    """
    # --- 1. Validate flag combinations ------------------------------------
    if not ns.rsids:
        print("error: --watch requires at least one RSID positional", file=sys.stderr)
        return int(ExitCode.USAGE)
    if ns.interval is None:
        print("error: --watch requires --interval (e.g. --interval 1h)", file=sys.stderr)
        return int(ExitCode.USAGE)
    if getattr(ns, "watch_threshold", 1) < 0:
        print("error: --watch-threshold must be non-negative", file=sys.stderr)
        return int(ExitCode.USAGE)
    fmt = getattr(ns, "format", None)
    if fmt is not None and fmt not in ("json", "notion"):
        print(
            f"error: --format={fmt!r} is not compatible with --watch "
            f"(only `json` and `notion` are allowed; watch emits NDJSON on stdout)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    if getattr(ns, "quality_policy", None) is not None:
        print(
            "error: --quality-policy is not compatible with --watch (watch is monitoring, not policy gating)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    if getattr(ns, "fail_on_quality", None) is not None:
        print(
            "error: --fail-on-quality is not compatible with --watch (watch is monitoring, not policy gating)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    if getattr(ns, "quality_report", None) is not None:
        print(
            "error: --quality-report is not compatible with --watch (watch runs no audit, so there is nothing to report)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    # Watch compares whole captures, so its fetcher always collects every
    # family. A filter would be accepted and then silently ignored.
    for attr, flag in (("metrics_only", "--metrics-only"), ("dimensions_only", "--dimensions-only")):
        if getattr(ns, attr, False):
            print(
                f"error: {flag} is not compatible with --watch (watch captures every component family)",
                file=sys.stderr,
            )
            return int(ExitCode.USAGE)
    # Generation flags the watch loop never applies: it always signs in and
    # saves, never prunes, and writes no run summary. Reject rather than
    # accept and then ignore them.
    for attr, flag in (
        ("dry_run", "--dry-run"),
        ("auto_prune", "--auto-prune"),
        ("keep_last", "--keep-last"),
        ("keep_since", "--keep-since"),
        ("run_summary_json", "--run-summary-json"),
    ):
        # Identity checks, not `in`: `--keep-last 0` is set, but 0 == False.
        value = getattr(ns, attr, None)
        if value is not None and value is not False:
            print(
                f"error: {flag} is not compatible with --watch (watch does not apply it)",
                file=sys.stderr,
            )
            return int(ExitCode.USAGE)

    # --- 2. Parse --interval ----------------------------------------------
    try:
        interval = parse_duration(ns.interval)
    except ValueError as e:
        print(f"error: invalid --interval value: {e}", file=sys.stderr)
        return int(ExitCode.USAGE)
    if interval.total_seconds() <= 0:
        # 0h would tight-loop the watch driver. parse_duration accepts it
        # (any non-negative integer with a unit), so we reject here at the
        # watch boundary where the semantic of "cadence" demands > 0.
        print(
            f"error: --interval must be greater than zero (got {ns.interval!r})",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    try:
        # The loop computes cycle_start + interval; reject an interval that
        # overflows datetime here rather than crash after the first cycle.
        datetime.now(UTC) + interval
    except OverflowError:
        print(f"error: --interval is out of range (got {ns.interval!r})", file=sys.stderr)
        return int(ExitCode.USAGE)

    threshold = int(ns.watch_threshold)

    # --- 3. Build the watch context --------------------------------------
    snapshot_dir: Path | None = None
    fetcher: Fetcher
    store: SnapshotStore
    clock: Clock
    sleeper: Sleeper
    emitter: Emitter
    max_cycles: int | None
    if _injected is not None:
        fetcher = _injected.fetcher
        store = _injected.store
        clock = _injected.clock
        sleeper = _injected.sleeper
        emitter = _injected.emitter
        max_cycles = _injected.max_cycles
    else:
        # The bootstrap resolves credentials and authenticates, so it can fail
        # the same three ways every other command's bootstrap can. Without
        # this, each one escaped as a traceback and exit 1. Every cycle
        # writes a snapshot, so the snapshot folder is checked first.
        try:
            snapshot_dir = resolve_snapshot_dir(ns)
            fetcher = _build_real_fetcher(ns)
        except ConfigError as exc:
            from aa_auto_sdr.core import credentials

            print(credentials.error_line(exc), file=sys.stderr, flush=True)
            return int(ExitCode.CONFIG)
        except AuthError as exc:
            print(f"auth error: {exc}", file=sys.stderr, flush=True)
            return int(ExitCode.AUTH)
        except ApiError as exc:
            # The company check failed without showing missing access: no answer
            # after the retries, or ProductCheckFailedError for a lasting 429 or
            # 5xx, another status, or an answer the tool cannot read.
            print(f"api error: {exc}", file=sys.stderr, flush=True)
            return int(ExitCode.API)
        store = _SnapshotStoreAdapter(snapshot_dir=snapshot_dir)
        clock = _WallClock()
        sleeper = _RealSleeper()
        emitter = StdoutEmitter()
        max_cycles = None  # infinite by default

    # Wrap the emitter so we log a watch_cycle_complete event per emit.
    real_emitter = emitter

    class _LoggingEmitter:
        def emit(self, payload: dict[str, Any]) -> None:
            real_emitter.emit(payload)
            # Only emit watch_cycle_complete for `change` events — they're the
            # only ones with a meaningful change_count. Baseline and error are
            # observable via their stdout NDJSON; no need to double-log them.
            if payload.get("event") != "change":
                return
            summary = payload.get("summary") or {}
            change_count = summary.get("added", 0) + summary.get("removed", 0) + summary.get("modified", 0)
            settings_changes = summary.get("settings_changes", 0)
            logger.info(
                "watch_cycle_complete cycle=%d rsid=%s change_count=%d settings_changes=%d emitted=%s",
                payload.get("cycle", 0),
                payload.get("rsid", "?"),
                change_count,
                settings_changes,
                True,
                extra={
                    "cycle": payload.get("cycle", 0),
                    "rsid": payload.get("rsid", "?"),
                    "change_count": change_count,
                    "settings_changes": settings_changes,
                    "emitted": True,
                },
            )

    emitter = _LoggingEmitter()

    # --- Build optional Notion publisher (only for --format notion) ----------
    notion_publisher: NotionPublisher | None = None
    if fmt == "notion" and _injected is None:
        notion_publisher = _build_notion_publisher(ns, snapshot_dir=snapshot_dir)

    # Allow tests to inject a notion_publisher via _injected.
    if _injected is not None and hasattr(_injected, "notion_publisher"):
        notion_publisher = _injected.notion_publisher

    ctx = WatchContext(
        fetcher=fetcher,
        snapshot_store=store,
        clock=clock,
        sleeper=sleeper,
        emitter=emitter,
        ignore_fields=frozenset(f.strip() for f in (getattr(ns, "ignore_fields", None) or "").split(",") if f.strip()),
        extended_fields=bool(getattr(ns, "extended_fields", False)),
        git_commit=getattr(ns, "git_commit", False),
        git_push=getattr(ns, "git_push", False),
        git_message=getattr(ns, "git_message", None),
        snapshot_dir=snapshot_dir,
        notion_publisher=notion_publisher,
    )

    # --- 4. Install signal handlers --------------------------------------
    stop = StopToken()
    if _injected is None:
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        signal.signal(signal.SIGTERM, lambda *_: stop.set())

    # --- 5. Log start + drive the loop -----------------------------------
    logger.info(
        "watch_loop_start rsids=%d interval=%s watch_threshold=%d",
        len(ns.rsids),
        ns.interval,
        threshold,
        extra={
            "rsids": len(ns.rsids),
            "interval": ns.interval,
            "watch_threshold": threshold,
        },
    )
    try:
        rc, cycles_completed = run_watch_loop(
            ctx=ctx,
            rsids=ns.rsids,
            interval=interval,
            threshold=threshold,
            stop=stop,
            max_cycles=max_cycles,
        )
        reason = "max_cycles" if (max_cycles is not None and cycles_completed >= max_cycles) else "sigint"
        logger.info(
            "watch_loop_stop reason=%s cycles_completed=%d",
            reason,
            cycles_completed,
            extra={"reason": reason, "cycles_completed": cycles_completed},
        )
        return int(rc)
    except Exception:
        logger.exception(
            "watch_loop_stop reason=%s cycles_completed=%d",
            "fatal",
            -1,
            extra={"reason": "fatal", "cycles_completed": -1},
        )
        return int(ExitCode.GENERIC)


# --- helpers -------------------------------------------------------------


def _build_real_fetcher(ns: argparse.Namespace) -> _BuildSdrFetcher:
    """Resolve credentials → build AaClient → wrap in fetcher adapter.

    Mirrors the credential + client construction in cli/commands/generate.py.
    Lazy imports keep fast-path help free of heavy deps.
    """
    from aa_auto_sdr.api.client import AaClient
    from aa_auto_sdr.core import credentials, version

    profile = getattr(ns, "profile", None)
    creds = credentials.resolve(profile=profile)
    client = AaClient.from_credentials(creds, retry_policy=getattr(ns, "retry_policy", None))
    return _BuildSdrFetcher(client=client, tool_version=version.__version__)


def _build_notion_publisher(
    ns: argparse.Namespace,
    *,
    snapshot_dir: Path | None,
) -> _NotionWatchPublisher:
    """Build a real _NotionWatchPublisher from the namespace.

    Lazy imports keep this off the fast path.
    """
    from aa_auto_sdr.output.notion_client_guard import (
        _require_notion_client,
        resolve_notion_company,
        resolve_notion_credentials,
        resolve_notion_database_id,
    )
    from aa_auto_sdr.output.notion_registry import get_registry_path

    Client = _require_notion_client()
    token, parent_page_id = resolve_notion_credentials()
    client = Client(auth=token)

    # Use --output-dir if supplied; fall back to CWD.
    output_dir_raw = getattr(ns, "output_dir", None)
    if output_dir_raw:
        effective_dir = Path(output_dir_raw)
    elif snapshot_dir is not None:
        effective_dir = snapshot_dir
    else:
        effective_dir = Path.cwd()
    registry_path = get_registry_path(effective_dir)

    database_id = resolve_notion_database_id(
        cli_override=getattr(ns, "notion_registry_database", None),
        disabled=bool(getattr(ns, "no_notion_registry", False)),
    )
    company = resolve_notion_company(
        cli_override=getattr(ns, "notion_company", None),
        aa_company_id=None,
    )

    return _NotionWatchPublisher(
        client=client,
        parent_page_id=parent_page_id,
        registry_path=registry_path,
        database_id=database_id,
        disable_registry=bool(getattr(ns, "no_notion_registry", False)),
        company=company,
    )
