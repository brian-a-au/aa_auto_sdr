"""v1.5 meta-test — every instrumented module's logger.* calls must use the
structured-fields vocabulary defined in docs/LOGGING_STYLE.md (spec §6.1).

Drift the meta-test catches:
- Message text mentions a vocabulary keyword (as ``key=``) but ``extra={...}``
  doesn't carry the corresponding key.
- ``extra={...}`` carries a key not in the canonical vocabulary.
- A canonical event prefix appears in a message but the call site is missing
  the required extras for that event.

v1.5 changes vs v1.4:
- Reserved-events exemption dropped: ``component_fetch`` and ``output_write``
  are now ordinary canonical events with the same enforcement as the v1.4
  events (``run_start``, ``rsid_start``, etc.).
- Vocabulary expanded with ``component_type``, ``format``, ``command``,
  ``creds_source``, ``snapshot_spec`` (spec §6.1).
- Instrumented-modules enumeration extended from 4 → 26 to cover every
  module that emits ``logger.*`` calls in v1.5.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

# Canonical vocabulary — every key allowed in `extra={}` on a logger call.
# Keep in sync with docs/LOGGING_STYLE.md §"Structured fields vocabulary".
VOCAB = {
    # v1.4 carry-overs
    "rsid",
    "component_type",
    "count",
    "duration_ms",
    "output_path",
    "format",
    "snapshot_id",
    "batch_id",
    "error_class",
    "retry_attempt",
    "company_id",
    "company_id_source",
    "client_id_masked",
    "reason",
    "exit_code",
    "count_failed",
    "argv_summary",
    "run_mode",
    # v1.5 additions
    "command",
    "creds_source",
    "snapshot_spec",
    "tool_version",
    # v1.6 additions
    "agent_mode",
    # v1.7 additions
    "expansion_level",
    "pulled",
    "filtered",
    "dropped_no_parent",
    "dropped_other_parent",
    # v1.8.0 additions
    "worker_id",
    "workers",
    "cache_event",
    # v1.9.0 additions
    "name_match_strategy",
    # v1.10.0 additions
    "sample_size",
    "sample_seed",
    "sample_strategy",
    "count_total",
    # v1.12.0 additions — quality severity engine
    "audit_naming",
    "flag_stale",
    "quality_total",
    "quality_by_severity",
    "severity",
    "verdict",
    "threshold",
    "policy_path",
    "fail_on_quality",
    "quality_report",
    # v1.13.0 additions — drift / trending
    "duration",
    "start_at",
    "end_at",
    "snapshot_count",
    "total_changes",
    "volatility_score",
    # v1.14.0 additions — watch / scheduled mode
    "cycle",
    "interval",
    "watch_threshold",
    "change_count",
    "emitted",
    "cycles_completed",
    "rsids",
    # v1.15.0 additions — git integration
    "path",
    "initial_commit",
    "commit_sha",
    "pushed",
    "op",
    # v1.16.0 additions — template-fill writer
    "sheet",
    "sheets",
    "rows_matched",
    "rows_appended",
    "rows_dropped",
    "soft_cap",
    "overflow_rows",
    # v1.16.1 additions — VRS exhaust operator hint
    "likely_cause",
    # capture scope — comparisons across captures with different scope
    "not_compared",
    "not_compared_fields",
    "settings_changes",
    # v1.24.0 additions — quality conventions (reasoned exceptions)
    "rule_id",
    "component_id",
}

# Canonical events whose presence in a message string mandates a fixed set of
# extras. Each entry: event prefix → required extras keys.
# (Per spec §6.2, v1.5 lifts the v1.4 reserved-events exemption — these are
# now ordinary canonical events with full keyword-extras enforcement.)
CANONICAL_EVENT_EXTRAS: dict[str, set[str]] = {
    "component_fetch": {"rsid", "component_type", "count", "duration_ms"},
    "output_write": {"format", "output_path", "count", "duration_ms", "rsid"},
    "command_start": {"command"},
    "command_complete": {"command", "exit_code", "duration_ms"},
    "creds_resolved": {"creds_source"},
    # v1.7.0 resilience-layer additions (per docs/LOGGING_STYLE.md
    # "Canonical event names" → v1.7.0 sub-block).
    "retry_attempt": {"retry_attempt", "error_class", "rsid", "component_type"},
    # vrs_expansion_fallback retired with the reduced-expansion ladder — the
    # SDK's extended_info=False rows lack parentRsid, so the fallback rung
    # could only ever return empty and was removed.
    "vrs_parent_filter": {"rsid", "pulled", "filtered", "dropped_no_parent", "dropped_other_parent"},
    # Capture scope: a comparison across captures that collected different families.
    "diff_scope_mismatch": {"rsid", "not_compared"},
    # Legacy capture: dimension/metric fields an older capture did not collect.
    "diff_legacy_capture_fields": {"rsid", "not_compared_fields"},
    "baseline_candidate_skipped": {"rsid", "snapshot_id", "error_class"},
    # v1.12.0 — quality engine
    "quality_policy_loaded": {"policy_path"},
    # v1.12.1 — rsid added to quality_audit_complete + quality_gate_evaluated
    # so multi-RSID batch logs can be correlated.
    "quality_audit_complete": {"rsid", "quality_total", "quality_by_severity"},
    "quality_gate_evaluated": {"rsid", "threshold", "verdict"},
    # v1.24.0 — `reason` is quality_flags or policy_naming
    "quality_auto_enabled": {"audit_naming", "flag_stale", "reason"},
    "quality_exception_unmatched": {"rsid", "rule_id", "component_id", "component_type"},
    # v1.13.0 — trending events
    "trending_window_resolved": {"duration", "start_at", "end_at"},
    "trending_compute_complete": {"rsid", "snapshot_count", "total_changes", "volatility_score"},
    # v1.14.0 — watch / scheduled mode
    "watch_loop_start": {"rsids", "interval", "watch_threshold"},
    "watch_cycle_complete": {"cycle", "rsid", "change_count", "settings_changes", "emitted"},
    "watch_loop_stop": {"reason", "cycles_completed"},
    # v1.15.0 — git integration
    "git_init_repo": {"path", "initial_commit"},
    "git_commit_complete": {"rsid", "commit_sha", "pushed", "duration_ms"},
    "git_op_failed": {"rsid", "op", "error_class", "duration_ms"},
    # v1.16.0 — template-fill writer
    "template_load": {"path", "sheets"},
    "template_sheet_filled": {"sheet", "rows_matched", "rows_appended"},
    "template_sheet_skipped": {"sheet", "reason"},
    "template_overflow": {"sheet", "overflow_rows"},
    "template_sheet_clipped": {"sheet", "rows_dropped", "soft_cap"},
    # Clipped rows kept in the appended Overflow sheet (`sheet` is its name).
    "template_overflow_sheet_written": {"sheet", "count"},
    # v1.16.1 — VRS exhaust operator hint
    "vrs_unavailable": {"rsid", "component_type", "likely_cause"},
}

INSTRUMENTED_MODULES = [
    Path("src/aa_auto_sdr/api/client.py"),
    Path("src/aa_auto_sdr/api/fetch.py"),
    Path("src/aa_auto_sdr/cli/main.py"),
    Path("src/aa_auto_sdr/cli/commands/generate.py"),
    Path("src/aa_auto_sdr/cli/commands/_generation.py"),
    Path("src/aa_auto_sdr/cli/commands/batch.py"),
    Path("src/aa_auto_sdr/cli/commands/diff.py"),
    Path("src/aa_auto_sdr/cli/commands/discovery.py"),
    Path("src/aa_auto_sdr/cli/commands/inspect.py"),
    Path("src/aa_auto_sdr/cli/commands/snapshots.py"),
    Path("src/aa_auto_sdr/cli/commands/profiles.py"),
    Path("src/aa_auto_sdr/cli/commands/config.py"),
    Path("src/aa_auto_sdr/cli/commands/stats.py"),
    Path("src/aa_auto_sdr/cli/commands/interactive.py"),
    Path("src/aa_auto_sdr/core/credentials.py"),
    Path("src/aa_auto_sdr/core/profiles.py"),
    Path("src/aa_auto_sdr/output/writers/excel.py"),
    Path("src/aa_auto_sdr/output/writers/csv.py"),
    Path("src/aa_auto_sdr/output/writers/json.py"),
    Path("src/aa_auto_sdr/output/writers/html.py"),
    Path("src/aa_auto_sdr/output/writers/markdown.py"),
    Path("src/aa_auto_sdr/pipeline/batch.py"),
    Path("src/aa_auto_sdr/pipeline/workers.py"),
    Path("src/aa_auto_sdr/sdr/builder.py"),
    Path("src/aa_auto_sdr/sdr/quality.py"),
    Path("src/aa_auto_sdr/snapshot/store.py"),
    Path("src/aa_auto_sdr/snapshot/comparator.py"),
    Path("src/aa_auto_sdr/snapshot/resolver.py"),
    Path("src/aa_auto_sdr/snapshot/git.py"),
    # v1.13.0
    Path("src/aa_auto_sdr/snapshot/trending.py"),
    Path("src/aa_auto_sdr/cli/commands/trending.py"),
    Path("src/aa_auto_sdr/cli/commands/compare_with_prev.py"),
    # v1.14.0
    Path("src/aa_auto_sdr/cli/commands/watch.py"),
    # v1.16.0
    Path("src/aa_auto_sdr/output/writers/excel_template.py"),
    Path("src/aa_auto_sdr/output/writers/ossie.py"),
    Path("src/aa_auto_sdr/cli/commands/render_from.py"),
    Path("src/aa_auto_sdr/api/cache.py"),
    Path("src/aa_auto_sdr/cli/commands/inventory.py"),
    Path("src/aa_auto_sdr/core/logging.py"),
    Path("src/aa_auto_sdr/cli/commands/notion_prune.py"),
]

# Modules that call logger.* but are deliberately outside the vocabulary
# rules above. Each entry carries a one-line reason.
_NOTION_REASON = "Notion surface; docs/LOGGING_STYLE.md excludes it from the meta-test"
EXEMPT_MODULES: dict[Path, str] = {
    Path("src/aa_auto_sdr/api/resilience.py"): (
        "extra= is built in a variable the AST rules cannot read; "
        "test_log_retry_attempt_extras_use_vocabulary checks it directly"
    ),
    Path("src/aa_auto_sdr/pipeline/watch.py"): (
        "only notion_watch_publish_failed, which LOGGING_STYLE.md documents with rsid in the message only"
    ),
    Path("src/aa_auto_sdr/cli/commands/notion_create.py"): _NOTION_REASON,
    Path("src/aa_auto_sdr/cli/commands/notion_repair.py"): _NOTION_REASON,
    Path("src/aa_auto_sdr/cli/commands/push_to_notion.py"): _NOTION_REASON,
    Path("src/aa_auto_sdr/output/notion_database.py"): _NOTION_REASON,
    Path("src/aa_auto_sdr/output/notion_prune.py"): _NOTION_REASON,
    Path("src/aa_auto_sdr/output/writers/notion.py"): _NOTION_REASON,
}

_REPO = Path(__file__).resolve().parent.parent.parent
_SRC = _REPO / "src" / "aa_auto_sdr"


def _logger_calls(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)):
            continue
        if f.value.id != "logger":
            continue
        if f.attr not in {"debug", "info", "warning", "error", "critical", "exception"}:
            continue
        yield node


def _extras_dict(call: ast.Call) -> dict[str, ast.AST] | None:
    for kw in call.keywords:
        if kw.arg == "extra" and isinstance(kw.value, ast.Dict):
            return {
                k.value: v
                for k, v in zip(kw.value.keys, kw.value.values, strict=False)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
    return None


def _message_string(call: ast.Call) -> str | None:
    if not call.args:
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    return None


@pytest.mark.parametrize("module_path", INSTRUMENTED_MODULES, ids=lambda p: p.name)
def test_logger_calls_use_canonical_vocabulary(module_path):
    src = (_REPO / module_path).read_text()
    tree = ast.parse(src)
    for call in _logger_calls(tree):
        msg = _message_string(call)
        extras = _extras_dict(call) or {}
        # Rule 1: extras keys must all be in the vocabulary.
        unknown = set(extras) - VOCAB
        assert not unknown, (
            f"{module_path}: logger call uses extras keys not in canonical "
            f"vocabulary: {unknown}. Add to docs/LOGGING_STYLE.md §6.1 first, "
            f"then to the VOCAB set in this test."
        )
        # Rule 2: if message contains `key=` for a vocabulary key, that key
        # must be in extras. Word-boundary match (start-of-string OR a
        # non-word char before the key) avoids false positives on substring
        # collisions like `severity=` inside `quality_by_severity=`.
        if msg is None:
            continue
        for key in VOCAB:
            if re.search(rf"(?:^|\W){re.escape(key)}=", msg) and key not in extras:
                pytest.fail(
                    f"{module_path}: logger call message mentions "
                    f"`{key}=` but `extra={{}}` does not carry the key. "
                    f"Message: {msg!r}"
                )


@pytest.mark.parametrize("module_path", INSTRUMENTED_MODULES, ids=lambda p: p.name)
def test_canonical_event_calls_carry_required_extras(module_path):
    """Every logger.* call whose message starts with a canonical event prefix
    must carry the full set of extras documented for that event in spec §6.2.

    Token-boundary-aware: matches the prefix only at message start followed by
    a space or end-of-string, so a comment-style substring (e.g. ``"see
    component_fetch in fetch.py"``) doesn't trigger.
    """
    src = (_REPO / module_path).read_text()
    tree = ast.parse(src)
    for call in _logger_calls(tree):
        msg = _message_string(call)
        if msg is None:
            continue
        extras = _extras_dict(call) or {}
        for prefix, required in CANONICAL_EVENT_EXTRAS.items():
            # Only match at the start of the message, followed by a space or
            # end-of-string. This is the canonical-event-prefix shape per
            # LOGGING_STYLE.md §message-style rules.
            if msg == prefix or msg.startswith(prefix + " "):
                missing = required - set(extras)
                assert not missing, (
                    f"{module_path}: logger call with canonical event "
                    f"prefix '{prefix}' is missing required extras: "
                    f"{sorted(missing)}. Required: {sorted(required)}. "
                    f"Got: {sorted(extras)}. Message: {msg!r}"
                )


def test_every_logging_module_is_listed_or_exempt() -> None:
    """Every module under src/ that calls logger.<level>(...) must be checked
    by the rules above or carry a named exemption. Keeps INSTRUMENTED_MODULES
    from silently falling behind the source tree."""
    known = set(INSTRUMENTED_MODULES) | set(EXEMPT_MODULES)
    unlisted: list[str] = []
    for py in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        if next(_logger_calls(tree), None) is None:
            continue
        rel = Path(py.relative_to(_REPO).as_posix())
        if rel not in known:
            unlisted.append(rel.as_posix())
    assert not unlisted, f"modules that log but are neither in INSTRUMENTED_MODULES nor in EXEMPT_MODULES: {unlisted}"


def test_log_retry_attempt_extras_use_vocabulary(caplog: pytest.LogCaptureFixture) -> None:
    """``log_retry_attempt`` builds its ``extra=`` in a variable, which the AST
    rules above cannot read. Check the emitted record directly."""
    import logging

    from aa_auto_sdr.api import resilience

    with caplog.at_level(logging.DEBUG, logger=resilience.logger.name):
        resilience.log_retry_attempt(2, 5, 0.25, TimeoutError("boom"), rsid="rs1", component_type="metric")
    records = [r for r in caplog.records if r.name == resilience.logger.name]
    assert len(records) == 1
    record = records[0]
    assert record.getMessage().startswith("retry_attempt")
    standard = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}
    extras = set(record.__dict__) - standard
    assert extras, "log_retry_attempt emitted no extras"
    assert extras <= VOCAB, f"extras not in vocabulary: {sorted(extras - VOCAB)}"
    assert CANONICAL_EVENT_EXTRAS["retry_attempt"] <= extras


# v1.8.0 — value-level enforcement for the two enum-shaped vocabulary keys.
# Cleanup item C3 from v1.7.2: count_only must be in the expansion_level
# allowed-values list (was missing despite v1.7.2 emitting it from fetch.py).

EXPANSION_LEVEL_ALLOWED_VALUES = {"full", "exhausted", "count_only"}
CACHE_EVENT_ALLOWED_VALUES = {"hit", "miss", "evict", "expire"}


def _string_constants(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _literal_values_for(tree: ast.AST, key: str) -> set[str]:
    """String literals that reach ``key`` in a module: as a dict value under
    ``"key"`` (the ``extra={...}`` shape) or as a ``key=...`` keyword argument.
    A bare name is followed to the module's assignments of that name; a name
    with no assignment (a function parameter) is covered by its call sites."""
    assigned: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append(node.value)

    def resolve(value: ast.AST) -> set[str]:
        if isinstance(value, ast.Name):
            return set().union(*(_string_constants(v) for v in assigned.get(value.id, [])))
        return _string_constants(value)

    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=False):
                if isinstance(k, ast.Constant) and k.value == key:
                    found |= resolve(v)
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == key:
                    found |= resolve(kw.value)
    return found


def test_cache_event_values_in_source_are_allowed() -> None:
    """Every literal ``cache_event`` value in api/cache.py is an allowed value."""
    tree = ast.parse((_SRC / "api" / "cache.py").read_text(encoding="utf-8"))
    values = _literal_values_for(tree, "cache_event")
    assert values, "found no cache_event literals in api/cache.py; the scan is broken"
    assert values <= CACHE_EVENT_ALLOWED_VALUES, (
        f"cache_event values not in the allowed set: {sorted(values - CACHE_EVENT_ALLOWED_VALUES)}"
    )


def test_expansion_level_values_in_source_are_allowed() -> None:
    """Every literal ``expansion_level`` value in api/fetch.py is an allowed value.

    Regression for v1.7.2 cleanup item C3: fetch.py emits
    expansion_level=count_only on count_only-path failures, so the allowed set
    must carry it alongside full / exhausted."""
    tree = ast.parse((_SRC / "api" / "fetch.py").read_text(encoding="utf-8"))
    values = _literal_values_for(tree, "expansion_level")
    assert values, "found no expansion_level literals in api/fetch.py; the scan is broken"
    assert values <= EXPANSION_LEVEL_ALLOWED_VALUES, (
        f"expansion_level values not in the allowed set: {sorted(values - EXPANSION_LEVEL_ALLOWED_VALUES)}"
    )
