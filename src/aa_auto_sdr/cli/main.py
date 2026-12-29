"""CLI dispatcher — routes parsed args to a command handler."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.cli.agent_output import (
    DIFF_STDOUT_FORMATS,
    DISCOVERY_STDOUT_FORMATS,
    is_stdout_path,
    resolve_agent_output_path,
)
from aa_auto_sdr.cli.commands import config as config_cmd
from aa_auto_sdr.cli.commands._shared import resolve_snapshot_dir
from aa_auto_sdr.cli.parser import (
    _apply_agent_mode_defaults,
    _configured_long_options,
    build_parser,
)
from aa_auto_sdr.core.exceptions import AaAutoSdrError, ConfigError, OutputError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.logging import hide_values, infer_run_mode, redact_text, setup_logging

logger = logging.getLogger(__name__)


def _argv_summary(argv: list[str]) -> list[str]:
    """Return only the flag names from argv (anything starting with '-').

    Used as ``extra={"argv_summary": ...}`` on run_start. Positional values
    (RSIDs, file paths) are never included — they ride on their own
    structured fields. A ``--opt=value`` token keeps only ``--opt``, so a
    value such as a commit message never reaches the log. As in argparse, a
    token with a space in it, and every token after ``--``, is a value. See
    LOGGING_STYLE.md §message-style rules."""
    options = argv[: argv.index("--")] if "--" in argv else argv
    names = [a.split("=", 1)[0] if a.startswith("--") else a for a in options if a.startswith("-")]
    return [name for name in names if " " not in name]


def _derive_quiet_from_output_destination(ns: argparse.Namespace) -> None:
    """Honor the documented contract that stdout-bound output implies --quiet.

    Mutates ``ns.quiet`` in place. Without this, INFO records on stderr leak
    into streams agents / scripts are reading on stdout. Applies to both
    ``--output -`` and ``--run-summary-json -``. Idempotent when ``--quiet``
    was already explicit. Must run AFTER ``_apply_agent_mode_defaults`` so
    the preset's implicit ``--output -`` is visible, and BEFORE
    ``setup_logging`` so the console handler is wired at the right level.
    """
    if getattr(ns, "quiet", False):
        return
    if is_stdout_path(getattr(ns, "output", None)) or is_stdout_path(getattr(ns, "run_summary_json", None)):
        ns.quiet = True


def _resolve_retry_policy(ns: argparse.Namespace) -> RetryPolicy:
    """Build a RetryPolicy from the parsed CLI namespace.

    Lives in cli/ (not api/resilience.py) so the resilience module stays
    ignorant of CLI vocabulary — argparse dest names (`retry_base_delay`,
    `retry_max_delay`) are a CLI concern, not a policy-domain concern.
    Defaults are filled from RetryPolicy()'s own defaults; the constructor's
    __post_init__ raises ValueError on cross-flag invariant violations
    (e.g., max_delay < base_delay), which run() catches and translates to
    USAGE (2) before any expensive work.
    """
    defaults = RetryPolicy()
    return RetryPolicy(
        max_retries=ns.max_retries if ns.max_retries is not None else defaults.max_retries,
        base_delay=ns.retry_base_delay if ns.retry_base_delay is not None else defaults.base_delay,
        max_delay=ns.retry_max_delay if ns.retry_max_delay is not None else defaults.max_delay,
    )


def _apply_quality_auto_enable(ns: argparse.Namespace) -> None:
    """Auto-enable v1.9.0 audits when v1.12.0 quality flags are set without them.

    Per spec §3.9: `--quality-report` or `--fail-on-quality` need at least one
    audit to produce findings. If neither audit flag is on, enable both and
    emit `quality_auto_enabled` (spec §3.12) so users see the implicit toggle
    in the log stream (`reason=quality_flags`).

    Policy `naming` rules only run inside the naming audit, so a policy that
    sets them always turns `--audit-naming` on (`reason=policy_naming`),
    whatever the other flags say.
    """
    if (getattr(ns, "quality_report", None) or getattr(ns, "fail_on_quality", None)) and not (
        getattr(ns, "audit_naming", False) or getattr(ns, "flag_stale", False)
    ):
        ns.audit_naming = True
        ns.flag_stale = True
        logger.info(
            "quality_auto_enabled audit_naming=true flag_stale=true reason=quality_flags",
            extra={"audit_naming": True, "flag_stale": True, "reason": "quality_flags"},
        )
        return
    rules = getattr(ns, "quality_rules", None)
    if rules is not None and rules.naming and not getattr(ns, "audit_naming", False):
        ns.audit_naming = True
        flag_stale = bool(getattr(ns, "flag_stale", False))
        logger.info(
            "quality_auto_enabled audit_naming=true flag_stale=%s reason=policy_naming",
            str(flag_stale).lower(),
            extra={"audit_naming": True, "flag_stale": flag_stale, "reason": "policy_naming"},
        )


def _validate_watch_modifiers(ns: argparse.Namespace) -> int:
    """Reject --interval / non-default --watch-threshold without --watch.

    Returns ExitCode.OK if the namespace is consistent, ExitCode.USAGE
    (printing a message to stderr) if a modifier was set without --watch.

    Lives in cli/main.py rather than cli/commands/watch.py because the watch
    handler only runs when --watch is true; the bare --interval / bare
    --watch-threshold cases never reach it otherwise.
    """
    if getattr(ns, "watch", False):
        return int(ExitCode.OK)
    if getattr(ns, "interval", None) is not None:
        print("error: --interval requires --watch", file=sys.stderr)
        return int(ExitCode.USAGE)
    if getattr(ns, "watch_threshold", 1) != 1:
        print("error: --watch-threshold requires --watch", file=sys.stderr)
        return int(ExitCode.USAGE)
    return int(ExitCode.OK)


def _non_generating_action_selected(ns: argparse.Namespace) -> bool:
    """True when the namespace selects a top-level action that never generates
    an SDR: diff, discovery/inspection, trending, snapshot lifecycle,
    profile/config management, interactive, or a Notion standalone mode.

    Shared by the --git-commit and --template validators so a modifier that
    only makes sense during generation is rejected loudly instead of being
    silently ignored by whichever action wins dispatch. --watch is NOT in this
    set — it generates snapshots; validators that also reject watch add that
    check themselves.
    """
    return (
        getattr(ns, "diff", None) is not None
        or bool(getattr(ns, "stats", False))
        or bool(getattr(ns, "list_reportsuites", False))
        or bool(getattr(ns, "list_virtual_reportsuites", False))
        or getattr(ns, "describe_reportsuite", None) is not None
        or getattr(ns, "list_metrics", None) is not None
        or getattr(ns, "list_dimensions", None) is not None
        or getattr(ns, "list_segments", None) is not None
        or getattr(ns, "list_calculated_metrics", None) is not None
        or getattr(ns, "list_classification_datasets", None) is not None
        or getattr(ns, "trending_window", None) is not None
        or bool(getattr(ns, "compare_with_prev", False))
        or bool(getattr(ns, "inventory_summary", False))
        or bool(getattr(ns, "list_snapshots", False))
        or bool(getattr(ns, "prune_snapshots", False))
        or bool(getattr(ns, "profile_list", False))
        or getattr(ns, "profile_add", None) is not None
        or getattr(ns, "profile_test", None) is not None
        or getattr(ns, "profile_show", None) is not None
        or getattr(ns, "profile_import", None) is not None
        or bool(getattr(ns, "show_config", False))
        or bool(getattr(ns, "config_status", False))
        or bool(getattr(ns, "validate_config", False))
        or bool(getattr(ns, "sample_config", False))
        or bool(getattr(ns, "interactive", False))
        or getattr(ns, "push_to_notion", None) is not None
        or bool(getattr(ns, "notion_prune_orphans", False))
        or bool(getattr(ns, "notion_repair_database", False))
        or bool(getattr(ns, "notion_create_database", False))
        # Fast-path diagnostic actions. These short-circuit in __main__.py only
        # when they are argv[0]; a generation modifier before one (e.g.
        # `--git-commit --exit-codes`) reaches the slow path, so reject here too.
        # explain_exit_code=0 is falsy but a valid request — test for None.
        or bool(getattr(ns, "exit_codes", False))
        or getattr(ns, "explain_exit_code", None) is not None
        or getattr(ns, "completion", None) is not None
        or bool(getattr(ns, "notion_print_database_schema", False))
    )


def _reject_quality_flags(ns: argparse.Namespace) -> int:
    """Reject the quality flags where no audit runs, so a gate never looks passed.

    --watch rejects them itself. Returns OK or USAGE."""
    given = ns.fail_on_quality or ns.quality_report or ns.quality_policy
    if given and _non_generating_action_selected(ns):
        print(
            "error: --quality-report / --quality-policy / --fail-on-quality require "
            "single-RSID or --batch SDR generation; not valid with another action.",
            file=sys.stderr,
            flush=True,
        )
        return int(ExitCode.USAGE)
    return int(ExitCode.OK)


# Actions that write something and have no preview of their own under --dry-run.
_NO_DRY_RUN: tuple[tuple[str, str], ...] = (
    ("push_to_notion", "--push-to-notion"),
    ("notion_prune_orphans", "--notion-prune-orphans"),
    ("notion_repair_database", "--notion-repair-database"),
    ("notion_create_database", "--notion-create-database"),
    ("profile_add", "--profile-add"),
    ("profile_import", "--profile-import"),
)


def _validate_dry_run(ns: argparse.Namespace) -> int:
    """Reject --dry-run with an action that would write in spite of it. Returns OK or USAGE."""
    for attr, flag in _NO_DRY_RUN if ns.dry_run else ():
        if getattr(ns, attr) not in (None, False):
            print(f"error: {flag} does not support --dry-run, and would write", file=sys.stderr, flush=True)
            return int(ExitCode.USAGE)
    return int(ExitCode.OK)


def _validate_git_modifiers(ns: argparse.Namespace) -> int:
    """Reject --git-push / --git-message without --git-commit, and --git-commit
    with non-generating actions.

    Returns ExitCode.OK if consistent, ExitCode.USAGE (with stderr message)
    otherwise.
    """
    git_commit = getattr(ns, "git_commit", False)
    git_push = getattr(ns, "git_push", False)
    git_message = getattr(ns, "git_message", None)

    if git_push and not git_commit:
        print("error: --git-push requires --git-commit", file=sys.stderr)
        return int(ExitCode.USAGE)
    if git_message is not None and not git_commit:
        print("error: --git-message requires --git-commit", file=sys.stderr)
        return int(ExitCode.USAGE)

    if not git_commit:
        return int(ExitCode.OK)

    if _non_generating_action_selected(ns):
        print(
            "error: --git-commit requires an SDR-generating action (bare RSID, --batch, or --watch)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    return int(ExitCode.OK)


def _validate_template_modifiers(ns: argparse.Namespace) -> int:
    """Reject template flags that don't compose. Returns ExitCode.OK or USAGE.

    Per spec §3.9. Lives here (not in cli/commands/generate.py) for the same
    reason _validate_watch_modifiers does: validation must run before dispatch
    so non-generating actions also reject --template cleanly.
    """
    template = getattr(ns, "template", None)
    organization = getattr(ns, "template_organization", None)

    if organization is not None and template is None:
        print("error: --template-organization requires --template", file=sys.stderr)
        return int(ExitCode.USAGE)

    if template is None:
        # The template-fill writer needs a template path; without one it fails
        # at write time. Unknown format names are reported elsewhere. Only the
        # routes that generate an SDR care; other actions report their own
        # format errors.
        if _non_generating_action_selected(ns) or bool(getattr(ns, "watch", False)):
            return int(ExitCode.OK)
        from aa_auto_sdr.output.registry import resolve_formats

        try:
            resolved_formats = resolve_formats(getattr(ns, "format", None) or "")
        except KeyError:
            resolved_formats = []
        if "excel-template" in resolved_formats:
            print("error: --format excel-template requires --template", file=sys.stderr)
            return int(ExitCode.USAGE)
        return int(ExitCode.OK)

    if not os.path.exists(template):
        print(f"error: Template not found: {template}", file=sys.stderr)
        return int(ExitCode.USAGE)
    if not os.path.isfile(template):
        print(f"error: Template path is not a file: {template}", file=sys.stderr)
        return int(ExitCode.USAGE)
    if template.suffix.lower() != ".xlsx":
        print(f"error: Template must be a .xlsx file: {template}", file=sys.stderr)
        return int(ExitCode.USAGE)

    non_generating = _non_generating_action_selected(ns) or bool(getattr(ns, "watch", False))
    if non_generating:
        print(
            "error: --template requires an SDR-generating action (single or --batch)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)

    # Resolve the user's --format to the concrete format set and ensure it
    # contains 'excel'. We use the registry's alias map for this; if --format
    # is unset, the default is 'excel' so the check passes naturally.
    from aa_auto_sdr.output import registry as _registry

    try:
        resolved = _registry.resolve_formats(getattr(ns, "format", None) or "excel")
    except KeyError:
        # Unknown format — generate path will surface its own error. Don't
        # double-report here.
        return int(ExitCode.OK)
    if "excel" not in resolved and "excel-template" not in resolved:
        print(
            "error: --template requires --format excel (or an alias that includes excel)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    # Last, so the flag-composition errors above still win. A corrupt
    # workbook would otherwise reach openpyxl mid-run (BadZipFile, exit 1)
    # and abort a whole batch.
    if not _is_xlsx_package(template):
        print(f"error: Template is not a valid .xlsx workbook: {template}", file=sys.stderr)
        return int(ExitCode.USAGE)
    return int(ExitCode.OK)


def _is_xlsx_package(path: Path) -> bool:
    """True when `path` is a ZIP holding the OOXML content-types part and every
    member reads back with a good CRC. The workbook part's name is not checked:
    openpyxl finds it through the package relationships."""
    import zipfile
    import zlib

    try:
        with zipfile.ZipFile(path) as zf:
            if "[Content_Types].xml" not in zf.namelist():
                return False
            return zf.testzip() is None
    # A damaged header can raise more than BadZipFile (e.g. NotImplementedError
    # for a corrupted extract version); damaged member data raises zlib.error.
    except (zipfile.BadZipFile, OSError, NotImplementedError, ValueError, EOFError, zlib.error):
        return False


# Actions that conflict with --push-to-notion: presence of any one means the
# user asked for a different mode alongside push, which would silently win or
# silently lose. Reject loudly. The tuple lists (attr, expected-truthy-check,
# flag-name) so the message can name the offending flag.
_PUSH_TO_NOTION_CONFLICTS: tuple[tuple[str, str], ...] = (
    ("diff", "--diff"),
    ("batch", "--batch"),
    ("watch", "--watch"),
    ("list_reportsuites", "--list-reportsuites"),
    ("list_virtual_reportsuites", "--list-virtual-reportsuites"),
    ("describe_reportsuite", "--describe-reportsuite"),
    ("list_metrics", "--list-metrics"),
    ("list_dimensions", "--list-dimensions"),
    ("list_segments", "--list-segments"),
    ("list_calculated_metrics", "--list-calculated-metrics"),
    ("list_classification_datasets", "--list-classification-datasets"),
    ("list_snapshots", "--list-snapshots"),
    ("prune_snapshots", "--prune-snapshots"),
    ("trending_window", "--trending-window"),
    ("compare_with_prev", "--compare-with-prev"),
    ("inventory_summary", "--inventory-summary"),
    ("stats", "--stats"),
    ("interactive", "--interactive"),
    # Config / profile top-level modes also dispatched in _dispatch — without
    # this guard, push would silently win and the user's config inspection
    # request would be dropped. (--version and --help are intercepted by
    # argparse before _dispatch runs, so they never reach this validator.)
    ("show_config", "--show-config"),
    ("config_status", "--config-status"),
    ("validate_config", "--validate-config"),
    ("sample_config", "--sample-config"),
    ("profile_list", "--profile-list"),
    ("profile_add", "--profile-add"),
    ("profile_test", "--profile-test"),
    ("profile_show", "--profile-show"),
    ("profile_import", "--profile-import"),
    # Fast-path action flags only short-circuit in __main__.py when they are
    # argv[0]; if a user puts them after --push-to-notion (e.g.
    # ``--push-to-notion sdr.json --exit-codes``) dispatch reaches this
    # validator and push would silently win. Reject loudly here too.
    ("exit_codes", "--exit-codes"),
    ("explain_exit_code", "--explain-exit-code"),
    ("completion", "--completion"),
    ("notion_print_database_schema", "--notion-print-database-schema"),
)


def _reject_push_to_notion_conflicts(ns: argparse.Namespace) -> int:
    """Reject co-presence of --push-to-notion with another top-level mode.

    Without this guard, dispatch order would silently pick push and discard
    the user's other requested action (e.g. ``--push-to-notion file --diff a b``
    would push and ignore the diff). v1.18.0.
    """
    for attr, flag in _PUSH_TO_NOTION_CONFLICTS:
        val = getattr(ns, attr, None)
        if val is not None and val is not False:  # an empty value or 0 is still the option being given
            print(
                f"error: --push-to-notion cannot be combined with {flag}",
                file=sys.stderr,
            )
            return int(ExitCode.USAGE)
    if getattr(ns, "rsids", None):
        print(
            "error: --push-to-notion does not accept positional RSIDs (it republishes the given JSON file)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    return int(ExitCode.OK)


def _reject_standalone_mode_conflicts(ns: argparse.Namespace, mode_flag: str, *, sibling: bool) -> int:
    """Reject co-presence of a standalone Notion mode with any other top-level mode.

    The standalone Notion modes (``--notion-prune-orphans``,
    ``--notion-repair-database``, ``--notion-create-database``) own the whole
    run: combining one with any other top-level action would let dispatch order
    silently pick one and drop the other. Reuse the canonical
    :data:`_PUSH_TO_NOTION_CONFLICTS` enumeration (every non-generating
    top-level action — discovery/inspection, snapshot lifecycle, config/profile,
    fast-path) so newly-added modes are covered automatically, then reject
    generation (positional RSIDs), ``--push-to-notion``, and any sibling
    standalone mode the caller flags via ``sibling``.

    Returns ``ExitCode.USAGE`` (after printing to stderr) on conflict, else
    ``ExitCode.OK``. The mutual-exclusion of the standalone modes against each
    other is the caller's responsibility where a more specific message applies
    (e.g. prune + repair).
    """
    for attr, flag in _PUSH_TO_NOTION_CONFLICTS:
        val = getattr(ns, attr, None)
        if val is not None and val is not False:  # an empty value or 0 is still the option being given
            print(f"error: {mode_flag} cannot be combined with {flag}", file=sys.stderr)
            return int(ExitCode.USAGE)
    if bool(getattr(ns, "rsids", []) or []) or getattr(ns, "push_to_notion", None) is not None or sibling:
        print(f"error: {mode_flag} cannot be combined with generation or other modes", file=sys.stderr)
        return int(ExitCode.USAGE)
    return int(ExitCode.OK)


# Flags that cannot combine with --render-from (beyond the top-level actions
# argparse already rejects through the mutually exclusive group). Each is
# "set" when its value differs from the parser default. They either need a
# fresh capture (generation, snapshots, audits, git, retries, name lookup) or
# belong to another mode (diff, watch, batch, list/inspect, Notion).
_RENDER_FROM_CONFLICTS: tuple[tuple[str, str], ...] = (
    ("snapshot", "--snapshot"),
    ("auto_snapshot", "--auto-snapshot"),
    ("auto_prune", "--auto-prune"),
    ("keep_last", "--keep-last"),
    ("keep_since", "--keep-since"),
    ("git_commit", "--git-commit"),
    ("git_push", "--git-push"),
    ("git_message", "--git-message"),
    ("metrics_only", "--metrics-only"),
    ("dimensions_only", "--dimensions-only"),
    ("dry_run", "--dry-run"),
    ("audit_naming", "--audit-naming"),
    ("flag_stale", "--flag-stale"),
    ("quality_report", "--quality-report"),
    ("quality_policy", "--quality-policy"),
    ("fail_on_quality", "--fail-on-quality"),
    ("name_match", "--name-match"),
    ("interval", "--interval"),
    ("watch_threshold", "--watch-threshold"),
    ("workers", "--workers"),
    ("fail_fast", "--fail-fast"),
    ("sample_size", "--sample"),
    ("sample_seed", "--sample-seed"),
    ("sample_stratified", "--sample-stratified"),
    ("enable_cache", "--enable-cache"),
    ("clear_cache", "--clear-cache"),
    ("cache_ttl", "--cache-ttl"),
    ("cache_size", "--cache-size"),
    ("max_retries", "--max-retries"),
    ("retry_base_delay", "--retry-base-delay"),
    ("retry_max_delay", "--retry-max-delay"),
    ("filter", "--filter"),
    ("exclude", "--exclude"),
    ("sort", "--sort"),
    ("limit", "--limit"),
    ("side_by_side", "--side-by-side"),
    ("summary", "--summary"),
    ("ignore_fields", "--ignore-fields"),
    ("quiet_diff", "--quiet-diff"),
    ("diff_labels", "--diff-labels"),
    ("reverse_diff", "--reverse-diff"),
    ("warn_threshold", "--warn-threshold"),
    ("changes_only", "--changes-only"),
    ("show_only", "--show-only"),
    ("max_issues", "--max-issues"),
    ("extended_fields", "--extended-fields"),
    ("open", "--open"),
    ("show_timings", "--show-timings"),
    ("run_summary_json", "--run-summary-json"),
    ("profile_overwrite", "--profile-overwrite"),
    ("yes", "--yes"),
    ("config", "--config"),
    ("push_to_notion", "--push-to-notion"),
    ("notion_force_new", "--notion-force-new"),
    ("notion_registry_database", "--notion-registry-database"),
    ("no_notion_registry", "--no-notion-registry"),
    ("notion_prune_orphans", "--notion-prune-orphans"),
    ("notion_repair_database", "--notion-repair-database"),
    ("notion_create_database", "--notion-create-database"),
    ("notion_company", "--notion-company"),
    ("notion_database_title", "--notion-database-title"),
)


# Flags --render-from honors. Together with _RENDER_FROM_CONFLICTS and the
# actions group, every parser destination is classified; a meta-test fails on
# any new flag that is in neither list. Positional `rsids` is rejected by its
# own check in _reject_render_from_conflicts.
_RENDER_FROM_ACCEPTED: frozenset[str] = frozenset(
    {
        "format",
        "output",
        "output_dir",
        "template",
        "template_organization",
        "profile",
        "snapshot_dir",
        "agent_mode",
        "quiet",
        "log_level",
        "log_format",
        "color_theme",
    }
)


def _reject_render_from_conflicts(ns: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Reject --render-from combined with positional RSIDs, --format notion, or
    any flag in :data:`_RENDER_FROM_CONFLICTS`. Returns OK or USAGE."""
    if getattr(ns, "rsids", None):
        print(
            "error: --render-from does not accept positional RSIDs (it renders the given saved capture)",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    if getattr(ns, "format", None) == "notion":
        print(
            "error: --render-from does not publish to Notion; use --push-to-notion <JSON_FILE> instead",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    for attr, flag in _RENDER_FROM_CONFLICTS:
        if getattr(ns, attr, None) != parser.get_default(attr):
            print(f"error: --render-from cannot be combined with {flag}", file=sys.stderr)
            return int(ExitCode.USAGE)
    return int(ExitCode.OK)


def _dispatch_render_from(ns: argparse.Namespace, parser: argparse.ArgumentParser, argv: list[str]) -> int:
    """Validate and run --render-from (offline render of a saved capture)."""
    rc = _reject_render_from_conflicts(ns, parser)
    if rc != int(ExitCode.OK):
        return rc
    rc = _validate_template_modifiers(ns)
    if rc != int(ExitCode.OK):
        return rc
    # JSON is the one stdout-capable format, so --agent-mode pipes it.
    resolved_output = resolve_agent_output_path(
        ns,
        argv=argv,
        output_format=(ns.format or "excel"),
        stdout_formats=frozenset({"json"}),
    )
    from aa_auto_sdr.cli.commands import render_from as render_cmd

    return render_cmd.run(
        token=ns.render_from,
        output_dir=Path("-") if resolved_output == "-" else ns.output_dir,
        format_name=ns.format or "excel",
        profile=ns.profile,
        snapshot_dir=ns.snapshot_dir,
        template_path=getattr(ns, "template", None),
        template_organization=getattr(ns, "template_organization", None),
    )


def _repair_database_id(ns: argparse.Namespace) -> str | None:
    """The database that --notion-repair-database works on, or None after printing the error."""
    from aa_auto_sdr.output.notion_client_guard import resolve_notion_database_id

    database_id = resolve_notion_database_id(
        cli_override=getattr(ns, "notion_registry_database", None),
        disabled=False,
    )
    if not database_id:
        print(
            "error: --notion-repair-database requires NOTION_REGISTRY_DATABASE_ID or --notion-registry-database",
            file=sys.stderr,
        )
        return None
    return database_id


def _validate_notion_modifiers(ns: argparse.Namespace) -> int:
    """Reject mutually-incompatible Notion flag combinations.

    Returns ExitCode.OK if consistent, ExitCode.USAGE (with stderr
    message) otherwise.

    v1.19.0 rules:
      - --notion-registry-database X --no-notion-registry  (operator confusion)
      - --notion-registry-database X without a notion mode or repair (flag meaningless)
      - --no-notion-registry without a notion mode         (flag meaningless)
      Note: --notion-repair-database is exempt from the registry-database check because
      it legitimately uses --notion-registry-database as its database-id source.

    v1.20.0 rules:
      - --notion-prune-orphans / --notion-repair-database are standalone modes
      - --notion-company requires a notion mode
      - --yes (for notion) requires --notion-prune-orphans or --notion-repair-database
    """
    in_notion_mode = getattr(ns, "format", None) == "notion" or getattr(ns, "push_to_notion", None) is not None
    repair = bool(getattr(ns, "notion_repair_database", False))
    create = bool(getattr(ns, "notion_create_database", False))

    # v1.21.0 — --notion-database-title is meaningless without --notion-create-database.
    if getattr(ns, "notion_database_title", None) is not None and not create:
        print(
            "error: --notion-database-title requires --notion-create-database",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)

    # v1.19.0 — mutual rejection of the two registry flags.
    if getattr(ns, "notion_registry_database", None) is not None and getattr(ns, "no_notion_registry", False):
        print(
            "error: --notion-registry-database and --no-notion-registry cannot be combined",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)

    # v1.19.0 — registry flags require a notion mode.
    # Exempt repair and create: --notion-repair-database and
    # --notion-create-database legitimately consume --notion-registry-database
    # (repair as its database-id source; create to detect an already-configured
    # registry for the warn-but-proceed signal) without entering in_notion_mode.
    has_registry = getattr(ns, "notion_registry_database", None) is not None
    if has_registry and not in_notion_mode and not repair and not create:
        print(
            "error: --notion-registry-database requires --format notion or --push-to-notion",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    if getattr(ns, "no_notion_registry", False) and not in_notion_mode:
        print(
            "error: --no-notion-registry requires --format notion or --push-to-notion",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)

    prune = bool(getattr(ns, "notion_prune_orphans", False))

    # v1.20.0 / v1.21.0 — prune, repair, and create are standalone modes: each
    # rejects co-presence with any other top-level mode (see
    # _reject_standalone_mode_conflicts). They also cannot be combined with
    # each other; prune + repair keeps its own specific message.
    if prune and repair:
        print(
            "error: --notion-prune-orphans and --notion-repair-database cannot be combined",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)
    if prune or repair:
        mode = "--notion-prune-orphans" if prune else "--notion-repair-database"
        rc = _reject_standalone_mode_conflicts(ns, mode, sibling=create)
        if rc != int(ExitCode.OK):
            return rc

    if repair and _repair_database_id(ns) is None:
        return int(ExitCode.USAGE)

    # v1.21.0 — --notion-create-database is a standalone mode (see
    # _reject_standalone_mode_conflicts).
    if create:
        rc = _reject_standalone_mode_conflicts(ns, "--notion-create-database", sibling=(prune or repair))
        if rc != int(ExitCode.OK):
            return rc

    if getattr(ns, "notion_company", None) is not None and not (in_notion_mode or repair):
        print(
            "error: --notion-company requires --format notion, --push-to-notion, or --notion-repair-database",
            file=sys.stderr,
        )
        return int(ExitCode.USAGE)

    # v1.20.0 — --yes in a pure notion-modifier context (no snapshot prune, no
    # generate) must target a destructive mode. This guard only fires when the
    # user invokes --yes alongside notion flags but without a destructive
    # notion action. It does NOT fire for --prune-snapshots --yes (snapshots
    # command handles that) or generate/batch --yes (accepted for parity).
    yes = getattr(ns, "yes", False)
    if yes and not (prune or repair or create):
        has_snapshot_prune = bool(getattr(ns, "prune_snapshots", False))
        notion_flags_only = (
            in_notion_mode
            or has_registry
            or bool(getattr(ns, "no_notion_registry", False))
            or getattr(ns, "notion_company", None) is not None
        )
        if notion_flags_only and not has_snapshot_prune:
            print(
                "error: --yes only applies to --notion-prune-orphans, --notion-repair-database, or --notion-create-database",
                file=sys.stderr,
            )
            return int(ExitCode.USAGE)

    return int(ExitCode.OK)


def _reject_bad_identifiers(ns: argparse.Namespace) -> int:
    """Reject a report-suite identifier that is empty or starts with ``--``.

    An empty one mostly comes from an unset shell variable.

    argparse reads a token with a space in it, like ``"--completion bash"``,
    as a positional value even when it starts with ``--``. Without this check
    the tool would resolve credentials, sign in, and look the token up as a
    report-suite name. Two hyphens only: a real report-suite name can start
    with one. Runs before any credential, client, or network work. Diff and
    render-from tokens, file paths, and other flag values are not checked.
    Returns OK or USAGE."""
    candidates: list[str] = list(getattr(ns, "rsids", None) or [])
    candidates.extend(getattr(ns, "batch", None) or [])
    # Actions that take their report-suite identifier inline.
    for attr in (
        "describe_reportsuite",
        "list_metrics",
        "list_dimensions",
        "list_segments",
        "list_calculated_metrics",
        "list_classification_datasets",
    ):
        value = getattr(ns, attr, None)
        if isinstance(value, str):
            candidates.append(value)
    for value in candidates:
        if value.startswith("--") or not value.strip():
            message = (
                f"identifier '{value}' looks like a flag; pass the flag and its value as "
                "separate arguments (do not quote them together)"
                if value.strip()
                else "a report suite identifier is empty; check that the variable it comes from is set"
            )
            if is_stdout_path(getattr(ns, "output", None)):
                from aa_auto_sdr.output.error_envelope import emit_error_envelope

                emit_error_envelope(ValueError(message), ExitCode.USAGE.value)
            else:
                print(f"error: {message}", file=sys.stderr, flush=True)
            return ExitCode.USAGE.value
    return ExitCode.OK.value


def _explicit_format(ns: argparse.Namespace, argv: list[str]) -> str | None:
    """The `--format` value for --show-config, --config-status and --profile-test.

    These commands print JSON only when `--format json` is on the command
    line. The `--agent-mode` preset alone does not switch them to JSON, so
    their text output stays as it was for runs that already use the preset."""
    from aa_auto_sdr.cli.agent_output import _option_was_explicit

    if getattr(ns, "agent_mode", False) and not _option_was_explicit("--format", argv):
        return None
    explicit: str | None = ns.format
    return explicit


def run(argv: list[str]) -> int:
    """CLI entry point. Runs one command and forgets the `--config` path of the run after it.

    The path is module state in `core.credentials`. Clearing it here keeps a
    second `run()` call in the same process, or a caller that uses the lookup
    after `run()`, from reading the `--config` file of an earlier run.

    The printed notices, the caches, the timings and the color theme are module state too.
    Each run starts without those of an earlier one."""
    from aa_auto_sdr.core import colors, credentials, notices, run_state, timings

    notices.reset()
    run_state.reset()
    timings.disable()
    timings.clear()
    colors.set_theme("default")
    try:
        return _run(argv)
    finally:
        credentials.set_config_path(None)
        hide_values({})


def _early_error(ns: argparse.Namespace, message: str, exit_code: int, *, code: str | None = None) -> int:
    """Report an error found before any command runs. Returns `exit_code`.

    A run that writes its result to stdout gets the JSON error envelope on
    stderr, like every later error of such a run. An error with a code of the
    credentials standard is first printed as `Error [code]: message`, so that
    a tool that runs this one as a child process can find it."""
    if code:
        print(f"Error [{code}]: {message}", file=sys.stderr, flush=True)
    if is_stdout_path(getattr(ns, "output", None)):
        from aa_auto_sdr.output.error_envelope import emit_error_envelope

        error_class = ValueError if exit_code == ExitCode.USAGE.value else ConfigError
        emit_error_envelope(error_class(message), exit_code)
    elif not code:
        print(f"error: {message}", file=sys.stderr)
    return exit_code


_INTERRUPTED = 130  # the shell's code for Ctrl+C


def _uses_error_envelope(ns: argparse.Namespace) -> bool:
    """True for a run that promises the JSON error envelope: a comparison, an
    offline render or one generated SDR, with its result on stdout."""
    return is_stdout_path(ns.output) and (
        ns.diff is not None
        or ns.compare_with_prev
        or ns.render_from is not None
        or not (_non_generating_action_selected(ns) or ns.watch or ns.batch or len(ns.rsids) > 1)
    )


def _unhandled_exit_code(exc: BaseException) -> int | None:
    """The exit code of an error that no command handled.

    None means a bug in the tool, which keeps its traceback."""
    if isinstance(exc, KeyboardInterrupt):
        return _INTERRUPTED
    if isinstance(exc, AaAutoSdrError):
        return exc.exit_code.value
    return ExitCode.OUTPUT.value if isinstance(exc, OSError) else None


def _report_unhandled(ns: argparse.Namespace, exc: BaseException, exit_code: int) -> None:
    """Print an error that no command handled, in the form that the run promises."""
    if exit_code == _INTERRUPTED:
        exc = KeyboardInterrupt("cancelled")
    if _uses_error_envelope(ns):
        from aa_auto_sdr.output.error_envelope import emit_error_envelope

        emit_error_envelope(exc, exit_code)
    else:
        text = str(exc) if exit_code == _INTERRUPTED else f"error: {exc}"
        print(redact_text(text), file=sys.stderr, flush=True)


def _run(argv: list[str]) -> int:
    """Parse the command line and run one command.

    Order of namespace mutations (each step reads the post-step state of
    the previous one):
      1. ``parser.parse_args(argv)`` — argparse defaults applied.
      2. ``_apply_agent_mode_defaults`` — `--agent-mode` preset fills in
         `format` / `output` / `log_format` for options the user did not
         explicitly pass on argv.
      3. Validate v1.10.0 sampling flag combinations; raise
         ``SystemExit(USAGE)`` if invalid.
      4. quiet-from-output prelude — if the resolved `output` or
         `run_summary_json` targets stdout and `--quiet` was not explicit,
         flip ``ns.quiet = True`` so INFO records do not leak onto stderr
         alongside the stdout payload.
      5. ``setup_logging(ns)`` — wires console + file handlers from the
         now-final ``ns``.

    After step 4, ``ns`` is read-only by convention; downstream dispatch
    threads ``argv`` separately so per-command resolvers can re-derive
    explicit-vs-implicit decisions without re-mutating the namespace.
    """
    parser = build_parser()
    ns = parser.parse_args(argv)
    _apply_agent_mode_defaults(ns, argv, known_long_options=_configured_long_options(parser))

    # An identifier that is given twice is one suite, for every command. A
    # command that takes names also drops a name and an RSID of one suite.
    ns.rsids = list(dict.fromkeys(ns.rsids))
    if ns.batch:
        ns.batch = list(dict.fromkeys(ns.batch))

    # A flag passed as one quoted token must not reach credential resolution.
    rc = _reject_bad_identifiers(ns)
    if rc != ExitCode.OK.value:
        return rc

    # An empty --profile, e.g. from an unset shell variable, has always meant
    # "no profile": the lookup goes on to AA_PROFILE and the other sources.
    if ns.profile == "":
        ns.profile = None

    # --config and --profile both name the credential, so giving both is an
    # error. Checked before any command so that no lookup runs with both set.
    # An empty --config counts as not given; the credential lookup warns about it.
    if ns.config not in (None, "") and ns.profile is not None:
        message = "--profile and --config cannot be used together. Give one of them."
        if (ns.show_config or ns.config_status) and _explicit_format(ns, argv) == "json":
            # The config check reports this problem in its JSON too, as it does every other one.
            from aa_auto_sdr.cli.commands import config as config_cmd

            config_cmd.print_config_check_json(profile=ns.profile, config=ns.config)
        return _early_error(ns, message, ExitCode.USAGE.value, code="profile_and_config_both_given")
    # --profile-test names a profile too, so the message names the option the person typed.
    # An empty name still counts as the option being given.
    if ns.config not in (None, "") and ns.profile_test is not None:
        message = "--profile-test and --config cannot be used together. Give one of them."
        return _early_error(ns, message, ExitCode.USAGE.value, code="profile_and_config_both_given")
    from aa_auto_sdr.core import credentials

    credentials.set_config_path(ns.config)

    # The profile name also selects the snapshot folder, so it is checked
    # before any command builds a path from it. The two config check commands
    # are left out: they report an invalid name themselves, also as JSON.
    if ns.profile is not None and not (ns.show_config or ns.config_status):
        from aa_auto_sdr.core import profiles

        try:
            profiles.check_profile_name(ns.profile)
        except ConfigError as exc:
            return _early_error(ns, str(exc), ExitCode.CONFIG.value, code=exc.code)

    # v1.10.0 — sampling flag mode-scoping. Uses raise SystemExit (not return)
    # so the exit happens before setup_logging/run_start fire — matches argparse's
    # own behavior on usage errors and keeps stderr-only output for these failures.
    # (Contrast with the retry-policy block below, which returns ExitCode.USAGE.value
    # after setup_logging has already wired handlers — that path logs run_complete.)
    is_batch = bool(getattr(ns, "batch", None)) or len(getattr(ns, "rsids", []) or []) >= 2
    if ns.sample_size is not None:
        if ns.sample_size < 1:
            print(f"error: --sample must be >= 1, got {ns.sample_size}", file=sys.stderr)
            raise SystemExit(ExitCode.USAGE.value)
        if not is_batch:
            print("error: --sample requires --batch", file=sys.stderr)
            raise SystemExit(ExitCode.USAGE.value)
    if ns.sample_seed is not None and ns.sample_size is None:
        print("error: --sample-seed requires --sample", file=sys.stderr)
        raise SystemExit(ExitCode.USAGE.value)
    if ns.sample_stratified and ns.sample_size is None:
        print("error: --sample-stratified requires --sample", file=sys.stderr)
        raise SystemExit(ExitCode.USAGE.value)

    # v1.7.0 — resolve retry policy before any auth or expensive work so
    # cross-flag errors (e.g. retry_max_delay < retry_base_delay) fail-fast
    # with USAGE rather than after a network round-trip.
    try:
        ns.retry_policy = _resolve_retry_policy(ns)
    except ValueError as e:
        # Map internal field names to user-facing flag names so the user gets
        # an actionable error without needing the library's vocabulary.
        msg = (
            str(e)
            .replace("max_delay", "--retry-max-delay")
            .replace("base_delay", "--retry-base-delay")
            .replace("max_retries", "--max-retries")
        )
        print(f"error: {msg}", file=sys.stderr)
        return ExitCode.USAGE.value
    _derive_quiet_from_output_destination(ns)
    setup_logging(ns)
    run_mode = infer_run_mode(ns)
    logger.info(
        "run_start run_mode=%s",
        run_mode,
        extra={
            "run_mode": run_mode,
            "argv_summary": _argv_summary(argv),
            "agent_mode": getattr(ns, "agent_mode", False),
        },
    )
    started = time.monotonic()
    agent_mode = getattr(ns, "agent_mode", False)
    try:
        exit_code = _dispatch(ns, parser, argv)
    except (Exception, KeyboardInterrupt) as exc:
        unhandled_code = _unhandled_exit_code(exc)
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.error(
            "run_failure error_class=%s",
            type(exc).__name__,
            extra={
                "exit_code": ExitCode.GENERIC.value if unhandled_code is None else unhandled_code,
                "error_class": type(exc).__name__,
                "duration_ms": duration_ms,
                "agent_mode": agent_mode,
            },
        )
        if unhandled_code is None:
            raise
        # Last, so that the error is the last line on stderr.
        _report_unhandled(ns, exc, unhandled_code)
        return unhandled_code
    duration_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        "run_complete exit_code=%s duration_ms=%s",
        exit_code,
        duration_ms,
        extra={"exit_code": exit_code, "duration_ms": duration_ms, "agent_mode": agent_mode},
    )
    return exit_code


def _dispatch(ns: argparse.Namespace, parser: argparse.ArgumentParser, argv: list[str]) -> int:
    """Run the command that the flags select.

    Each group returns the exit code when it handles the run, and None when
    the next group must be asked. Two actions never get here together, because
    the parser or a check rejects them. The order still decides which error a
    person sees when more than one thing is wrong. SDR generation is last
    because it has no flag of its own."""
    # --render-from owns the whole run and validates its own flag set first,
    # so every rejection names --render-from.
    if getattr(ns, "render_from", None) is not None:
        return _dispatch_render_from(ns, parser, argv)

    for validate in (
        _validate_watch_modifiers,
        _validate_dry_run,
        _validate_git_modifiers,
        _validate_template_modifiers,
        _validate_notion_modifiers,
    ):
        rc = validate(ns)
        if rc != int(ExitCode.OK):
            return rc

    handled = _run_notion_command(ns, argv)
    if handled is not None:
        return handled

    from aa_auto_sdr.core import colors

    colors.set_theme(getattr(ns, "color_theme", "default"))

    for step in (
        _check_positionals,
        _apply_quality_options,
        _run_config_command,
        _run_report_command,
        _run_snapshot_command,
        _run_profile_command,
        _run_reference_command,
        _run_discovery_command,
        _run_diff_command,
    ):
        handled = step(ns, argv)
        if handled is not None:
            return handled
    return _run_generation(ns, parser, argv)


def _run_notion_command(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """The Notion commands: publish a saved SDR, and maintain the registry."""
    notion_action = ns.notion_prune_orphans or ns.notion_repair_database or ns.notion_create_database
    if ns.push_to_notion is not None or notion_action or ns.notion_print_database_schema:
        rc = _reject_push_to_notion_conflicts(ns) if ns.push_to_notion is not None else int(ExitCode.OK)
        rc = rc or _reject_quality_flags(ns)
        if rc != int(ExitCode.OK):
            return rc

    # v1.18.0 — --push-to-notion is a top-level mode. Dispatch before any
    # generate/discovery branch so it short-circuits cleanly. Registry path
    # falls back to the input file's parent dir when --output-dir is left at
    # its default of CWD; explicit --output-dir wins.
    if ns.push_to_notion is not None:
        from aa_auto_sdr.cli.commands.push_to_notion import run_push_to_notion

        # Detect explicit --output-dir from argv rather than comparing the
        # resolved value to Path("."). Otherwise `--output-dir .` would be
        # indistinguishable from the parser default and the registry would be
        # written beside the input JSON instead of cwd, contradicting the
        # "explicit --output-dir wins" contract. Stop scanning at the argparse
        # end-of-options marker `--` so a literal filename "--output-dir"
        # after `--` is not mistaken for the flag.
        output_dir_explicit = False
        for tok in argv:
            if tok == "--":
                break
            if tok == "--output-dir" or tok.startswith("--output-dir="):
                output_dir_explicit = True
                break
        output_dir = getattr(ns, "output_dir", None)
        explicit_output_dir = str(output_dir) if output_dir_explicit and output_dir is not None else None
        return run_push_to_notion(
            ns.push_to_notion,
            output_dir=explicit_output_dir,
            force_new=getattr(ns, "notion_force_new", False),
            notion_registry_database=getattr(ns, "notion_registry_database", None),
            no_notion_registry=getattr(ns, "no_notion_registry", False),
            notion_company=getattr(ns, "notion_company", None),
        )

    # v1.20.0 — standalone Notion maintenance modes.
    if getattr(ns, "notion_prune_orphans", False):
        from aa_auto_sdr.cli.commands.notion_prune import run_notion_prune_orphans

        return run_notion_prune_orphans(getattr(ns, "output_dir", None), dry_run=not getattr(ns, "yes", False))

    if getattr(ns, "notion_repair_database", False):
        from aa_auto_sdr.cli.commands.notion_repair import run_notion_repair_database

        db_id = _repair_database_id(ns)
        if db_id is None:
            return int(ExitCode.USAGE)
        return run_notion_repair_database(db_id, dry_run=not getattr(ns, "yes", False))

    if getattr(ns, "notion_create_database", False):
        from aa_auto_sdr.cli.commands.notion_create import DEFAULT_REGISTRY_TITLE, run_notion_create_database
        from aa_auto_sdr.output.notion_client_guard import resolve_notion_database_id

        already = resolve_notion_database_id(
            cli_override=getattr(ns, "notion_registry_database", None),
            disabled=False,
        )
        return run_notion_create_database(
            title=getattr(ns, "notion_database_title", None) or DEFAULT_REGISTRY_TITLE,
            dry_run=not getattr(ns, "yes", False),
            registry_already_configured=bool(already),
        )

    # Print-and-exit, no credentials and no Notion call. The __main__.py fast
    # path handles the bare form; this branch serves every other position
    # (e.g. `--quiet --notion-print-database-schema`). Positional arguments
    # would be silently dropped, so reject them like the fast path used to.
    if getattr(ns, "notion_print_database_schema", False):
        if ns.rsids:
            print(
                "error: --notion-print-database-schema cannot be combined with positional arguments",
                file=sys.stderr,
                flush=True,
            )
            return ExitCode.USAGE.value
        from aa_auto_sdr.cli.commands.notion_schema import run_notion_print_schema

        return run_notion_print_schema()
    return None


def _check_positionals(ns: argparse.Namespace, argv: list[str]) -> int | None:  # noqa: ARG001 — all groups take the same arguments
    """Reject RSIDs that the selected action would ignore."""
    rsids: list[str] = list(ns.rsids)
    # Reject positional RSIDs combined with actions that take their identifier
    # inline. Without this guard, `aa_auto_sdr --list-metrics RS1 RS2` would
    # silently drop RS2 (the user likely meant "list metrics for both" — fail
    # loud rather than ignore). The diff and snapshot-lifecycle actions have
    # their own action-specific positional limits below.
    _inline_id_actions = (
        ("describe_reportsuite", "--describe-reportsuite"),
        ("list_metrics", "--list-metrics"),
        ("list_dimensions", "--list-dimensions"),
        ("list_segments", "--list-segments"),
        ("list_calculated_metrics", "--list-calculated-metrics"),
        ("list_classification_datasets", "--list-classification-datasets"),
        ("profile_add", "--profile-add"),
        ("profile_test", "--profile-test"),
        ("profile_show", "--profile-show"),
    )
    for attr, flag in _inline_id_actions:
        # An empty value is still the option being given.
        if getattr(ns, attr) is not None and rsids:
            print(
                f"error: {flag} takes its RSID inline; extra positional arguments are not supported",
                file=sys.stderr,
                flush=True,
            )
            return ExitCode.USAGE.value
    if ns.profile_import and rsids:
        print(
            "error: --profile-import takes <NAME> <FILE> inline; extra positional arguments are not supported",
            file=sys.stderr,
            flush=True,
        )
        return ExitCode.USAGE.value
    return None


def _apply_quality_options(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """Load --quality-policy, and reject the quality flags where no audit runs."""
    # v1.12.0 — load --quality-policy file (if any) and fill unset CLI fields
    # before any branch can read them. CLI flags always win.
    if getattr(ns, "quality_policy", None) is not None:
        from aa_auto_sdr.sdr.quality_policy import apply_policy_defaults, load_policy

        try:
            policy = load_policy(ns.quality_policy)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr, flush=True)
            return ExitCode.CONFIG.value
        explicit = {tok.lstrip("-").replace("-", "_") for tok in argv if tok.startswith("--")}
        apply_policy_defaults(cli_namespace=ns, policy=policy, explicitly_set=explicit)
        # Naming rules + reasoned exceptions have no CLI equivalent; they
        # travel to the quality engine as one object.
        ns.quality_rules = policy.rules
        logger.info(
            "quality_policy_loaded policy_path=%s fail_on_quality=%s quality_report=%s",
            ns.quality_policy,
            policy.fail_on_quality.value if policy.fail_on_quality else None,
            policy.quality_report,
            extra={
                "policy_path": str(ns.quality_policy),
                "fail_on_quality": policy.fail_on_quality.value if policy.fail_on_quality else None,
                "quality_report": policy.quality_report,
            },
        )

    rc = _reject_quality_flags(ns)
    if rc != int(ExitCode.OK):
        return rc

    _apply_quality_auto_enable(ns)
    return None


def _run_config_command(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """The commands that show, check or add credentials."""
    # Profile/config actions
    if ns.profile_add is not None:  # an empty name reaches the name check
        return config_cmd.profile_add(ns.profile_add)
    if ns.show_config:
        return config_cmd.show_config(profile=ns.profile, format_name=_explicit_format(ns, argv))

    # v1.2 — config introspection actions (no auth required)
    if ns.config_status:
        return config_cmd.config_status(profile=ns.profile, format_name=_explicit_format(ns, argv))
    if ns.validate_config:
        return config_cmd.validate_config(profile=ns.profile)
    if ns.sample_config:
        return config_cmd.sample_config()
    return None


def _run_report_command(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """Inventory, trending, watch, compare, stats and the interactive menu."""
    rsids: list[str] = list(ns.rsids)
    # v1.11.0 — inventory-summary action
    if ns.inventory_summary:
        from aa_auto_sdr.cli.commands import inventory as inventory_cmd

        return inventory_cmd.run(
            rsids=rsids,
            profile=ns.profile,
            format_name=ns.format,
            retry_policy=ns.retry_policy,
            name_match=ns.name_match,
        )

    # v1.13.0 — trending-window action
    if ns.trending_window is not None:
        from aa_auto_sdr.cli.commands import trending as trending_cmd

        # `ns.ignore_fields` is a CSV string (parser stores it as-is); split
        # before passing to the trending handler so we get field names, not
        # individual characters. Mirrors the --diff branch's pattern.
        ignore = tuple(f.strip() for f in (ns.ignore_fields or "").split(",") if f.strip())
        return trending_cmd.run(
            rsids=rsids,
            duration=ns.trending_window,
            snapshot_dir=ns.snapshot_dir,
            profile=ns.profile,
            format_name=ns.format,
            output=ns.output,
            extended_fields=ns.extended_fields,
            ignore_fields=ignore,
        )

    # v1.14.0 — watch action
    if getattr(ns, "watch", False):
        from aa_auto_sdr.cli.commands import watch as watch_cmd

        return watch_cmd.run(ns)

    # v1.13.0 — compare-with-prev action (sugar over --diff)
    if ns.compare_with_prev:
        from aa_auto_sdr.cli.commands import compare_with_prev as compare_cmd

        return compare_cmd.run(rsids=rsids, **_comparison_options(ns, argv))

    # v1.2 — stats action
    if ns.stats:
        from aa_auto_sdr.cli.commands import stats as stats_cmd

        return stats_cmd.run(
            rsids=rsids,
            profile=ns.profile,
            format_name=ns.format,
            retry_policy=ns.retry_policy,
            name_match=ns.name_match,
        )

    # v1.2 — interactive action
    if ns.interactive:
        from aa_auto_sdr.cli.commands import interactive as interactive_cmd

        return interactive_cmd.run(profile=ns.profile, retry_policy=ns.retry_policy)
    return None


def _run_snapshot_command(ns: argparse.Namespace, argv: list[str]) -> int | None:  # noqa: ARG001 — all groups take the same arguments
    """List or prune saved snapshots."""
    rsids: list[str] = list(ns.rsids)
    # v1.1 — snapshot lifecycle. Optional positional <RSID> narrows to one suite;
    # multiple positionals are a usage error (the filter is single-valued).
    if ns.list_snapshots:
        if len(rsids) > 1:
            print(
                "error: --list-snapshots accepts at most one positional <RSID> filter",
                file=sys.stderr,
                flush=True,
            )
            return ExitCode.USAGE.value
        from aa_auto_sdr.cli.commands import snapshots as snap_cmd

        # Pass raw ns.snapshot_dir (not resolve_snapshot_dir) so the
        # "requires --profile or --snapshot-dir" guard inside list_run
        # can fire when the user sets neither.
        return snap_cmd.list_run(
            profile=ns.profile,
            rsid=rsids[0] if rsids else None,
            format_name=ns.format,
            snapshot_dir=ns.snapshot_dir,
        )
    if ns.prune_snapshots:
        if len(rsids) > 1:
            print(
                "error: --prune-snapshots accepts at most one positional <RSID> filter",
                file=sys.stderr,
                flush=True,
            )
            return ExitCode.USAGE.value
        from aa_auto_sdr.cli.commands import snapshots as snap_cmd

        # Pass raw ns.snapshot_dir (not resolve_snapshot_dir) so the
        # "requires --profile or --snapshot-dir" guard inside prune_run
        # can fire when the user sets neither.
        return snap_cmd.prune_run(
            profile=ns.profile,
            rsid=rsids[0] if rsids else None,
            keep_last=ns.keep_last,
            keep_since=ns.keep_since,
            dry_run=ns.dry_run,
            assume_yes=ns.yes,
            snapshot_dir=ns.snapshot_dir,
        )
    return None


def _run_profile_command(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """List, test, show or import a profile."""
    # v1.1 — profile commands
    if ns.profile_list:
        from aa_auto_sdr.cli.commands import profiles as prof_cmd

        return prof_cmd.list_run(format_name=ns.format)
    if ns.profile_test is not None:  # an empty name reaches the name check
        from aa_auto_sdr.cli.commands import profiles as prof_cmd

        return prof_cmd.test_run(ns.profile_test, retry_policy=ns.retry_policy, format_name=_explicit_format(ns, argv))
    if ns.profile_show is not None:  # an empty name reaches the name check
        from aa_auto_sdr.cli.commands import profiles as prof_cmd

        return prof_cmd.show_run(ns.profile_show)
    if ns.profile_import:
        from aa_auto_sdr.cli.commands import profiles as prof_cmd

        name, src_path = ns.profile_import
        return prof_cmd.import_run(name, src_path, overwrite=ns.profile_overwrite)
    return None


def _run_reference_command(ns: argparse.Namespace, argv: list[str]) -> int | None:  # noqa: ARG001 — all groups take the same arguments
    """Exit codes and shell completion."""
    # Fast-path actions (also reachable via slow path if positional ordering forced argparse)
    if ns.exit_codes:
        from aa_auto_sdr.cli.commands.exit_codes import run_list_exit_codes

        return run_list_exit_codes()
    if ns.explain_exit_code is not None:
        from aa_auto_sdr.cli.commands.exit_codes import run_explain_exit_code

        return run_explain_exit_code(ns.explain_exit_code)
    if ns.completion:
        from aa_auto_sdr.cli.commands.completion import run_completion

        return run_completion(ns.completion)
    return None


def _run_discovery_command(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """List report suites, or the components of one."""
    # Discovery + inspect actions
    if ns.list_reportsuites:
        from aa_auto_sdr.cli.commands import discovery as discovery_cmd

        return discovery_cmd.run_list_reportsuites(**_list_options(ns, argv))
    if ns.list_virtual_reportsuites:
        from aa_auto_sdr.cli.commands import discovery as discovery_cmd

        return discovery_cmd.run_list_virtual_reportsuites(**_list_options(ns, argv))
    if ns.describe_reportsuite is not None:
        from aa_auto_sdr.cli.commands import inspect as inspect_cmd

        return inspect_cmd.run_describe_reportsuite(
            identifier=ns.describe_reportsuite,
            profile=ns.profile,
            format_name=ns.format,
            output=_list_output(ns, argv),
            retry_policy=ns.retry_policy,
            name_match=ns.name_match,
        )

    list_inspect_actions = (
        ("list_metrics", "run_list_metrics"),
        ("list_dimensions", "run_list_dimensions"),
        ("list_segments", "run_list_segments"),
        ("list_calculated_metrics", "run_list_calculated_metrics"),
        ("list_classification_datasets", "run_list_classification_datasets"),
    )
    for attr, fn_name in list_inspect_actions:
        identifier = getattr(ns, attr)
        if identifier is not None:
            from aa_auto_sdr.cli.commands import inspect as inspect_cmd

            handler = getattr(inspect_cmd, fn_name)
            code: int = handler(identifier=identifier, name_match=ns.name_match, **_list_options(ns, argv))
            return code
    return None


def _run_diff_command(ns: argparse.Namespace, argv: list[str]) -> int | None:
    """Compare two snapshots."""
    rsids: list[str] = list(ns.rsids)
    # Diff (v0.7) — snapshot comparison
    if ns.diff:
        if rsids:
            print("error: --diff cannot be combined with positional RSIDs", file=sys.stderr, flush=True)
            return ExitCode.USAGE.value
        from aa_auto_sdr.cli.commands import diff as diff_cmd

        return diff_cmd.run(a=ns.diff[0], b=ns.diff[1], **_comparison_options(ns, argv))
    return None


def _run_generation(ns: argparse.Namespace, parser: argparse.ArgumentParser, argv: list[str]) -> int:
    """Generate the SDR of one report suite, or of a batch."""
    rsids: list[str] = list(ns.rsids)
    # v1.2.1 — both want stdout: reject before any work happens.
    if ns.run_summary_json == "-" and ns.output == "-":
        error = OutputError("--run-summary-json - and --output - both want stdout (use a path for one)")
        _report_unhandled(ns, error, ExitCode.OUTPUT.value)
        return ExitCode.OUTPUT.value

    # Combine explicit --batch flag with positional RSIDs into a single list.
    # `--batch RS1 RS2` is the original v0.5 form; `aa_auto_sdr RS1 RS2` (v1.1+) is
    # the auto-inferred shorthand. Mixing them is rejected for clarity.
    explicit_batch = bool(ns.batch)
    if explicit_batch and rsids:
        print(
            "error: cannot combine --batch with positional RSIDs (use one form or the other)",
            file=sys.stderr,
            flush=True,
        )
        return ExitCode.USAGE.value
    if explicit_batch:
        rsids = list(ns.batch)

    # No identifiers at all and no other action matched → usage error.
    if not rsids:
        parser.print_usage(sys.stderr)
        return ExitCode.USAGE.value

    # Route to batch if EITHER --batch was explicit OR multiple positionals were
    # given. Single positional with no --batch goes through the single-generate
    # path. (Note: `--batch RS1` with one RSID still uses batch — the flag opts in
    # to the batch summary banner / partial-success exit code even for one RSID.)
    if explicit_batch or len(rsids) > 1:
        resolved_output = resolve_agent_output_path(
            ns,
            argv=argv,
            output_format=(ns.format or "excel"),
            stdout_formats=frozenset(),
        )
        if resolved_output == "-":
            print(
                "error: --output - is ambiguous for batch runs "
                "(multiple SDRs cannot share a single stream); use --output-dir instead",
                file=sys.stderr,
                flush=True,
            )
            return ExitCode.OUTPUT.value
        from aa_auto_sdr.cli.commands import batch as batch_cmd

        return batch_cmd.run(
            rsids=rsids,
            output_dir=ns.output_dir,
            workers=ns.workers,
            fail_fast=ns.fail_fast,
            enable_cache=ns.enable_cache,
            clear_cache=ns.clear_cache,
            cache_ttl=ns.cache_ttl,
            cache_size=ns.cache_size,
            sample_size=ns.sample_size,
            sample_seed=ns.sample_seed,
            sample_stratified=ns.sample_stratified,
            **_generation_options(ns),
        )

    # Single identifier → generate. Default --format to "excel" if omitted.
    resolved_output = resolve_agent_output_path(
        ns,
        argv=argv,
        output_format=(ns.format or "excel"),
        stdout_formats=frozenset(),
    )
    # The dry-run preview is plain text; stdout under --output - carries only JSON.
    if ns.dry_run and resolved_output == "-":
        print(
            "error: --dry-run prints a text preview and cannot be used with --output -",
            file=sys.stderr,
            flush=True,
        )
        return ExitCode.USAGE.value
    output_dir: Path = Path("-") if resolved_output == "-" else ns.output_dir
    from aa_auto_sdr.cli.commands import generate as generate_cmd

    return generate_cmd.run(rsid=rsids[0], output_dir=output_dir, **_generation_options(ns))


def _list_output(ns: argparse.Namespace, argv: list[str]) -> str | None:
    return resolve_agent_output_path(
        ns,
        argv=argv,
        output_format=(ns.format or "json"),
        stdout_formats=DISCOVERY_STDOUT_FORMATS,
    )


def _list_options(ns: argparse.Namespace, argv: list[str]) -> dict[str, Any]:
    """The options that every `--list-...` command takes."""
    return {
        "profile": ns.profile,
        "format_name": ns.format,
        "output": _list_output(ns, argv),
        "name_filter": ns.filter,
        "name_exclude": ns.exclude,
        "sort_field": ns.sort,
        "limit": ns.limit,
        "retry_policy": ns.retry_policy,
    }


def _comparison_options(ns: argparse.Namespace, argv: list[str]) -> dict[str, Any]:
    """The options that --diff and --compare-with-prev share."""
    labels: tuple[str, str] | None = None
    if ns.diff_labels:
        # `--diff-labels A=baseline B=candidate` → ("baseline", "candidate")
        a_label = ns.diff_labels[0].split("=", 1)[-1]
        b_label = ns.diff_labels[1].split("=", 1)[-1]
        labels = (a_label, b_label)
    return {
        "format_name": ns.format,
        "output": resolve_agent_output_path(
            ns,
            argv=argv,
            output_format=(ns.format or "console"),
            stdout_formats=DIFF_STDOUT_FORMATS,
        ),
        "profile": ns.profile,
        "snapshot_dir": resolve_snapshot_dir(ns),
        "side_by_side": ns.side_by_side,
        "summary": ns.summary,
        # CSV strings on the namespace; split them before frozenset, which
        # would otherwise make a set of characters.
        "ignore_fields": frozenset(f.strip() for f in (ns.ignore_fields or "").split(",") if f.strip()),
        "show_only": frozenset(t.strip() for t in (ns.show_only or "").split(",") if t.strip()),
        "extended_fields": ns.extended_fields,
        # NOTE: ``quiet`` is the *renderer-level* "drop unchanged trailers"
        # flag — distinct from the *logger-level* quiet that the prelude in
        # ``run()`` already applied to ``ns.quiet`` for stdout-bound runs.
        # Don't conflate them: pass only ``ns.quiet_diff``.
        "quiet": ns.quiet_diff,
        "labels": labels,
        "reverse": ns.reverse_diff,
        "changes_only": ns.changes_only,
        "max_issues": ns.max_issues,
        "warn_threshold": ns.warn_threshold,
        "color_theme": ns.color_theme,
    }


def _generation_options(ns: argparse.Namespace) -> dict[str, Any]:
    """The options that a single run and a batch share."""
    return {
        "format_name": ns.format or "excel",
        "profile": ns.profile,
        "snapshot": ns.snapshot,
        "auto_snapshot": ns.auto_snapshot,
        "auto_prune": ns.auto_prune,
        "keep_last": ns.keep_last,
        "keep_since": ns.keep_since,
        "dry_run": ns.dry_run,
        "metrics_only": ns.metrics_only,
        "dimensions_only": ns.dimensions_only,
        "open_after": ns.open,
        "assume_yes": ns.yes,
        "show_timings": ns.show_timings,
        "run_summary_json": ns.run_summary_json,
        "retry_policy": ns.retry_policy,
        "audit_naming": ns.audit_naming,
        "flag_stale": ns.flag_stale,
        "name_match": ns.name_match,
        "fail_on_quality": ns.fail_on_quality,
        "quality_report": ns.quality_report,
        "quality_rules": getattr(ns, "quality_rules", None),
        "git_commit": getattr(ns, "git_commit", False),
        "git_push": getattr(ns, "git_push", False),
        "git_message": getattr(ns, "git_message", None),
        "template_path": getattr(ns, "template", None),
        "template_organization": getattr(ns, "template_organization", None),
        "snapshot_dir": resolve_snapshot_dir(ns),
        "notion_force_new": getattr(ns, "notion_force_new", False),
        "notion_registry_database": getattr(ns, "notion_registry_database", None),
        "no_notion_registry": getattr(ns, "no_notion_registry", False),
        "notion_company": getattr(ns, "notion_company", None),
    }
