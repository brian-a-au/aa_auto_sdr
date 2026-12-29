# aa_auto_sdr Logging Style Guide

This document is the binding contract for `logger.*(...)` call sites in `aa_auto_sdr`. Every maintainer adding instrumentation must conform to the rules here. Tests in `tests/core/` (particularly `test_logging_vocabulary.py` and `test_logging_info_budget.py`) enforce the vocabulary and discipline; the prose below is the reference those tests anchor to.

For the user-facing view of the same system (how to read logs, redaction, log file naming), see [`LOGGING.md`](LOGGING.md).

## Levels

| Level | Used for | Frequency budget |
|---|---|---|
| `CRITICAL` | Process-aborting failures: auth bootstrap fails, log-dir unwritable AND console also unwritable. | ≤2 sites total across the codebase. |
| `ERROR` | An operation failed and we are returning a non-zero exit code or surfacing the failure to the caller. Always paired with an `error_class` extra. | One per command path that can fail. |
| `WARNING` | A degradation that doesn't fail the run: best-effort log-dir fallback fired, snapshot-retention prune skipped a corrupt file, redaction sentinel fired. | Sparingly. |
| `INFO` | Run-lifecycle milestones a customer-shared log must answer: *what mode, which RSID, which component, what counts, how long, where did files land.* | See "Frequency budget" below. |
| `DEBUG` | Per-item progress, retry decisions, cache hits, parameter shapes, request/response sizes, profile resolution details. | Unbounded, only emitted when the user asks for it. |

## Structured-fields vocabulary

Every record that touches one of these concepts MUST pass it via `extra={...}` even if the same value is also interpolated into the message text. The vocabulary meta-test enforces presence on the events listed in [Canonical event names](#canonical-event-names).

| Field | Type | When |
|---|---|---|
| `rsid` | str | Any record scoped to a specific report suite. |
| `component_type` | str — `dimension`/`metric`/`segment`/`calculated_metric`/`virtual_report_suite`/`classification` | Per-component fetch records emitted from `api/fetch.py`. |
| `count` | int | Any record reporting a quantity (items fetched, files written, RSIDs in batch, components saved, files pruned). |
| `duration_ms` | int | Any record reporting an operation's elapsed time. |
| `output_path` | str | Records that announce a file written (final results, snapshot saves). |
| `format` | str — `excel`/`excel-template`/`csv`/`json`/`html`/`markdown`/`notion`/`ossie` | Output-write records emitted from `output/writers/*`. |
| `snapshot_id` | str | Snapshot save/load/diff records. |
| `batch_id` | str | All batch-mode records. |
| `error_class` | str (exception class name) | Every `ERROR` and `CRITICAL` record. |
| `retry_attempt` | int | Retry/backoff records (DEBUG). |
| `run_mode` | str — `single`/`batch`/`diff`/`watch`/`trending`/`compare`/`config`/`discovery`/`inspect`/`render` (`--render-from`)/etc. | `run_start` records — derived from `infer_run_mode(ns)`. |
| `argv_summary` | list[str] | `run_start` records — flag names only (anything starting with `-`); never positional values like RSIDs or file paths. A `--opt=value` token is logged as `--opt`. |
| `exit_code` | int | `run_complete`, `run_failure`, `rsid_failure` — the exit code being returned/escalated. |
| `count_failed` | int | Batch summary records — count of RSIDs that failed (paired with `count` for successes). |
| `company_id` | str | `api/client.py` bootstrap-success record — the resolved AA `globalCompanyId`. |
| `company_id_source` | str — `explicit`/`first_of_n` | `api/client.py` bootstrap-success record — provenance of the chosen company id. |
| `client_id_masked` | str | `api/client.py` post-configure DEBUG record — the OAuth client id masked as its first 4 characters, `****`, and its last 4 characters; full client id is never logged. |
| `not_compared` | list[str] — component family names | `diff_scope_mismatch` — families one capture collected and the other did not. |
| `not_compared_fields` | list[str] — component field names | `diff_legacy_capture_fields` — dimension and metric fields an older capture did not collect. |
| `sheet` | str — workbook sheet name | Template-fill records. On `template_overflow_sheet_written` it is the name of the appended Overflow sheet; on the other `template_*` events it is the template sheet being filled. |
| `reason` | str — discriminator | `auth_failure` records — short stable reason code (`no_companies` / `no_access_token` / `discovery_refused`, the last for HTTP 401 or 403 from Analytics discovery). The ERROR record `company_check_failed` has the reason `company_check_failed` and `error_class` `ProductCheckFailedError`. It is written when discovery answers HTTP 429 or a 5xx after the retries, another 4xx, or an answer the tool cannot read. |
| `command` | str — dispatch attribute name | Emitted on `command_start` / `command_complete` un-prefixed records from `cli/commands/*`. Values match dispatch attribute names (e.g., `generate`, `batch`, `diff`, `list_metrics`). Vocabulary meta-test enforces presence of *some* `command` extra on cli/commands/*.py INFO records, not a fixed enum. |
| `creds_source` | str — `profile:<name>` / `config:<path>` / `env` / `.env` / `config.json` | Emitted on the INFO record from `core/credentials.resolve()` indicating which source matched. |
| `snapshot_spec` | str | Emitted from `snapshot/resolver.py` on resolve attempts. The user-supplied snapshot spec string. Used at DEBUG and ERROR. |
| `tool_version` | str | The running tool's version. May appear on records that need provenance (e.g. snapshot save). |
| `agent_mode` | bool | `run_start` / `run_complete` / `run_failure` records — `True` when `--agent-mode` preset was active; `False` otherwise. Lets log-aggregation queries filter by agent-driven runs without joining on `argv_summary`. |
| `expansion_level` | str — `full`/`exhausted`/`count_only` | VRS-fetch records (`api/fetch.py::fetch_virtual_report_suites`). `full` describes the successful payload shape; `exhausted` / `count_only` label the failure WARNING by path. See [VRS fetch behavior](#vrs-fetch-behavior) for emission sites. |
| `pulled` | int | `vrs_parent_filter` DEBUG record. Number of VRS rows the SDK returned before client-side parent filtering. |
| `filtered` | int | `vrs_parent_filter` DEBUG record. Number of VRS rows kept after the `parentRsid == parent_rsid` filter. |
| `dropped_no_parent` | int | `vrs_parent_filter` DEBUG record. Count of rows dropped because `parentRsid` was missing/empty. |
| `dropped_other_parent` | int | `vrs_parent_filter` DEBUG record. Count of rows dropped because `parentRsid` was set but didn't match the requested parent. |
| `worker_id` | int | Per-RSID log records on parallel runs (`--workers >= 2`). The submission-index of the RSID's owning worker (0..N-1). Sequential runs (`--workers 1` or unset) omit the field. Use to correlate per-RSID records to a worker without ambiguity; thread identity is separately exposed via `thread_name=aa-worker-N` from `ThreadPoolExecutor`'s `thread_name_prefix`. |
| `workers` | int | Batch records carrying the configured `--workers` value. |
| `cache_event` | str — `hit`/`miss`/`evict`/`expire` | DEBUG level on `ValidationCache.get` / `ValidationCache.put` operations. |
| `name_match_strategy` | str — `exact`/`insensitive`/`fuzzy` | `resolve_rsid` DEBUG records when the user specified `--name-match` explicitly. |
| `sample_size` | int | Number of RSIDs the user requested via `--sample N`. Emitted on the `batch_sampled` INFO record. |
| `sample_seed` | int \| None | RNG seed used for `--sample` (None when not supplied — non-deterministic run). Emitted on the `batch_sampled` INFO record. |
| `sample_strategy` | str — `random`/`stratified` | Which sampling strategy ran. Emitted on the `batch_sampled` INFO record. |
| `count_total` | int | Pre-sample population size (the original `len(batch)` before subsetting). Paired with `count` (post-sample size) on the `batch_sampled` record. |
| `audit_naming` | bool | Quality-engine emit records — whether naming-audit ran. |
| `flag_stale` | bool | Quality-engine emit records — whether stale-component flagging ran. |
| `quality_total` | int | Total quality issues found in a run. |
| `quality_by_severity` | dict | Severity → count mapping for quality issues. |
| `verdict` | str — `pass`/`fail`/`n/a` | Quality-gate evaluation result. |
| `threshold` | str | Configured severity threshold on quality-gate records. |
| `policy_path` | str | Path of a loaded `--quality-policy` file. |
| `fail_on_quality` | bool / str | Quality-gate emit records. |
| `quality_report` | str | Quality report format key on emit records. |
| `duration` | str | Duration spec string on trending records (e.g. `30d`). |
| `start_at` | str | ISO datetime — trending window lower bound. |
| `end_at` | str | ISO datetime — trending window upper bound. |
| `snapshot_count` | int | Number of snapshots that fell within a trending window. |
| `total_changes` | int | Sum of added/removed/modified across a trending window. |
| `volatility_score` | float | Per-RSID volatility metric from `compute_trending`. |
| `cycle` | int | Watch-mode cycle index (0-based). |
| `interval` | str | Watch-mode interval spec (e.g. `1h`). |
| `watch_threshold` | int | Watch-mode `--watch-threshold` value. |
| `change_count` | int | Watch-mode per-cycle component change count emitted on `change` events. |
| `settings_changes` | int | Watch-mode per-cycle count of changed report-suite fields on `change` events; never part of `change_count`. |
| `emitted` | bool | Whether the watch cycle emitted a `change` event (vs. suppressed by threshold). |
| `cycles_completed` | int | Watch-loop terminal record — total cycles completed before stop. |
| `rsids` | int / list[str] | Watch-loop start record — count or list of RSIDs being watched. |
| `rule_id` | str | Quality rule ID (for example `dq.stale_keyword.v1`) on `quality_exception_unmatched`. |
| `component_id` | str \| None | Component ID named by a policy exception; None when the exception targets a component type. |
| `likely_cause` | str | VRS exhaust hint pointing at empty-tenant / permanent-endpoint shape error. Emitted on `vrs_unavailable` WARNING records only. |
| `path` | str | A file or directory path: the repository on `git_init_repo`, the template on `template_load`, and the run summary file on `run_summary_write_failed`. |
| `initial_commit` | str | `git_init_repo` — the SHA of the first commit in a new snapshot repository. |
| `commit_sha` | str | `git_commit_complete` — the SHA of the snapshot commit. |
| `pushed` | bool | `git_commit_complete` — whether the commit was pushed. |
| `op` | str — `init`/`commit`/`push` | `git_op_failed` — the git operation that failed. |
| `sheets` | int | `template_load` — the number of sheets in the template workbook. |
| `rows_matched` | int | `template_sheet_filled` — rows whose ID matched an existing template row. |
| `rows_appended` | int | `template_sheet_filled` — rows appended below the existing template rows. |
| `rows_dropped` | int | `template_sheet_clipped` — rows kept out of the template sheet by the soft cap and sent to the Overflow sheet. |
| `soft_cap` | int | `template_sheet_clipped` — the last row the writer may fill on the sheet (`max_row + 50`). |
| `overflow_rows` | int | `template_overflow` — rows appended past the template's last existing row. |
| `notion_page_id` | str | `push_to_notion` — the ID of the detail page. |
| `notion_row_id` | str | `notion_registry_upserted` — the ID of the registry row. |
| `notion_property_name` | str | `notion_property_created` and `notion_repair_type_conflict` — the registry property. |
| `want_type` | str | `notion_repair_type_conflict` — the type in the canonical schema. |
| `have_type` | str | `notion_repair_type_conflict` — the type in the live database. |
| `add` | int | `notion_repair_planned` — the number of properties to add. |
| `conflicts` | int | `notion_repair_planned` — the number of type conflicts. |
| `properties_added` | int | `notion_repair_complete` — the number of properties that were added. |
| `database_id` | str | `notion_database_created` — the ID of the new database. |
| `parent_page_id` | str | `notion_create_planned` — the parent page of the new database. |
| `title` | str | `notion_create_planned` — the title of the new database. |
| `detail` | str | `notion_create_existing_registry`, `notion_create_failed` and `notion_repair_failed` — the message of the problem. |

For the version each field was introduced, see [Appendix A — Event and field introductions](#appendix-a--event-and-field-introductions).

## Message-style rules

- Format: `event_prefix key1=%s key2=%s` followed by positional args, plus `extra={...}` for the structured copy. Both views (text-grep and JSON-aggregator) get the same data:

  ```python
  logger.info(
      "rsid_start rsid=%s mode=%s",
      rsid, mode,
      extra={"rsid": rsid},
  )
  ```

- Use `%s` interpolation, never f-strings or `.format()` — standard cost-of-formatting deferral so DEBUG records cost nothing when the level is INFO.
- Never log full credentials, full request bodies, or full response bodies. Counts and shapes only. (Redaction is the safety net, not a license.)
- `logger.exception(...)` only inside `except` blocks where the traceback adds debugging value (auth bootstrap, snapshot I/O). Otherwise `logger.error(..., extra={"error_class": type(e).__name__})`.
- Never include positional CLI arguments (RSIDs, file paths) in raw form in `argv_summary`-style fields. Pass them through their dedicated structured fields (`rsid`, `output_path`).

## Canonical event names

Records intended for assertion tests use a stable verb-noun message prefix so `caplog` can match by substring without coupling to wording. The vocabulary meta-test enforces extras presence on every canonical event when its substring appears at the start of a message (token-boundary aware).

### Lifecycle (11)

- `run_start` — INFO. Top-level invocation begins. Carries `run_mode`, `argv_summary` and `agent_mode`.
- `run_complete` — INFO. Top-level invocation ends successfully. Carries `exit_code`, `duration_ms` and `agent_mode`.
- `command_start` — INFO. A command of `cli/commands/` begins. Carries `command`.
- `command_complete` — INFO. The command ends, with success or with a handled failure. Carries `command`, `exit_code` and `duration_ms`.
- `creds_resolved` — INFO. A credential source matched. Carries `creds_source`.
- `rsid_resolved` — INFO. The identifiers of a run are resolved to report suite IDs. Carries `rsid`.
- `rsid_start` — INFO. Per-RSID processing begins (batch context). Carries `rsid` and `batch_id`.
- `rsid_complete` — INFO. Per-RSID processing ends successfully. Carries `rsid`, `batch_id`, `duration_ms` and `count`, plus `worker_id` in a parallel batch.
- `component_fetch` — INFO. One component type was fetched from the AA API. Carries `rsid`, `component_type`, `count` and `duration_ms`, plus `expansion_level` for virtual report suites.
- `output_write` — INFO. One writer finished. Carries `format`, `output_path`, `count`, `duration_ms` and `rsid`, plus `notion_page_id` for `notion`.
- `snapshot_save` — INFO. A snapshot was saved to disk. Carries `snapshot_id`, `rsid`, `output_path`, `count` and `duration_ms`.

### Failure (5)

- `auth_failure` — ERROR. The credentials bootstrap failed. A DEBUG record with the same name holds the detail. Carries `error_class` and `reason`.
- `company_check_failed` — ERROR. `api/client.py::from_credentials`. The company check got no usable answer. Carries `error_class` and `reason`.
- `creds_not_found` — ERROR. `core/credentials.py::_lookup_ambient`. No credential source matched (profile, environment, `.env`, or `config.json`). Carries `error_class=ConfigError`.
- `rsid_failure` — ERROR. Per-RSID processing failed (batch with `continue_on_error=True`). Carries `rsid`, `batch_id`, `exit_code` and `error_class`, plus `worker_id` in a parallel batch.
- `run_failure` — ERROR. A top-level exception bubbled past command dispatch. Carries `exit_code`, `error_class`, `duration_ms` and `agent_mode`.

### Resilience (6)

- `retry_attempt` — DEBUG. Emitted by `log_retry_attempt` in `api/resilience.py` on every retry of a wrapped SDK call, including the auth bootstrap retry in `api/client.py`. Carries `retry_attempt` (1-indexed retry count) and `error_class`, plus `rsid` and `component_type` when the wrapping call site supplies them. `max_attempts` and `delay_s` ride along the message string for human readability without being formally indexed.
- `vrs_parent_filter` — DEBUG. `api/fetch.py::_finalize_vrs_fetch`. Fires only when the client-side `parentRsid == parent_rsid` filter drops at least one row from the SDK response. Carries `rsid`, `pulled`, `filtered`, `dropped_no_parent`, `dropped_other_parent`.
- `listing_rows_skipped` — WARNING. `api/fetch.py::_rows_with_id`. Fires when a report suite or virtual report suite listing holds rows with no usable id. The rows are left out of the listing. Carries `component_type` and `count` (the number of rows left out). When no row has an id, the listing fails instead.
- `classification_rows_skipped` — WARNING. `api/fetch.py::fetch_classification_datasets`. Fires when the classifications listing holds rows with no usable id. The rows are left out and the family is marked as degraded. Carries `rsid`, `component_type=classification`, and `count` (the number of rows left out).
- `vrs_rows_skipped` — WARNING. `api/fetch.py::fetch_virtual_report_suites`. Fires only when the VRS listing holds rows that are not mappings or carry no id that can name a component, so they cannot be normalized. Dropped as the listing is read, before the parent filter and before any count, so `vrs_parent_filter` below describes the same row set whether or not a shared VrsSource is in play. Carries `rsid`, `component_type=virtual_report_suite`, and `count` (the number of rows skipped).
- `vrs_unavailable` — WARNING. `api/fetch.py::fetch_virtual_report_suites`. Fires **additively** alongside the fetch-failed WARNING when the VRS fetch fails with a `VrsEndpointShapeError` (permanent shape error — typically an empty-tenant or endpoint envelope change). Carries `rsid`, `component_type=virtual_report_suite`, `likely_cause=empty_tenant_or_permanent_endpoint_shape_error`. The fetch-failed WARNING that fires with it says `exhausted`, or `count_only` on the count-only path.

### Capture normalization (2)

- `duplicate_component_ids` — WARNING. `sdr/builder.py::_sorted_unique`. Fires once per family whose rows carry a repeated `id`, which no family is expected to do once the fetchers have normalized a response. The builder keeps the first row per id. Carries `rsid`, `component_type` (the family's singular name, as everywhere else), and `count` (the number of rows dropped).
- `classification_pairs_collapsed` — DEBUG. `api/fetch.py::fetch_classification_datasets`. Fires when the classifications listing names one dataset more than once, which is its normal shape: the endpoint is `compatibilityMetrics`, one row per dataset-and-metric pair. The fetcher reports one row per dataset, keeping the passthrough keys every pair agrees on. DEBUG rather than WARNING because repeated pairs are expected. Carries `rsid`, `component_type=classification`, and `count` (the number of extra pair rows).

### Batch run (3)

- `parallel_batch_start` — INFO. `pipeline/workers.py::run_parallel`. Fires once when a parallel batch (`--workers 2` or more) starts. Carries `batch_id`, `count` (RSIDs in the batch), and `workers`.
- `parallel_worker_cancelled` — DEBUG. `pipeline/workers.py::run_parallel`. Fires once per RSID whose queued work was cancelled before it ran. The RSID is recorded as a failure. Carries `rsid` and `batch_id`.
- `batch_summary` — INFO. `pipeline/batch.py::_run_sequential` and `pipeline/workers.py::run_parallel`. Fires once when a batch finishes. Carries `batch_id`, `count` (RSIDs that succeeded), `count_failed`, and `duration_ms`.

### Batch sampling (1)

- `batch_sampled` — INFO. `pipeline/batch.py::resolve_sample`. Fires once per `--batch` invocation that actually applies sampling (`--sample N` where `N < len(batch)`). No-op sampling (`N >= len(batch)`) suppresses the record. Carries `count` (post-sample size, what actually runs), `count_total` (pre-sample size), `sample_size` (the user-requested N), `sample_seed` (int or None), and `sample_strategy` (`random` or `stratified`).

### Quality severity engine (5)

- `quality_audit_complete` — INFO. `sdr/quality.py::run_audits`. Fires once per audit run, regardless of whether `--fail-on-quality` was set. Carries `rsid`, `quality_total` (number of issues found) and `quality_by_severity` (dict mapping severity name to count).
- `quality_gate_evaluated` — INFO. `sdr/quality.py::run_audits`. Fires only when `--fail-on-quality` was passed. Carries `rsid`, `threshold` (the configured severity name) and `verdict` (`pass`, `fail`, or `n/a`).
- `quality_auto_enabled` — INFO. `cli/main.py::_apply_quality_auto_enable`. Fires when the tool turns an audit on for the user. Carries `audit_naming` (bool), `flag_stale` (bool), and `reason`: `quality_flags` when `--quality-report` or `--fail-on-quality` was passed without `--audit-naming` / `--flag-stale` (both audits are enabled), or `policy_naming` when the `--quality-policy` file has `naming` rules and `--audit-naming` was off (only the naming audit is enabled).
- `quality_exception_unmatched` — WARNING. `sdr/quality.py::_warn_unmatched_exceptions`. Fires once per policy exception that covered no finding of its rule in this report suite, which usually means a typo in `component_id` or `rule_id`. Silent when the exception's audit did not run. Not repeated on a validation-cache hit. Carries `rsid`, `rule_id`, `component_id`, and `component_type` (one of the last two is None).
- `quality_policy_loaded` — INFO. `cli/main.py::_apply_quality_options`. Fires once when a `--quality-policy` file loads. Carries `policy_path`, `fail_on_quality`, and `quality_report`.

### Drift / trending windows (2)

- `trending_window_resolved` — INFO. `cli/commands/trending.py::run`. Fires once per `--trending-window` invocation after the duration string is parsed. Carries `duration` (the spec string e.g. `30d`), `start_at` (ISO datetime), `end_at` (ISO datetime).
- `trending_compute_complete` — INFO. `snapshot/trending.py::compute_trending`. Fires once per RSID after compute_trending returns. Carries `rsid`, `snapshot_count`, `total_changes`, `volatility_score`.

### Snapshot comparison (3)

- `diff_scope_mismatch` — WARNING. `snapshot/comparator.py::compare`. Fires once per comparison in which one capture collected a family and the other did not (for example a `--metrics-only` snapshot against a full one). Carries `rsid` and `not_compared` (the family names). Those families are suppressed as `excluded`, and changes to them since the last capture that collected them are not reported. Diff, watch, trending, and `--compare-with-prev` all go through `compare`, so a trending window logs it once per affected pair.
- `diff_legacy_capture_fields` — WARNING. `snapshot/comparator.py::compare`. Fires once per `--extended-fields` comparison in which either capture was written before 1.21.25, which did not collect dimension and metric `tags`, `data_group`, or `extra`. Carries `rsid` and `not_compared_fields`. Those fields are not compared for dimensions and metrics in that comparison, so a newer capture does not report them as changed.
- `baseline_candidate_skipped` — WARNING. `snapshot/resolver.py::resolve_covering_pair`. An older snapshot considered as `--compare-with-prev`'s baseline could not be read or validated and was passed over. Carries `rsid`, `snapshot_id` (file stem), and `error_class`.

### Watch / scheduled (4)

- `watch_snapshot_skipped` — WARNING. The watch adapter skips recognized malformed history while preserving the file. Carries `rsid`, `snapshot_id` (file path), and `error_class`, plus categorical `reason` (`invalid_json`, `invalid_utf8`, or `malformed_envelope`); omits exception contents. Watch tries earlier history or establishes a baseline.
- `watch_loop_start` — INFO. `cli/commands/watch.py::run`. Fires once at watch dispatch entry. Carries `rsids` (count), `interval` (str), `watch_threshold`.
- `watch_cycle_complete` — INFO. `cli/commands/watch.py::_LoggingEmitter.emit`. Fires once per emitted `change` event on stdout (baseline / error events are observable via their stdout NDJSON and do not double-log). Carries `cycle`, `rsid`, `change_count`, `settings_changes`, `emitted`. A cycle with `change_count=0` and `settings_changes>0` fired on a report-suite setting change.
- `watch_loop_stop` — INFO. `cli/commands/watch.py::run`. Fires once at loop termination (SIGINT/SIGTERM, max_cycles, or fatal). Carries `reason` (sigint|max_cycles|fatal), `cycles_completed`.

### Configuration (1)

- `unknown_key` — DEBUG. `core/credentials.py::_read_json_source`. A JSON credential file has a key that the tool does not use. The key is ignored. Carries `path`.

### Run summary (1)

- `run_summary_write_failed` — WARNING. `cli/commands/_generation.py::write_run_summary`. Fires when the `--run-summary-json` file cannot be written under `--output -`. Without `--output -` the failure prints an `error:` line instead. Carries `path` and `error_class`.

### Git integration

| Event                  | When                                                  | Extra keys                                           |
|------------------------|-------------------------------------------------------|------------------------------------------------------|
| `git_init_repo`        | After lazy auto-init creates `.git/` + initial commit | `path`, `initial_commit`                             |
| `git_commit_complete`  | After a successful commit (and optional push)         | `rsid`, `commit_sha`, `pushed`, `duration_ms`        |
| `git_op_failed`        | On any git op failure (init / commit / push)          | `rsid`, `op` (init\|commit\|push), `error_class`, `duration_ms` |

### Template-fill writer

- `template_load path=<path> sheets=<n>` — INFO. Fired once per `ExcelTemplateWriter.write()` after `load_workbook` succeeds. Extras: `path`, `sheets`.
- `template_sheet_filled sheet=<name> rows_matched=<n> rows_appended=<n>` — INFO. Fired once per resolved data sheet after the fill loop. Extras: `sheet`, `rows_matched`, `rows_appended`.
- `template_sheet_skipped sheet=<name> reason=<missing_or_unanchored|no_id_column|no_known_columns>` — WARNING. Fired when a data sheet can't be resolved (missing or anchor check failed) or has none of the columns the writer fills. Extras: `sheet`, `reason`.
- `template_overflow sheet=<name> overflow_rows=<n>` — WARNING. Fired when any rows were appended past `max_row` (default-styled). Extras: `sheet`, `overflow_rows`.
- `template_sheet_clipped sheet=<name> rows_dropped=<n> soft_cap=<n>` — WARNING. Fired when the soft cap (`max_row + 50`) keeps API entries out of a template sheet. Those rows are not lost: they are written to the Overflow sheet. `rows_dropped` counts the rows clipped from this sheet. Extras: `sheet`, `rows_dropped`, `soft_cap`.
- `template_overflow_sheet_written sheet=<name> count=<n>` — WARNING. Fired once per `write()` when any rows were clipped by a soft cap or were meant for a skipped template sheet, after those rows are written to the appended Overflow sheet. `sheet` is the Overflow sheet's name (`Overflow`, or `Overflow (2)` when the template already has an `Overflow` sheet); `count` is the total number of rows it holds, both kinds together. Not to be confused with `template_overflow`, which reports rows appended inside a template sheet. Extras: `sheet`, `count`.

## De-dup rule

`run_start` and `run_complete` fire **once per invocation that reaches logging setup**, from `cli/main.run` (the top frame). Sub-frames (e.g. `pipeline/batch.run_batch`) emit only their own scope-specific events (`rsid_start`, `rsid_complete`, `rsid_failure`) and never re-emit lifecycle events.

<!-- check: fast-path-flags -->

Fast-path commands (`--version`, `--help`, `--exit-codes`, `--explain-exit-code`, `--completion`, `--notion-print-database-schema`) skip `setup_logging`, and therefore also skip `run_start` / `run_complete`. Argument-parsing failures and invalid sampling-option combinations also exit before logging setup. This is the silent-fast-path contract; it is asserted by test.

## Frequency budget at default INFO

Approximate INFO record counts per run mode at `--log-level INFO` (default). Authoritative invariants are asserted in `tests/core/test_logging_info_budget.py`; the table below is a quick reference.

| Mode | Records |
|---|---|
| Single generate, `--format excel` | 19 |
| Single generate, `--format all` (5 writers) | 23 |
| Single generate, `--output -` (pipe; no output_write) | 17 |
| Single generate, `--dry-run` (no fetches, no writes) | 11 |
| Batch generate, N RSIDs, `--format excel` | 12 + 9N |
| Diff | 9 |
| Discovery / inspect / config / profile | 9–12 |
| `--validate-config` | 10 |
| `--sample-config` | 9 |
| `--config-status` | 9 |
| `--profile-list` | 9 |
| Fast-path (`--version`, `--help`, etc.) | 0 (skips `setup_logging`) |

Each mode's total is the sum of the 5-record startup banner plus the lifecycle records (`run_start`, `command_start`, optional `creds_resolved`, `command_complete`, `run_complete`, plus the optional auth bootstrap record, whose message starts `auth bootstrap ok`) plus per-component / per-write / per-command records that fire on that path. The batch budget grows linearly: per-RSID block × N RSIDs = `rsid_start` + 6 `component_fetch` + 1 `output_write` + `rsid_complete` = 9 each.

For N=10 RSIDs: **102 records.** For N=50: **462 records** — within `RotatingFileHandler` 10 MB rotation comfort zone (each NDJSON record averaging 300–600 bytes).

## VRS fetch behavior

Two fetchers in `api/fetch.py` degrade gracefully instead of failing the run: `fetch_classification_datasets` and `fetch_virtual_report_suites`. On SDK-side exception, both emit a WARNING instead of `component_fetch` INFO, return `[]`, and let the SDR build complete. A classification listing with a row that is not a JSON object takes the same path, with `error_class="ApiError"`. The WARNING record carries `rsid`, `component_type` (`"classification"` or `"virtual_report_suite"`), and `error_class` — but not `count` or `duration_ms` (the call did not complete). All other component fetchers fail the run on exception, and a response row they cannot read (a row that is not an object, or a segment or calculated metric `definition`, or a segment `compatibility`, that is not an object) fails the run with exit 12.

### Full expansion only

`fetch_virtual_report_suites` makes a single full-expansion call — `getVirtualReportSuites(extended_info=True)`. The SDK's `extended_info=False` path strips rows to `{name, vrsid}` (no `parentRsid`), which cannot support the client-side parent filter, so no reduced-expansion rung exists.

- **Success** — the `component_fetch` INFO record carries `expansion_level="full"`.
- **`exhausted`** — the retry budget is spent (or the call fast-fails on a permanent `VrsEndpointShapeError`). A WARNING with `expansion_level="exhausted"` and `error_class` fires, then the fetcher returns `[]`. No `component_fetch` INFO is emitted (the function returns before the INFO emit). Log-aggregation queries that filter `component_fetch` records by `expansion_level=exhausted` will never match — query the WARNING records instead.

### VRS parent-filter visibility

After the SDK call returns, `fetch_virtual_report_suites` filters rows client-side to those whose `parentRsid` matches the requested parent. When the filter drops one or more rows, a single `vrs_parent_filter` DEBUG record fires carrying `rsid`, `pulled`, `filtered`, `dropped_no_parent`, `dropped_other_parent` — so an operator investigating "where my VRS went" can find the answer under `--log-level=DEBUG` without needing to instrument anything. No record fires on the happy path (all pulled rows kept).

### Discovery-path counterpart

`fetch_virtual_report_suite_summaries` (used by `--list-virtual-reportsuites`) does NOT graceful-degrade — silently returning `[]` would falsely suggest the org has no VRS to a user who explicitly asked for the list. Instead it normalizes any SDK-side exception to `ApiError` so the CLI's typed catch returns exit 12. A DEBUG record carrying `component_type="virtual_report_suite"` and `error_class` fires before the raise so log aggregation can correlate the failure without adding interactive console noise.

### Snapshot envelope channel

In addition to the WARNING records, `fetch_virtual_report_suites` and `fetch_classification_datasets` return `FetchOutcome[T]`, which the builder collects into `SdrDocument.fetch_status` and the snapshot writer surfaces as `degraded_components: list[str]` / `partial_components: dict[str, str]` envelope keys. Log records remain the real-time signal; the snapshot envelope is the durable signal that survives into the diff comparator.

### Request-time minimal scope (`count_only=True`)

The two graceful-degrade fetchers accept a `count_only: bool = False` kwarg. For VRS the call shape is identical to the default path (a single full-expansion request — the reduced shape lacks `parentRsid` and cannot be counted against a parent); the `component_fetch` INFO record fires with `expansion_level="full"`. On failure, a `"virtual report suites fetch failed ... expansion_level=count_only"` WARNING fires (distinct from the default path's `"expansion_level=exhausted"`) so log analytics can distinguish the two failure paths.

Classifications' `count_only=True` is a no-op (the SDK has no expansion knob) — same call, same logs.

## Per-component fetch records

Six per-component fetchers in `api/fetch.py` each emit one `component_fetch` INFO record on success. The `component_type` extra discriminates the six fetchers — its values are `dimension`, `metric`, `segment`, `calculated_metric`, `virtual_report_suite`, and `classification`.

Required extras on every `component_fetch` INFO record: `rsid`, `component_type`, `count`, `duration_ms`.

Every SDK call in `api/fetch.py` is wrapped in either `_retry_and_normalize` (bubbling fetchers — dimensions, metrics, segments, calculated metrics, report-suite, report-suite-summaries, `resolve_rsid`) or `with_retries(classify_transient_sdk_call(...))` inside the try/except envelope (graceful-degrade fetchers — VRS ladder, classifications, VRS-summary discovery). Each retry emits a `retry_attempt` DEBUG record.

## Output file write records

Each writer in `output/writers/*` emits one `output_write` INFO record on a successful write. The `format` extra discriminates them — its values are `excel`, `csv`, `json`, `html`, `markdown`, `excel-template`, `ossie`, and `notion`. All but `notion` are in `INSTRUMENTED_MODULES` and are checked by the meta-test; the Notion writer emits the same `output_write` record but is not part of the instrumented set.

**One writer call → one record, regardless of file count.** The CSV writer produces 10 files per invocation (a summary, a coverage file, six per-component files, a references file, and the `<stem>._manifest.json` completion manifest; 11 when a quality audit ran adds `quality_issues`); it emits ONE `output_write` record with `count=10` (or `count=11`), not one record per file. The Ossie writer produces 2 files (the model and the portability report) and emits one record with `count=2`. Other writers produce 1 file each and emit `count=1`.

Required extras on every `output_write` INFO record: `format`, `output_path`, `count`, `duration_ms`, `rsid`. For writers whose `write()` returns a list of N paths, `output_path` is `str(paths[0])` — abstracted so a future internal change to a writer's file shape doesn't break the contract.

### Notion push event

`--push-to-notion` publishes a saved SDR JSON file or snapshot envelope to Notion without running a writer, so it emits its own record instead of `output_write`. `--watch --format notion` uses the same path.

- `push_to_notion` (INFO) — `cli/commands/push_to_notion.py::publish_payload_to_notion`. The detail page was written. Extras: `format=notion`, `notion_page_id`, `duration_ms`, `rsid`.

### Notion registry database events

When the SDR Registry database is configured (`NOTION_REGISTRY_DATABASE_ID`), the Notion writer and the `--push-to-notion` path emit additional records after the page write. They are additive — the `output_write format=notion` record is unchanged.

- `notion_registry_upserted` (INFO) — a database row was created or updated. Extras: `rsid`, `notion_row_id`, `duration_ms`.
- `notion_registry_unavailable` (WARN) — the database upsert failed (auth, missing required property, 5xx). The detail page still wrote and the run continues.
- `notion_registry_duplicate_rows` (WARN) — more than one row matched the `RSID` filter; the first is updated.
- `notion_registry_multi_source` (WARNING) — the registry database has more than one data source; the tool uses the first and logs the database id and count. Emitted from `output/notion_database.py::_resolve_data_source`.
- `notion_registry_property_missing` (DEBUG) — an optional registry property (e.g. `Company`) is absent from the live database schema; the field is silently skipped for this upsert. Emitted from `output/notion_database.py`. No extras; the property name is in the message (`name=`).
- `notion_registry_skipped` (DEBUG) — no database id resolved for this run (`NOTION_REGISTRY_DATABASE_ID` unset and `--notion-registry-database` not passed); the registry upsert step is skipped. Emitted from `output/writers/notion.py`. No extras; the message carries the RSID and the reason `no_database_id`.

### Notion prune events

Emitted by `--notion-prune-orphans`.

- `notion_prune_planned` (INFO) — dry-run preview from `cli/commands/notion_prune.py`; reports how many orphaned pages were found. Extra: `count`.
- `notion_page_archived` (INFO) — `output/notion_prune.py`. One page was successfully archived (or was already gone). No extras; the message carries the RSID and the page id.
- `notion_page_archive_failed` (WARNING) — `output/notion_prune.py`. The archive call raised an exception; the tombstone is kept for retry. No extras; the message carries the RSID, the page id, and the exception class name.
- `notion_prune_complete` (INFO) — `output/notion_prune.py`. Prune run finished; reports archived and failed counts in the message.

### Notion repair events

Emitted by `--notion-repair-database` via `cli/commands/notion_repair.py`.

- `notion_repair_planned` (INFO) — dry-run preview; reports how many properties would be added and how many type conflicts were found. Extras: `add`, `conflicts`.
- `notion_property_created` (INFO) — a missing property was added to the database. Extra: `notion_property_name`.
- `notion_repair_type_conflict` (WARNING) — a property exists but its type differs from the canonical schema; it is left untouched. Extras: `notion_property_name`, `want_type`, `have_type`.
- `notion_repair_complete` (INFO) — repair run finished; reports how many properties were added. Extra: `properties_added`.
- `notion_repair_error` (ERROR) — the registry database schema cannot be repaired safely (a `NotionRegistryError`). The command prints the error and returns `GENERIC`.
- `notion_repair_failed` (WARNING) — the repair call raised some other exception, such as an auth or network error. The command returns `GENERIC`. Extras: `reason`, `detail`.

### Notion create-database events

Emitted by `--notion-create-database` via `cli/commands/notion_create.py`.

- `notion_create_planned` (INFO) — dry-run preview for `--notion-create-database`; reports the planned title and parent page. Extras: `title`, `parent_page_id`.
- `notion_database_created` (INFO) — `--notion-create-database --yes` succeeded; carries the new `database_id`.
- `notion_create_existing_registry` (WARNING) — `--notion-create-database` ran while a registry id is already configured; an additional database will be created. Extra: `detail`.
- `notion_create_failed` (WARNING) — the `databases.create` call raised; the command returns `GENERIC`. Extras: `reason`, `detail`.

### Notion watch event

- `notion_watch_publish_failed` (WARNING) — a Notion publish call raised during a watch cycle. The cycle continues and retains pending work for retry after a successful capture. Emitted from `pipeline/watch.py`. No extras; the RSID is in the message.

## Validation cache events

`cache_event` is emitted at DEBUG level on `ValidationCache.get` / `ValidationCache.put` operations. Allowed values: `hit` / `miss` / `evict` / `expire`. The quality severity engine is the production caller; cache keys include the severity-table version so mapping changes invalidate.

## Appendix A — Event and field introductions

Most maintainers will not need this table. It records when each event and field was introduced into the logging surface. Note the scope of enforcement: the vocabulary meta-test only checks the modules in `INSTRUMENTED_MODULES` (`tests/core/test_logging_vocabulary.py`). Modules that log but are not checked are named in `EXEMPT_MODULES` in the same file. The Notion writer and every `notion_*` command except `notion_prune` are exempt. The Notion rows below (v1.20.0+) are therefore documented for history but are not enforced by the meta-test. For everyday use, the canonical-events and vocabulary sections above describe the *current* contract — every event listed there is active, regardless of when it landed.

| Event / field | Introduced |
|---|---|
| Lifecycle 7 (`run_start`, `run_complete`, `rsid_start`, `rsid_complete`, `component_fetch`, `output_write`, `snapshot_save`) | v1.4 / v1.5 (reserved-events exemption lifted v1.5) |
| Failure 3 (`auth_failure`, `rsid_failure`, `run_failure`) | v1.4 |
| `command_start` / `command_complete` / `creds_resolved` / `rsid_resolved` | v1.5 |
| Vocabulary additions: `command`, `creds_source`, `snapshot_spec`, `tool_version` | v1.5 |
| `agent_mode` field | v1.6 |
| Resilience 3 (`retry_attempt`, `vrs_expansion_fallback`, `vrs_parent_filter`); vocabulary: `expansion_level`, `pulled`, `filtered`, `dropped_no_parent`, `dropped_other_parent` | v1.7.0 (`vrs_expansion_fallback` and the `minimal` expansion level retired with the reduced-expansion ladder — see CHANGELOG) |
| `expansion_level=count_only` value | v1.7.2 |
| `degraded_components` / `partial_components` snapshot-envelope channel | v1.7.1 |
| Parallel batch fields: `worker_id`, `workers`, `cache_event` | v1.8.0 |
| Name-resolution: `name_match_strategy` | v1.9.0 |
| Batch sampling: `batch_sampled` event; `sample_size`, `sample_seed`, `sample_strategy`, `count_total` | v1.10.0 |
| Quality severity engine: `quality_audit_complete`, `quality_gate_evaluated`, `quality_auto_enabled`, `quality_policy_loaded`; vocabulary: `audit_naming`, `flag_stale`, `quality_total`, `quality_by_severity`, `severity`, `verdict`, `threshold`, `policy_path`, `fail_on_quality`, `quality_report` | v1.12.0 |
| Drift / trending: `trending_window_resolved`, `trending_compute_complete`; vocabulary: `duration`, `start_at`, `end_at`, `snapshot_count`, `total_changes`, `volatility_score` | v1.13.0 |
| Watch / scheduled: `watch_loop_start`, `watch_cycle_complete`, `watch_loop_stop`; vocabulary: `cycle`, `interval`, `watch_threshold`, `change_count`, `emitted`, `cycles_completed`, `rsids` | v1.14.0 |
| Git integration: `git_init_repo`, `git_commit_complete`, `git_op_failed`; vocabulary: `commit_sha`, `pushed`, `op`, `initial_commit` | v1.15.0 |
| Template-fill writer: `template_load`, `template_sheet_filled`, `template_sheet_skipped`, `template_overflow`, `template_sheet_clipped`; vocabulary: `sheet`, `sheets`, `rows_matched`, `rows_appended`, `rows_dropped`, `soft_cap`, `overflow_rows` | v1.16.0 |
| VRS exhaust hint: `vrs_unavailable`; vocabulary: `likely_cause` | v1.16.1 |
| Notion registry debug: `notion_registry_property_missing`, `notion_registry_skipped`; Notion prune: `notion_prune_planned`, `notion_page_archived`, `notion_page_archive_failed`, `notion_prune_complete`; Notion repair: `notion_property_created`, `notion_repair_type_conflict`, `notion_repair_complete`, `notion_repair_error`, `notion_repair_failed`; Notion watch: `notion_watch_publish_failed`; vocabulary: `notion_property_name`, `want_type`, `have_type`, `properties_added` | v1.20.0 |
| `notion_registry_multi_source` (WARNING); `notion_repair_planned` (INFO); vocabulary: `add`, `conflicts` | v1.20.1 |
| Notion create-database: `notion_create_planned` (INFO), `notion_database_created` (INFO), `notion_create_existing_registry` (WARNING), `notion_create_failed` (WARNING) | v1.21.0 |
| Snapshot comparison: `diff_scope_mismatch` (WARNING); vocabulary: `not_compared` | v1.22.0 |
| Watch: `settings_changes` field on `watch_cycle_complete` | v1.23.0 |
| Template overflow sheet: `template_overflow_sheet_written` (WARNING); reuses `sheet` and `count` | v1.23.0 |
| Covering baselines: `baseline_candidate_skipped` (WARNING) | v1.24.0 |
| Quality conventions: `quality_exception_unmatched` (WARNING); `reason` (`quality_flags` / `policy_naming`) on `quality_auto_enabled`; vocabulary: `rule_id`, `component_id` | v1.24.0 |
