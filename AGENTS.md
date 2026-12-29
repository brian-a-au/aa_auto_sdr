# AGENTS.md — aa_auto_sdr Tool Contract

`aa_auto_sdr` generates Solution Design Reference (SDR) documentation from an Adobe Analytics report suite. **Read-only against the Adobe Analytics 2.0 API.** This tool never creates, updates, or deletes anything in your Adobe Analytics environment.

---

## Setup

```bash
uv sync
```

Python 3.11+ required. See [`README.md`](README.md) for first-time install.

### Auth: Environment Variables

<!-- check: credential-variables -->

| Variable    | Required | Description                                                                  |
|-------------|----------|------------------------------------------------------------------------------|
| `ORG_ID`    | Yes      | Adobe Organization ID                                                        |
| `CLIENT_ID` | Yes      | OAuth Client ID                                                              |
| `SECRET`    | Yes      | Client Secret                                                                |
| `SCOPES`    | Yes      | OAuth scopes (verified-minimum: `openid,AdobeID,additional_info.projectedProductContext`) |

See [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) for the canonical no-space comma-separated scope form and the four-source resolution chain.

The four credential fields come from one source. The lookup uses the first source that holds any of them. A source that holds only some of them, e.g., `ORG_ID` and `CLIENT_ID` in the environment with no `SECRET`, exits `CONFIG` (10) and names the missing fields. The lookup does not fall back to a lower source. In `.env`, only the upper-case names are read, and a value is read as written, with no `${NAME}` filled in.

### Auth: Profile Alternative

```bash
uv run aa_auto_sdr --profile-add <name>     # create interactively
uv run aa_auto_sdr --profile-import <name> <file>   # create from a JSON file, with no prompt
uv run aa_auto_sdr --profile <name> ...     # use profile
export AA_PROFILE=<name>                    # set default
uv run aa_auto_sdr --config <path> ...      # credential from a JSON file (not with --profile)
```

Profiles stored in `~/.aa/orgs/<name>/`. Profile overrides env vars. `--profile-import` refuses a name that already exists; add `--profile-overwrite` to replace that profile.

A profile name holds letters, digits, dots, underscores and hyphens only, starts with a letter or a digit, and is 64 characters or fewer. Every command that reads or writes a profile checks the name first. A name that breaks the rule exits `CONFIG` (10) with `error: invalid profile name '<name>'` and a short reason on stderr. A profile folder that already exists under such a name is not read and not written: every command that names it, including the credential lookup, `--profile-show`, `--profile-test` and snapshot reads, exits `CONFIG` (10) before sign-in and changes nothing. The error gives the command that renames the folder, which keeps the credential and the snapshots. `--profile-list` still lists such a folder, so a name from that list can be refused. `--profile-add` also exits `CONFIG` (10) when an answer is empty, and exits `130` with `cancelled; profile not written` on stderr when you press Ctrl+C. In each of these cases nothing is written.

---

## Command Reference

### Discovery

```bash
uv run aa_auto_sdr --list-reportsuites [--format json|csv] [--output -]
uv run aa_auto_sdr --list-virtual-reportsuites [--format json|csv] [--output -]
```

Supports `--filter PATTERN`, `--exclude PATTERN`, `--limit N`, `--sort FIELD`.

For per-RSID metadata + component counts, see `--describe-reportsuite` under Inspection below.

`--interactive` shows a numbered list and asks a person to choose, so do not use it in unattended runs.

### Inspection (per report suite)

```bash
uv run aa_auto_sdr --describe-reportsuite      <RSID_OR_NAME> [--format json|csv] [--output -]
uv run aa_auto_sdr --list-metrics              <RSID_OR_NAME> [--format json|csv] [--output -]
uv run aa_auto_sdr --list-dimensions           <RSID_OR_NAME> [--format json|csv] [--output -]
uv run aa_auto_sdr --list-segments             <RSID_OR_NAME> [--format json|csv] [--output -]
uv run aa_auto_sdr --list-calculated-metrics   <RSID_OR_NAME> [--format json|csv] [--output -]
uv run aa_auto_sdr --list-classification-datasets <RSID_OR_NAME> [--format json|csv] [--output -]
uv run aa_auto_sdr --stats [<RSID>...]                          [--format json]
```

Supports `--filter`, `--exclude`, `--sort`, `--limit`.

### Generation

<!-- check: formats-and-aliases -->

| Format value | Output produced                       |
|--------------|---------------------------------------|
| `excel`      | `.xlsx` workbook (default)            |
| `csv`        | CSV file set: `<RSID>.<component>.csv` per component, plus `summary`, `coverage`, `references`, and `quality_issues` (only when a quality audit ran), then `<RSID>._manifest.json` written last (`manifest_version`, `complete`, `generated_at`, `files: [{name, sheet, sha256, rows, bytes}]`). Files are staged and published together; read the manifest to confirm a complete set.<!-- check: csv-files --> |
| `json`       | JSON file, with a top-level `coverage` object: `families: [{family, state, count, detail}]` and `quality: {state, detail, issue_count, severity_counts, gate}` |
| `excel-template` | The same as `excel` with `--template PATH`, which it requires: fills a copy of the template workbook |
| `html`       | HTML report                           |
| `markdown`   | Markdown file                         |
| `ossie`      | Two files: `<RSID>.ossie.json` (Apache Ossie semantic model, description only, no SQL) and `<RSID>.ossie.portability.json` (portability report, the `ossie_portability` input of sdr-grader). In no alias. Not valid with `--output -` (exit 15). Works with `--batch` and `--render-from`. See [`docs/OUTPUT_FORMATS.md`](docs/OUTPUT_FORMATS.md#apache-ossie-format). |
| `notion`     | A Notion page. In no alias. See [Notion setup](docs/NOTION_SETUP.md) |
| `all`        | All five file formats                 |
| `reports`    | Alias: excel + markdown               |
| `data`       | Alias: csv + json                     |
| `ci`         | Alias: json + markdown                |

```bash
# Single SDR (default Excel)
uv run aa_auto_sdr <RSID>

# Single SDR, JSON, custom dir
uv run aa_auto_sdr <RSID> --format json --output-dir /reports

# Batch (auto-detected from 2+ positionals; --batch flag preserved for back-compat)
uv run aa_auto_sdr <RSID1> <RSID2> <RSID3> --format ci

# Run summary for observability
uv run aa_auto_sdr <RSID> --format json --run-summary-json -
```

### Offline render

`--render-from TOKEN` rebuilds an SDR from a saved capture and runs the normal writers. It needs no credentials and makes no Adobe Analytics calls. `TOKEN` is an SDR JSON file (`--format json` output) or any snapshot token `--diff` accepts (path, `<RSID>@<ts>`, `<RSID>@latest`, `<RSID>@previous`, `git:<ref>:<path>`; `<RSID>@...` needs `--profile` or `--snapshot-dir`). Only an existing file path can be SDR JSON: `git:` and `<RSID>@...` tokens must point to a snapshot envelope. The input's report-suite rsid names the output files, so it must be a plain file-name token (no `/`, `\`, `..`, NUL, or leading `.`); an envelope's `rsid` must match `components.report_suite.rsid`.

```bash
# Re-render saved SDR JSON as Markdown
uv run aa_auto_sdr --render-from ./reports/<RSID>.json --format markdown --output-dir /reports

# Rebuilt JSON on stdout (the --agent-mode default for this command)
uv run aa_auto_sdr --render-from <RSID>@latest --profile prod --agent-mode | jq .collected_components

# Template fill from a snapshot
uv run aa_auto_sdr --render-from ./snapshots/<RSID>/<ts>.json --template ./template.xlsx --output-dir /reports
```

- Output keeps the capture's `captured_at`, `tool_version`, `collected_components` (null stays null for inputs that never recorded scope), `fetch_status`, and `quality`. JSON output adds `rendered_at` and `rendered_by_tool_version`; other formats add matching summary rows and a header line.
- Accepted flags: `--format` (generation formats and aliases; default `excel`), `--output-dir`, `--output -` (JSON only, else exit 15), `--template`, `--template-organization`, `--profile`, `--snapshot-dir`, `--agent-mode`, and the logging flags.
- Rejected with `2`: positional RSIDs, every other top-level action, `--format notion` (use `--push-to-notion`), and flags that need a fresh capture or belong to another mode (snapshot, retention, git, component filters, `--dry-run`, audit and quality flags, `--name-match`, retry/cache/batch/sampling flags, list filters, diff modifiers, watch modifiers, `--open`, `--show-timings`, `--run-summary-json`, `--yes`, Notion flags). Full list: [`docs/CLI_REFERENCE.md`](docs/CLI_REFERENCE.md#offline-render).
- Exits: `0` written; `1` the input is neither a valid snapshot envelope nor valid SDR JSON (unknown shape, row without `id`, duplicate ids in a family, missing or wrong-typed field, unsafe rsid), the same code `--push-to-notion` uses for bad input; `15` bad `--format`, non-JSON with `--output -`, or write failure; `16` token cannot be resolved or read, or an envelope is unsupported or malformed. On the stdout path errors go to stderr as the JSON error envelope and stdout stays empty.

### Parallel batch

`aa_auto_sdr --batch <RSID...>` accepts `--workers N` (1..16, default 1)
to run per-RSID SDR generation in parallel via a `ThreadPoolExecutor`.

- `--workers 1` (default): sequential, single-threaded.
- `--workers N>=2`: parallel run via the worker pool.
- `--fail-fast` opts out of the continue-on-error default on both paths:
  sequential runs stop at the first failure; parallel runs cancel pending
  workers. Unattempted RSIDs are recorded as cancelled failures. Fail-fast
  also covers the identifier-resolution phase: the first identifier that
  fails to resolve stops the batch, and the identifiers after it are recorded
  as cancelled. Without `--fail-fast`, every unresolvable identifier is
  reported in one run.

JSON log records on parallel runs include `worker_id` (the per-RSID
submission index, 0..N-1). Sequential runs omit the field. Agents
parsing logs should treat the field as optional.

Results are reported in input order on both paths, so the summary banner rows
and the `rsids` array in `--run-summary-json` do not depend on which worker
finished first. Log records still arrive in completion order.

Continue-on-error is the batch default; no opt-in flag is needed. The validation cache is gated by `--enable-cache`; VRS fetch sharing below is independent of that flag.

`--batch --format notion --workers N>1` is supported. A process-level lock serializes all `.notion_pages.json` writes so concurrent workers do not race. Note Notion's ~3 req/s API rate limit; the client retries HTTP 429 responses automatically, but high worker counts may increase latency on large batches.

Batch, stats, and inventory runs share a successful organization-wide VRS
fetch within the invocation, including a healthy empty response. So does one
name that matches several report suites. `--watch` shares one fetch between the
report suites of a cycle, and fetches again in the next cycle. Concurrent
batch workers join one in-flight fetch. Failed loads are not retained for later
calls; existing retry and degraded-fetch reporting still apply. Sharing is
scoped to the invocation and its client/company, requires no cache flag, and
does not persist across runs or watch cycles.

### Validation cache

`--enable-cache`, `--clear-cache`, `--cache-ttl SECONDS`, `--cache-size
ENTRIES` flags wire through to a `ValidationCache` instance. The quality
severity engine is the production caller; cache keys include the
severity-table version so mapping changes invalidate. The cache lasts for one run. Each report suite is audited once in a run, so the cache normally gets no hits and does not make a run faster. DEBUG log records
emit `cache_event=hit/miss/evict/expire`.

### Quality audits

`aa_auto_sdr <RSID> --audit-naming` adds a `quality.naming_audit` block
to the SDR document with case-style counts, prefix groupings, and
recommendations.

`aa_auto_sdr <RSID> --flag-stale` adds a `quality.stale_components`
block listing components matching stale-keyword / version-suffix /
date-pattern regexes.

Both flags are independent (either alone, or both together). Default
behavior (both off) leaves the `quality` field as `None` (`"quality": null`
in JSON output).

Snapshot envelope schema is `aa-sdr-snapshot/v4` for a full capture and
`aa-sdr-snapshot/v5` for a filtered one. Every new envelope carries a
top-level `collected_components` list (the families the capture requested);
the SDR JSON output carries the same key. Older majors (`v1`, `v2`, `v3`)
and `v4` files without the key remain readable; their scope is unknown
(`collected_components` absent), never inferred from empty arrays.
`--metrics-only` / `--dimensions-only` may be combined with `--snapshot` /
`--auto-snapshot`; diffs, watch, trending, and `--compare-with-prev` suppress
families a side did not collect (`comparability: "excluded"`) instead of
reporting removals, and log a `diff_scope_mismatch` WARNING. Automatic
baselines skip filtered snapshots: watch, `--compare-with-prev`, and trending
points compare against the newest earlier snapshot whose scope covers the
current capture (scope-less snapshots count as full), so a filtered snapshot
between two full ones hides nothing. They also look past a snapshot with a
degraded family that the current capture fetched without a problem. Diff JSON carries `baseline_skipped`
(captured_at values passed over), watch `change` events carry
`baseline: {captured_at, skipped}`, and trending points carry
`baseline_captured_at`. Pruning never deletes the newest full capture.
Explicit `--diff` tokens (`@previous`, `@<ts>`, paths) stay literal. See `docs/SNAPSHOT_DIFF.md` for the rules and
`CHANGELOG.md` for the per-version field additions.

SDR JSON output (file or stdout, including `--agent-mode`) adds derived
fields that snapshots never carry. Each calculated metric has
`formula_summary`, each segment has `definition_summary`, and both have
`metric_references` and `segment_references` (sorted ID lists). A top-level
`references` object lists, per calculated metric, segment, and virtual
report suite, its direct `references` (`status` `resolved` or `unresolved`)
and `referenced_by`. Summaries show definition parts outside the supported
grammar as `[unparsed: <func>]`. See
[Definition summaries and references](docs/OUTPUT_FORMATS.md#definition-summaries-and-references).

### Name resolution

`aa_auto_sdr <RSID_OR_NAME>` accepts `--name-match {exact,insensitive,fuzzy}` (default: `insensitive`).

- `exact`: literal RSID match, then exact-case name match.
- `insensitive` (default): literal RSID, then case-insensitive name match.
- `fuzzy`: insensitive first; falls back to SequenceMatcher at threshold 0.85.

Multi-match in `exact` / `fuzzy` mode raises `AmbiguousMatchError` with exit code 13 (`NOT_FOUND`); the candidate list is rendered to stderr. Under `--output -` (and `--agent-mode`) stderr carries the JSON error envelope instead, and its `message` lists the candidates as `rsid (name)`. `insensitive` mode returns all matches (the CLI then generates per-RSID).

An identifier that starts with two hyphens (`--`) is rejected with exit code 2 before the tool reads credentials or calls Adobe. This usually means a flag and its value were quoted as one argument, as in `aa_auto_sdr "--completion bash"`. The check covers positional identifiers, `--batch` values, and the values of `--describe-reportsuite`, `--list-metrics`, `--list-dimensions`, `--list-segments`, `--list-calculated-metrics`, and `--list-classification-datasets`. The error is a plain `error:` line on stderr, or the JSON error envelope under `--output -` and `--agent-mode`. An identifier that starts with one hyphen is still accepted, because a report-suite name can start with one.

### Diff field shaping

`aa_auto_sdr --diff <a> <b> --extended-fields` includes noisy fields
(description, tags, category, etc.) in diff output. Without the flag,
these fields are suppressed by default — diff output focuses on
identity, structure, and definition changes.

Diff JSON (and each `--compare-with-prev` JSON `report`) has a top-level
`coverage` object: `compare_fields`, `ignored_fields` (the effective set,
including the default extended-field set unless `--extended-fields`),
`component_types`, `settings_fields`, `settings_policy` (`reported`),
`show_only`, and `limitations` (stable IDs such as
`warn_threshold_counts_components_only` and `baseline_chosen_by_time`). See
`docs/SNAPSHOT_DIFF.md` for the full list. Watch events do not carry it.

### Batch sampling

`aa_auto_sdr --batch <RSID...>` and auto-batch invocations with two or more
positional identifiers accept three sampling flags that subset the batch list
before dispatch. Sampling options on a single-RSID run exit with `USAGE` (2).

| Flag | Type | Effect |
|------|------|--------|
| `--sample N` | int (>=1) | Subset N RSIDs from the batch list. `N >= len(batch)` is a no-op (full list runs, `BatchResult.sampled=False`). With `--dry-run` the preview lists a sampled subset of the right size and the run summary carries the sample fields; which RSIDs are drawn is only reproducible with `--sample-seed`, and the preview says so. |
| `--sample-seed N` | int | Integer RNG seed for reproducible sampling. Default: non-deterministic. |
| `--sample-stratified` | bool flag | Group RSIDs by code prefix (split on first `.` / `_` / `-`) and sample proportionally per group. Without the flag, sampling is uniform random. |

When sampling actually applies, the batch summary banner prints
`Sampled X of Y RSIDs (strategy=random[, seed=N])`, the run emits a
`batch_sampled` INFO log record (carrying `count`, `count_total`,
`sample_size`, `sample_seed`, `sample_strategy`), and `BatchResult`
records `sampled=True` along with `sample_size`, `sample_seed`, and
`total_available` fields. JSON-summary consumers can read those
fields directly.

Per-RSID SDR documents and snapshots are unaffected by sampling — it only changes which RSIDs run, not what each run produces.

### Inventory summary

`aa_auto_sdr [<RSID>...] --inventory-summary` emits a cross-RSID aggregate rollup of component counts (totals, min, max, avg per component type) plus a per-RSID detail block. The `--format json` output also carries a top-level `report_suites_count`. With no positional RSIDs, summarizes every visible report suite (mirrors `--stats`). Uses the `count_only` fetcher path — no full SDR build.

| Flag combination | Effect |
|------------------|--------|
| `--inventory-summary` | Aggregate over every visible RS. Table output (default). |
| `--inventory-summary <RSID...>` | Aggregate over the supplied RSIDs only. |
| `--inventory-summary --format table\|json\|csv` | Pick output format. Other formats (excel, html, markdown, all) error with `OUTPUT` (15). |

`--inventory-summary` lives in the same argparse `actions` mutex
group as `--stats`, `--describe-reportsuite`, and the list-actions, so
combining it with any other action returns a clean argparse error
(no manual precedence in `cli/main.py`).

Per-RSID fetch failures mark the affected components with `*` in table output; the JSON form attaches a `fetch_status` map to the per-RSID row. Mirrors `--stats` exactly.

### Quality severity engine

Naming audits (`--audit-naming`, `--flag-stale`) are severity-tagged and machine-readable; three flags promote them into a CI gate.

| Flag | Effect |
|------|--------|
| `--quality-report {json,csv}` | Emit a standalone quality report alongside SDR output. Default filename `quality_report_<RSID>_<timestamp>.{json,csv}`. |
| `--quality-policy <path>` | Load a JSON policy file. Top-level keys: `fail_on_quality`, `quality_report`, `naming`, `exceptions`. CLI flags always win over policy values. Hyphen / underscore canonicalization; optional `quality_policy` / `quality` envelope nesting. |
| `--fail-on-quality {CRITICAL,HIGH,MEDIUM,LOW,INFO}` | Exit `ExitCode.QUALITY` (17) if any non-excepted issue at or above the threshold exists. Case-insensitive. SDR output and snapshot still emit normally. |

Severity ladder (most severe first):

<!-- check: severities -->

| Severity | Source | Examples |
|----------|--------|----------|
| CRITICAL | (reserved) | future use |
| HIGH | (reserved) | future use |
| MEDIUM | `stale_keyword` | test, old, deprecated, legacy, obsolete, unused |
| LOW | `stale_keyword`, `version_suffix`, `date_pattern`, `case_inconsistency`, `naming_convention` | temp, backup, copy, archive; `_v2`; `_20240101`; mixed case styles; a name that breaks a policy naming rule |
| INFO | (reserved) | future use |

Finding fields. Every entry in `quality.issues` (SDR JSON, snapshots, and `--quality-report json`) has `severity`, `category`, `type`, `item_id`, `item_name`, `issue`, `details`, plus:

| Field | Type | Meaning |
|-------|------|---------|
| `rule_id` | str | `dq.stale_keyword.v1`, `dq.version_suffix.v1`, `dq.date_pattern.v1`, `dq.naming_case_inconsistency.v1`, `dq.naming_convention.v1`; fallback `dq.custom.unknown`. `vN` changes only when a rule's meaning changes. |
| `component_ids` | list[str] | Sorted affected component IDs. JSON and `--quality-report` keep the full list; CSV, Excel, Markdown, and HTML join them with `, ` and show at most 50, then `… (+N more)`. |
| `occurrences` | int | Number of affected components, counted across all audited types. |
| `excepted` | bool | True when a policy exception covers the finding. |
| `exception_reason` | str or null | The exception's `reason`; null when not excepted. |

`quality.summary` keeps `by_severity` and `total` for non-excepted findings and adds `excepted` (count of excepted findings). The gate verdict ignores excepted findings. The `--quality-report csv` columns are `severity,category,type,item_id,item_name,issue,rule_id,component_ids,occurrences,excepted,exception_reason`.

Policy keys `naming` and `exceptions`:

- `naming`: `{<type>: {"case": <style>, "pattern": <regex>}}`. `<type>` is one of `dimensions`, `metrics`, `segments`, `calculated_metrics`, `virtual_report_suites`, `classifications`. `case` is one of `snake_case`, `camelCase`, `PascalCase`, `Title Case`, `kebab-case`, `any`. `snake_case`, `camelCase`, `PascalCase`, and `kebab-case` are ASCII-only. `Title Case` allows lowercase a, an, and, as, at, by, for, in, of, on, or, per, the, to, vs, via, with after the first word. `pattern` is a user-supplied regex that must fully match the component name. Either key is optional, but a rule needs at least one. Violations produce `dq.naming_convention.v1` findings (LOW). Evaluated only in the naming audit, which a policy with `naming` rules always turns on (`quality_auto_enabled` with `reason=policy_naming`). Components with `standardComponent: true` are skipped; absent means checked, so use exceptions for flagged Adobe built-ins.
- `exceptions`: `[{"rule_id": ..., "component_id": ... | "component_type": ..., "reason": ...}]`. `reason` is required and non-empty; exactly one of `component_id` / `component_type`; `rule_id` must be a catalogued rule ID (no wildcards). An exception that covers no finding logs a `quality_exception_unmatched` WARNING.
- Schema errors (unknown keys, bad case styles, invalid regex, missing reason, unknown rule IDs, duplicate exceptions) exit `CONFIG` (10).

Behavior:

- **Auto-enable.** `--quality-report` or `--fail-on-quality` without
  `--audit-naming` / `--flag-stale` auto-enables both audits. A policy
  with `naming` rules always turns on `--audit-naming`.
- **Mode-scoping.** Quality flags outside SDR generation (`--stats`,
  the discovery/inspection list-actions, `--inventory-summary`,
  `--diff`) exit `USAGE` (2).
- **Batch precedence.** `PARTIAL_SUCCESS` (14) outranks `QUALITY` (17).
  Build failures are more actionable than quality verdicts; users
  fixing partial failures re-run and then see the gate.
- **Cache.** `quality.run_audits` is the production caller of `ValidationCache`. The cache is in memory for one run. Its key includes the severity-table version and a hash of the policy naming rules and exceptions.

Note on `--max-issues`: there are *two* concepts with the same surface name. The CLI flag `--max-issues N` for `--diff` rendering is real and valid (caps per-component added/removed/modified counts in the rendered diff). The policy-file key `max_issues` (and `allow_partial`) are NOT supported keys in `--quality-policy` files — the loader rejects them with `ConfigError`.

### Drift / trending windows

Apply the snapshot comparator across a window of snapshots for one or
more RSIDs. Reads existing snapshot files only — no AA API contact, no
SDR rebuild, no auth required. Two new actions; both are mutually
exclusive with the rest of the actions group.

| Flag | Effect |
|------|--------|
| `--trending-window <DURATION>` | Per-RSID time-series of component lifecycle counts plus a derived drift summary. Duration grammar `Nh|Nd|Nw` (e.g. `30d`, `12h`, `4w`). Multi-RSID supported via positionals. |
| `--compare-with-prev` | Diffs each RSID's latest snapshot against a baseline. The baseline is the newest earlier snapshot whose scope covers the latest one, so it is not always `@previous`: a filtered snapshot in between is skipped, and so is one with a degraded fetch where the latest is healthy. Labels still read `@previous` and `@latest`. Multi-RSID emits one combined result; maximum per-suite exit code wins. JSON schema `aa-compare-with-prev/v1` has ordered `results` and top-level `exit_code`; each result contains `rsid`, `exit_code`, and either `report` or `error` (`error_type`, `error`). Reuses diff flags. |
| `--snapshot-dir <PATH>` | Override the active snapshot directory used by capture, diff, list/prune, compare-with-prev, trending, and watch actions. |

Examples:

```bash
# 30-day drift window for one report suite (console output, default)
uv run aa_auto_sdr <RSID> --trending-window 30d --profile prod

# 30-day drift across three RSIDs as JSON for dashboards
uv run aa_auto_sdr rs1 rs2 rs3 --trending-window 30d --format json --profile prod

# Latest vs previous snapshot for one report suite
uv run aa_auto_sdr <RSID> --compare-with-prev --profile prod
```

Output formats: `console` (default), `json` (schema `aa-trending/v1`),
`markdown`. Multi-RSID renders per-RSID blocks (console / markdown) or
wraps in `{"reports": [...]}` (json).

Drift summary (always included; no opt-in flag) carries:

- `total_changes` — sum of added + removed + modified across all pairs.
- `volatility_score` — `total_changes / (starting_components * n_pairs)`,
  clamped to `[0.0, 1.0]`. 0.0 = stable; 1.0 = fully churned per pair.
- `most_active_component_type` — type with the highest churn over the
  window (or `null` if zero churn).
- `churn_by_component_type` — per-type counts.
- `settings_changes` — changed report-suite fields over the window, counted
  separately and never part of `total_changes`. Each series point also carries
  its own `settings_changes` (`null` for the first point).

Behavior:

- `--trending-window` requires positional RSIDs (no auto-discover); no
  positional → `USAGE` (2).
- Empty window for one RSID → warning + `PARTIAL_SUCCESS` (14); empty
  for all RSIDs → `NOT_FOUND` (13).
- A snapshot in the window that cannot be read or does not validate →
  `SNAPSHOT` (16), with the file named on stderr. Drift counts cover the
  whole window, so an unreadable file is reported rather than skipped.
- Window upper bound is "now at compute time," not "the most recent
  snapshot's timestamp."
- Component sections that are not comparable (not collected on a side, unknown legacy scope, degraded or partial fetches) contribute zeros to drift counts, so filtered or degraded snapshots don't inflate scores. Each `delta_by_type` entry carries `comparability` and `suppression_reason`.

Drift in `aa_auto_sdr` is per-RSID lifecycle churn and is always included in `--trending-window` output; no separate opt-in flag is needed.

### Watch mode

`aa_auto_sdr <RSID>... --watch --interval <duration>` enters a foreground
monitoring loop. Each cycle: fetch the report suite, save a snapshot, diff
vs the previous snapshot, and emit one NDJSON event on stdout. The loop
runs until SIGINT / SIGTERM (exit 0) or an unrecoverable fatal error. Per-cycle
fetch failures emit `error` events and continue the loop — they do not
terminate it. `--watch-threshold N` (default `1`) sets the minimum total
change count to trigger a `change` event; `--watch-threshold 0` emits every
cycle including zero-change cycles (heartbeat mode). With N above 1, a cycle
below N emits nothing and keeps its baseline, so small changes are reported
once they add up to N. A restart begins again from the newest snapshot.

```bash
# Watch one report suite every hour; pipe events to jq
uv run aa_auto_sdr rs_prod_us --watch --interval 1h --agent-mode | jq -c .

# Watch multiple RSIDs every 6 hours; threshold of 5 changes before emitting
uv run aa_auto_sdr rs_prod_us rs_prod_eu --watch --interval 6h --watch-threshold 5

# Heartbeat mode — emit every cycle even when nothing changed
uv run aa_auto_sdr rs_prod_us --watch --interval 1d --watch-threshold 0

# Route events to a file while keeping stderr logs
uv run aa_auto_sdr rs_prod_us --watch --interval 1h --log-format json > events.ndjson
```

Event types (schema `aa-watch-event/v1`, NDJSON on stdout):

- `baseline` — first cycle for an RSID; always emitted (no prior snapshot to diff against).
- `change` — subsequent cycle where `total_changes >= watch_threshold`, or
  where any report-suite setting changed (timezone, currency, name, and so
  on). Setting changes ignore the threshold; `total_changes` stays
  component-only. `summary.settings_changes` counts changed setting fields.

`summary.by_type.<family>` entries carry `added`, `removed`, `modified`, and
`comparability` (`comparable`, `excluded`, `unknown`, `degraded`, or
`partial`). Entries that are not comparable also carry `suppression_reason`
(for example `not collected in target`). Their zero counts mean "not
comparable", not "no changes", and they never count toward the threshold.
- `error` — per-RSID fetch failure within a cycle; loop continues.

Before fetching, watch skips recognized malformed history with a warning and
selects the newest usable snapshot in the existing filename order. Skipped
files remain unchanged. If none is usable, the fresh capture establishes a
baseline. A recovery comparison spans the gap since the selected capture.
Unsupported schemas, errors reading discovered snapshot files, and valid
snapshots with a mismatched RSID remain cycle errors without fetching or saving
that suite; other suites and later cycles continue. Directory-listing failures
also produce cycle errors before fetching or saving, including failures after
part of the directory has been read. A missing RSID directory at initial open
or a readable empty directory still permits a baseline. Diagnostics use
stderr/logs, preserving stdout NDJSON.

A bootstrap failure before the loop starts exits `CONFIG` (10) for a missing
or incomplete credential, `AUTH` (11) for an OAuth failure (including
credentials Adobe rejects at sign-in), and `API` (12) for a network or SDK
failure anywhere in the bootstrap. No NDJSON event is emitted, since the loop
never ran.

SIGINT / SIGTERM → exit 0. Rejected when paired with `--watch` (exit `USAGE` 2): `--quality-policy`, `--fail-on-quality`, `--quality-report` (watch runs no audit), `--metrics-only` / `--dimensions-only` (watch captures every component family), and `--dry-run`, `--auto-prune`, `--keep-last`, `--keep-since`, `--run-summary-json` (watch does not apply them). `--interval` or non-default `--watch-threshold` without `--watch` are also rejected (exit `USAGE` 2).

`--watch --format notion` publishes baseline captures, changes meeting
`total_changes >= max(--watch-threshold, 1)`, and any cycle with a report-suite
setting change. A failed publication remains pending
and is retried once after each later successful capture, including unchanged
cycles. A newer eligible capture replaces the pending snapshot; below-threshold
captures do not. Fetch/history errors do not trigger publication or clear pending
work. Heartbeats without pending work do not publish.

A `notion_watch_publish_failed` WARNING records a failed attempt and the loop
continues. Pending work lasts for the current invocation only. Once Notion
returns a created page ID, retries reuse it, including if local registry writes
fail during that invocation. A later explicit `--notion-force-new` replacement
in the local registry takes precedence over the in-memory retry identity.
A creation failure that returns no page ID cannot guarantee duplicate prevention.

### Notion registry options

With `--format notion` or `--push-to-notion`, `--no-notion-registry` skips the registry database for this run, and `--notion-company NAME` writes a company name to the registry row.

### Notion standalone modes

Three maintenance modes operate without generating SDRs. All three default to **preview** (no changes) and require `--yes` to apply changes.

<!-- check: notion-modes -->

| Flag | Exit on success | What it does |
|------|-----------------|--------------|
| `--notion-prune-orphans` | `OK` (0) | Preview: print orphaned page ids. With `--yes`: archive each page in `.notion_pages.json`'s `superseded` list (Notion trash, recoverable). If any archive call fails, the run exits `OUTPUT` (15) and keeps that page's tombstone so the next run can retry it. |
| `--notion-repair-database` | `OK` (0) | Preview: print missing and conflicting properties. With `--yes`: additively create missing properties in the registry database. Requires `NOTION_REGISTRY_DATABASE_ID` or `--notion-registry-database`. |
| `--notion-create-database` | `OK` (0) | Preview: print the planned title and parent page. With `--yes`: create the SDR Registry database with the full canonical schema under `NOTION_PARENT_PAGE_ID` and print the new database id. Requires `NOTION_TOKEN` and `NOTION_PARENT_PAGE_ID`. Standalone mode: exits `USAGE` (2) if combined with generation, `--batch`, `--push-to-notion`, `--diff`, `--watch`, `--notion-prune-orphans`, or `--notion-repair-database`. |
| `--notion-database-title NAME` | — | Override the title of the database created by `--notion-create-database` (default: `AA SDR Registry`). Exits `USAGE` (2) without `--notion-create-database`. |

```bash
# Dry-run preview
uv run aa_auto_sdr --notion-prune-orphans
uv run aa_auto_sdr --notion-repair-database
uv run aa_auto_sdr --notion-create-database

# Apply
uv run aa_auto_sdr --notion-prune-orphans --yes
uv run aa_auto_sdr --notion-repair-database --yes
uv run aa_auto_sdr --notion-create-database --yes

# Create with a custom title
uv run aa_auto_sdr --notion-create-database --notion-database-title "Acme SDR Registry" --yes
```

Without `--yes`, all three modes only preview and make no changes (including on non-tty stdin); pass `--yes` to apply. All modes require the `[notion]` extra and `NOTION_TOKEN`. `--notion-repair-database` additionally requires a database id. `--notion-create-database` additionally requires `NOTION_PARENT_PAGE_ID`.

### Template-fill Excel writer

Hands-on workflow guide: [`docs/TEMPLATE_WORKFLOW.md`](docs/TEMPLATE_WORKFLOW.md) — covers first-run, batch, snapshot/git composition, coverage map, and the six `template_*` log events used as health signals in unattended runs.

<!-- check: overflow-reasons -->

A filled workbook also carries two appended sheets that agents can read without parsing logs. `Template Coverage` is always present: it counts rows matched, appended, and sent to overflow, lists skipped sheets (missing or unanchored) and template columns the writer cannot fill, and gives each component family's coverage state. `Overflow` is present only when a template sheet hit its `max_row + 50` soft cap or a template sheet was skipped: it holds every such row with its template sheet, a `Reason` (`clipped`, `sheet missing or unanchored`, `sheet has no id column`, `sheet has none of the expected columns`), component type, component ID, and the values the template sheet would have received. Overflow never changes the exit code.

| Flag | Semantics |
|------|-----------|
| `--template PATH` | Path to an existing `.xlsx` template. Switches the Excel writer to fill-mode for the run. Required readable `.xlsx`; missing/dir/non-`.xlsx` → USAGE (2). `--format excel-template` without `--template` → USAGE (2). Routes resolved `excel` formats to `excel-template`. Composes with `--batch`. Rejected with `--watch`, `--diff`, list/inspect actions, and naturally rejected by `--agent-mode` (no `excel` in agent-mode's forced format set). |
| `--template-organization NAME` | Organization string written to `Glossary!C2`. Defaults to report suite name. Requires `--template`. |

**Dropped flags:**

- `--template-overwrite-reserved` — dropped from the roadmap. Per the
  spec: match-by-id is the uniform rule, customer-edited descriptions should
  be re-applied after generation. argparse-rejected if passed.

### Git integration

Commit each snapshot to a git-versioned audit trail under the snapshot
directory. The directory IS the git repo — initialized on first use, no
explicit setup step.

```bash
# Commit each snapshot from a single SDR build.
uv run aa_auto_sdr <RSID> --git-commit

# Commit and push.
uv run aa_auto_sdr <RSID> --git-commit --git-push

# Custom commit message.
uv run aa_auto_sdr <RSID> --git-commit --git-message "Audit trail: release 2.3"

# Inside a watch loop — closes the agent-native loop.
uv run aa_auto_sdr <RSID> --watch --interval 1h --git-commit --git-push
```

**Auto-init:** First `--git-commit` on a non-repo directory runs:
`git init --initial-branch=main`, `git config --local commit.gpgsign false`,
writes `README.md`, creates the initial commit. A `README.md` that is
already there stays as it is, and the initial commit is then empty.

**Remote configuration:** Run `git remote add origin <url>` inside the
snapshot directory before using `--git-push`. The first push then sets the
upstream with `git push -u origin HEAD`. We do not manage credentials or
remotes.

**Composition:**
- `--git-commit` is a modifier; it requires an SDR-generating action
  (bare RSID, `--batch`, or `--watch`). Pairing with `--diff`,
  `--stats`, `--list-X`, `--trending-window`, `--compare-with-prev`, or
  `--inventory-summary` is rejected (USAGE 2).
- `--git-push` requires `--git-commit` (USAGE 2 otherwise).
- `--git-message` requires `--git-commit` (USAGE 2 otherwise).

**Pipe composition:** `--git-commit` also works with `--format json --output -`.
The SDR JSON is written to stdout first, and then each snapshot is committed.
Stdout holds only the SDR JSON. If a git step fails, the run exits `SNAPSHOT`
(16) and writes one JSON error envelope to stderr.

**Watch composition:** Each cycle that emits a `baseline` or `change`
event also commits. NDJSON event payload gains an optional `git` block
on success:

<!-- check: json-watch-change -->

```json
{"schema": "aa-watch-event/v1", "event": "change", "cycle": 7,
 "rsid": "rs_a", "started_at": "…", "ended_at": "…",
 "snapshot_path": "/home/me/.aa/orgs/prod/snapshots/rs_a/2026-05-11T15-00-00+00-00.json",
 "summary": {},
 "baseline": {"captured_at": "2026-05-11T14:00:00+00:00", "skipped": []},
 "git": {"committed": true, "commit_sha": "abc1234567…", "pushed": true}}
```

`snapshot_path` is the full path of the snapshot file (the snapshot directory plus `<RSID>/<timestamp>.json`), written with forward slashes.

On Git failure, the original baseline/change event emits first, followed by a
separate `error` event. If the snapshot commit completed before a later failure,
the snapshot event retains its `git` block and any known commit SHA:

<!-- check: json-watch-error -->

```json
{"schema": "aa-watch-event/v1", "event": "error", "cycle": 7,
 "rsid": "rs_a", "started_at": "…", "ended_at": "…",
 "error_type": "GitPushError", "error": "remote rejected: …"}
```

The watch loop never dies on git failure — per-cycle errors continue
the loop (same posture as fetch errors). Git timeouts and filesystem failures
follow this contract too. A repository probe failure does not trigger
auto-initialization. A timed-out commit is not reported as completed without
evidence; a failed SHA lookup after a confirmed commit reports completion with
a null SHA and skips push.

**Batch composition.** Each RSID's snapshot commits as a separate commit
(pathspec-scoped to `<rsid>/`). Unrelated staged and unstaged files stay intact;
a later suite commit does not absorb files staged by an earlier failed commit.
Workers are serialized for git operations
regardless of `--workers` setting. Per-RSID git failures surface in
`RunResult.git_op` and on stderr; if any RSID's git operation fails but
every SDR succeeded, the batch exits `PARTIAL_SUCCESS` (14) instead of
`OK` (0). The batch-precedence rule still holds: `PARTIAL_SUCCESS` outranks
`QUALITY`, and an all-failed batch surfaces the last failure's exit code.

**Dropped flags (for parity with cja):**
- `--git-init` — replaced by lazy auto-init on first `--git-commit`.
- `--git-push-on-change` — reduces to `--git-push` (commit already
  short-circuits on no-diff).

### Comparison / Diff

```bash
# Live diff of two snapshots (paths, snapshot specs, or git refs)
uv run aa_auto_sdr --diff <a> <b> [--format json] [--output -]
```

Diff inputs accept paths, `<rsid>@<ts>|@latest|@previous`, and `git:<ref>:<path>`.

Key flags: `--color-theme {default,accessible}`, `--changes-only`, `--summary`, `--show-only TYPES`, `--max-issues N`, `--side-by-side`, `--quiet-diff`, `--diff-labels A=… B=…`, `--reverse-diff`, `--ignore-fields description,tags`, `--warn-threshold N`. PR-comment renderer: `--format pr-comment`. CI integration: `$GITHUB_STEP_SUMMARY` auto-append for `--diff` runs.

### Snapshots

```bash
# Save a snapshot alongside generation (profile-scoped; default store without --profile)
uv run aa_auto_sdr <RSID> --profile <name> --snapshot

# Auto-snapshot + retention (per-RSID; profile-scoped, default store without --profile)
uv run aa_auto_sdr <RSID> --profile <name> --auto-snapshot --auto-prune --keep-last 20

# List / prune snapshots (both require --profile or --snapshot-dir)
uv run aa_auto_sdr --profile <name> --list-snapshots [<RSID>]
uv run aa_auto_sdr --profile <name> --prune-snapshots --keep-last 20 --dry-run
uv run aa_auto_sdr --profile <name> --prune-snapshots --keep-since 30d --yes
```

Standalone snapshot lifecycle commands (`--list-snapshots`, `--prune-snapshots`) require `--profile` or `--snapshot-dir` — snapshots are stored under `~/.aa/orgs/<profile>/snapshots/`. (Capture via `--snapshot` / `--auto-snapshot` differs: it falls back to the `default` store when neither is given.) Per-RSID retention semantics. `--prune-snapshots` requires `--yes` for non-tty stdin (or `--dry-run`); refuses with `USAGE` (2) otherwise. The refusal message goes to stderr, so stdout stays empty.

### Diagnostics

```bash
uv run aa_auto_sdr --version                      # alias: -V
uv run aa_auto_sdr --exit-codes                   # full exit-code list
uv run aa_auto_sdr --explain-exit-code <CODE>     # human-readable explanation
uv run aa_auto_sdr --completion {bash,zsh,fish}   # shell completion script
uv run aa_auto_sdr --notion-print-database-schema  # Notion registry schema (no API calls)
```

### Validation

```bash
# Shape-only validation, no Adobe API call
uv run aa_auto_sdr --validate-config

# Full credential resolution chain (text output), no Adobe API call
uv run aa_auto_sdr --config-status

# The same check as JSON on stdout (schema adobe-credentials/v1/config-check)
uv run aa_auto_sdr --config-status --format json

# Live test of a profile as JSON (schema adobe-credentials/v1/live-test)
uv run aa_auto_sdr --profile-test <name> --format json

# Print a config.json template
uv run aa_auto_sdr --sample-config

# Full-pipeline auth-and-resolve dry run (requires <RSID>)
uv run aa_auto_sdr <RSID> --dry-run
```

---

## Exit Codes

<!-- check: exit-codes -->

| Code | Meaning                                                     | Agent Action                                       |
|------|-------------------------------------------------------------|----------------------------------------------------|
| `0`  | Success                                                     | Continue; consume stdout output                    |
| `1`  | Generic / uncategorized failure                             | Abort; read stderr (JSON error envelope, `Error [code]:` line or `error:` line, see Output Conventions) |
| `2`  | Argument / usage error                                      | Abort; check `--help`                              |
| `3`  | Diff `--warn-threshold` exceeded (diff itself ran OK)       | Notify; optionally escalate                        |
| `10` | Bad config / missing credentials                            | Abort; run `--config-status` or `--validate-config` |
| `11` | OAuth Server-to-Server failure                              | Abort; verify scopes, integration profile          |
| `12` | Adobe Analytics API request failed                          | Retry if transient                                 |
| `13` | Report suite or other resource not found                    | Abort; verify RSID                                 |
| `14` | Batch ran with mixed success and failure                    | Flag for review; consume per-RSID summary          |
| `15` | Output writer failure (filesystem / format mismatch)        | Abort; check `--output-dir` perms, `--output -` mutex with `--run-summary-json -` |
| `16` | Snapshot resolve / schema / git failure                     | Abort; verify snapshot path / git ref              |
| `17` | Quality gate breached: `--fail-on-quality` threshold exceeded | SDR + snapshot still emitted; consume `quality.summary` from output |
| `130`| KeyboardInterrupt (SIGINT) — OS/shell convention           | Treat as cancelled; retry if appropriate           |

Exit code 1 takes precedence over 2 if both apply. Use `--explain-exit-code CODE` for runtime lookup.

> Code `130` is the conventional "cancelled" exit — the shell's SIGINT (Ctrl-C) convention, and also what interactive mode returns on EOF (Ctrl-D). It is **not** part of the tool's own registry: it is not listed by `--exit-codes`, and `--explain-exit-code 130` returns a usage error (exit 2). The tool's registered codes are `0`, `1`, `2`, `3`, and `10`–`17`.

---

## Output Conventions

- Use `--format json --output -` for machine-parseable stdout where supported.
- Machine-readable stdout uses `json` or `csv` (where supported by the command family).
- Every error and warning message goes to stderr, on every command. Stdout
  carries only the requested payload, so a failed run leaves it empty rather
  than putting a human sentence in the stream a caller is parsing.
- `--output -` implies `--quiet` (banner/progress and INFO records on stderr suppressed; errors, warnings, and final result paths still print; the per-run log file is unaffected). Same for `--run-summary-json -`.
- Under `--agent-mode`, the preset always applies the implicit `--output -` *before* the per-command-family resolver suppresses it for file-only formats (single SDR / batch). The implicit `--quiet` is derived from that pre-suppression output, so `aa_auto_sdr <RSID> --agent-mode --format excel` runs silently on stderr even though the SDR artifact is written to a file. This is the intended UX for unattended runs. For verbose stderr under agent-mode, pass `--log-level DEBUG` (widens the file logger; the console stays quiet by contract). `--quiet=false` is not a supported override — for verbose stderr you must avoid the implicit `--output -` by passing a non-stdout `--output PATH` (or, for SDR generation, simply omit `--agent-mode`).
- On failure under `--output -`, single SDR generation, `--diff`, `--compare-with-prev`, and `--render-from` write one JSON error envelope on one line to **stderr**, and its `code` is the process exit code:<!-- check: error-envelope -->
  <!-- check: json-error -->

  ```json
  {"error":{"code":10,"type":"ConfigError","message":"Missing credentials","hint":"..."}}
  ```
  `message` is scrubbed of secrets. `hint` is the first remediation line from `--explain-exit-code CODE`, or `""`.
  An error that stops the credential lookup is printed first as one line in the form `Error [code]: message`, with a problem code of the credentials standard, e.g., `partial_source`. The JSON error envelope then follows on the last line of stderr, so read the last line for the envelope. A notice line has the form `Notice [code]: message`. See `docs/CONFIGURATION.md` for the codes.
  Other commands print a plain `error:` line to stderr instead, even under `--output -`. A credential error is the `Error [code]:` line there too. This covers discovery, inspection, `--stats`, `--inventory-summary`, `--trending-window`, and the snapshot commands. Batch rejects `--output -` with a plain `error:` line too.
- `--run-summary-json PATH` writes a structured run summary to file or stdout (`-`). Generate / batch only — discovery, inspect, and diff routes ignore it. In each `rsids` row, `snapshot_path` is the snapshot that the run saved for that suite, also with `--output -`. It is `null` when none was saved or the suite failed.
- **Mutex:** `--run-summary-json -` + `--output -` exits `OUTPUT` (15) before any work. `--agent-mode` applies the implicit `--output -`, so explicit `--run-summary-json -` triggers this on generate / batch routes.
- **Mutex:** `--dry-run` + `--output -` on a single SDR exits `USAGE` (2) before any work, because the preview is plain text. `--agent-mode` alone does not trigger it: a single SDR under agent mode writes a file.
- `--explain-exit-code CODE` writes the explanation to stdout (always). It is a fast-path action that does not interact with `--run-summary-json` or `--agent-mode`.

For unattended runs against the live AA API, tune retry behavior with:

```bash
aa_auto_sdr <RSID> --max-retries 6 --retry-base-delay 1.0 --retry-max-delay 30.0
```

Defaults: `--max-retries 3`, `--retry-base-delay 0.5`, `--retry-max-delay 10.0`. `--retry-max-delay` above `86400` (one day) exits `USAGE` (2).
Retries fire on transient SDK failures (the spike-confirmed shape — `KeyError`/
`ValueError` from indexing into urllib3-stub error responses, plus
`requests.ConnectionError`/`Timeout`); permanent failures (auth, validation,
unknown RSID) surface immediately. Retry attempts emit `retry_attempt` DEBUG
records under `--log-format json` so log aggregation can quantify retries
per run.

**Note on stall budget.** `aanalytics2` performs its own urllib3-level retries
inside each outer attempt (3 internal retries, i.e. 4 attempts, with
`backoff_factor=1`, hardcoded). Our `--max-retries` runs *outside* that, so the worst-case
HTTP-request count for a hard-failing endpoint scales as
`(urllib3_retries + 1) × (--max-retries + 1)`. At the default `--max-retries 3`
that's up to 16 requests; at `--max-retries 6` it's up to 28. Wall-clock
stalls scale similarly because urllib3 honors `Retry-After` and exponential
backoff. Tune `--max-retries` deliberately for unattended runs where total
budget matters.

All fetchers — including VRS — use this single-rung formula. (An earlier reduced-expansion fallback rung doubled the VRS budget; it was retired because the SDK's `extended_info=False` rows lack `parentRsid` and the rung could only ever return empty.)

### `fetch_status` field on inspect/stats JSON output

`--describe-reportsuite` and `--stats` JSON output gains an optional
per-record `fetch_status` field that mirrors the snapshot envelope's
`degraded_components` / `partial_components` semantics. Shape:

<!-- check: json-describe excerpt -->

```json
{
  "rsid": "demo.prod",
  "virtual_report_suites": 0,
  "classifications": 5,
  "fetch_status": {
    "virtual_report_suites": {
      "status": "degraded",
      "expansion_level": null
    }
  }
}
```

- Field absent when all components are healthy (additive — back-compat).
- Plural component-type keys: `"virtual_report_suites"`, `"classifications"`.
- `status` enum: `"degraded"` (no data) | `"partial"` (data at reduced
  expansion).
- `expansion_level` is `null` for `degraded`, a string for `partial`.

For text-format consumers, the equivalent signal is a `*` marker on the
count cell + a footer line; `--list-classification-datasets` emits a
stderr banner.

---

## VRS Fetch Degradation

When Adobe's `/reportsuites/virtualreportsuites` endpoint fails (after the configured retry budget exhausts, or immediately on a permanent endpoint-shape error), `aa_auto_sdr` degrades gracefully: the SDR is generated with an empty VRS list and the snapshot envelope records the degradation. The structured `expansion_level` field carries `full` on the success INFO record and `exhausted` / `count_only` on the failure WARNING. There is no reduced-expansion fallback — the SDK's `extended_info=False` rows lack `parentRsid`, so a minimal call cannot be attributed to a report suite.

**Listings with more than 1,000 rows.** Adobe returns the report suite list and the virtual report suite list in pages of 1,000. For an org with more than 1,000 report suites or more than 1,000 virtual report suites, a later page that comes back as an error is retried with the rest of the listing, under the same retry budget. If that page keeps failing, the run exits `12` for discovery listings and name resolution, and the VRS section is recorded as degraded for SDR generation. The tool no longer returns a short list as if it were complete. One limit remains: a page that comes back with fewer rows than it should, but not as an error, cannot be detected. This includes a page with no rows, which Adobe can return legitimately.

**Snapshot signalling.** Degraded-fetch snapshots carry `degraded_components` markers in the envelope (`partial_components` remains in the schema and is still honored when reading snapshots written by earlier releases); the diff comparator suppresses sections with mismatched fetch quality rather than rendering false-modified VRS rows. Pre-`v2` snapshots load forward-compat as if all components were healthy.

**Envelope keys for agent introspection.** Current (`v4`) snapshots
carry two fetch-status keys directly accessible via `jq`:

- `.degraded_components` — list of component-type names whose fetch
  returned no data (e.g., `["classifications"]`).
- `.partial_components` — dict mapping component-type name to expansion
  level (e.g., `{"virtual_report_suites": "minimal"}` in snapshots written
  by earlier releases; current releases no longer produce partial fetches
  but the key remains present and honored by `--diff`).

Both keys are always present (empty `[]` / `{}` when nothing is
degraded). Pre-`v2` snapshots lack these keys; the loader fills them
in-memory at load time. The `v4` envelope additionally carries a
`quality` block (`issues`, `summary`). It is `null` when the quality
engine did not run.

---

## File Conventions

| Artifact      | Location                                                         | Override flag                                                |
|---------------|------------------------------------------------------------------|--------------------------------------------------------------|
| SDR reports   | Current directory (default)                                      | `--output-dir PATH`                                          |
| Snapshots     | `~/.aa/orgs/<profile>/snapshots/<RSID>/<ts>.json` (per-RSID; `default` store when no profile is selected) | `--profile NAME`, `--snapshot-dir PATH` |
| Log output    | `logs/` (per-run rotating files, 10 MB / 5 backups)              | `--log-level`, `--log-format {text,json}`, `--quiet`         |
| Profiles      | `~/.aa/orgs/<name>/`                                             | `--profile NAME`, `AA_PROFILE` env                           |

Log levels: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. Log formats: `text` (default), `json` (NDJSON for Splunk/ELK/Datadog).

---

## Agent Integration

### `--agent-mode` Preset

`--agent-mode` is a convenience preset that defaults the following options when the user did not pass them explicitly:

```
--format json --output - --log-format json
```

Explicit user choices always win — `--agent-mode --format excel` keeps `excel`.

```bash
# Direct stdout command families:
uv run aa_auto_sdr --list-reportsuites --agent-mode
uv run aa_auto_sdr --render-from <RSID>@latest --profile prod --agent-mode
uv run aa_auto_sdr --diff <a> <b> --agent-mode
uv run aa_auto_sdr --list-metrics <RSID> --agent-mode

# Single / batch SDR keep --output-dir semantics; the preset still applies --log-format json
uv run aa_auto_sdr <RSID> --agent-mode --output-dir /reports
```

Config preflight before running unattended:

```bash
uv run aa_auto_sdr --validate-config                     # shape-only, no API call
uv run aa_auto_sdr --config-status                       # full credential resolution chain
```

### Command-Family Applicability

| Command Family            | `--agent-mode` | Notes |
|---------------------------|----------------|-------|
| Single SDR                | Limited        | Preset applies for `--log-format json`; `--output -` is suppressed (no stdout-capable format); artifacts are written under `--output-dir DIR` (default cwd). **`--output PATH` is silently ignored for SDR generation** — only `--output-dir DIR` controls the artifact destination. To override the destination under agent-mode, pass `--output-dir /path/to/dir`. |
| Batch SDR                 | Limited        | Same as Single SDR — `--output-dir DIR` controls destination, `--output PATH` ignored. One artifact set per RSID. |
| Offline render (`--render-from`) | ✅       | `--agent-mode` streams the rebuilt SDR JSON on stdout (`--format json --output -`). An explicit non-JSON `--format` writes files under `--output-dir DIR` instead. Never authenticates. |
| Discovery / Inspection    | ✅              | JSON or CSV on stdout; prefer exact RSIDs for unattended inspection. |
| Diff Family               | ✅              | JSON on stdout for `--diff` (the only stdout-capable diff format under the agent contract). PR-comment markdown (`--format pr-comment`) also writes to stdout when `--output PATH` is omitted — the agent-mode preset's implicit `--output -` does not suppress this, since `output=None` and `output="-"` follow the same stdout-write code path in the diff command. Agents using `--format pr-comment` should pipe to a file, pass an explicit `--output PATH`, or use `$GITHUB_STEP_SUMMARY` (auto-append on CI). |
| Stats                     | ✅              | JSON on stdout (`--format json`). |
| Validation / Preflight    | Partial        | `--config-status`, `--show-config` and `--profile-test` print JSON on stdout only when `--format json` is on the command line. The `--agent-mode` preset alone leaves their text output as it is. `--validate-config` is exit-code driven. Notices and warnings about the credential lookup are single lines on stderr that start with `notice:` or `warning:`. They never change the exit code. |
| Fast-Path Flags           | Partial        | <!-- check: fast-path-flags -->`--version`, `--exit-codes`, `--explain-exit-code`, `--completion {bash,zsh,fish}`, and `--notion-print-database-schema` work with the full parser in supported argument orders. Exact standalone forms use the lightweight fast path. `--version` and `--help`, when first on argv, take that fast path even if extra arguments follow; other diagnostic flags with extra arguments use normal parsing and validation. The agent-mode preset does not change their output contract. |
| Snapshots (list / prune)  | Partial        | `--profile <name> --list-snapshots --format json` emits JSON to stdout (no `--output` flag is needed). Standalone lifecycle commands require `--profile` or `--snapshot-dir`. `--prune-snapshots` requires `--yes` for non-tty stdin (or `--dry-run`); refuses with `USAGE` (2) otherwise. |

### Exact-ID Guidance

Prefer exact RSIDs over names for unattended automation. Name resolution costs an extra API call and is subject to ambiguity (multi-name match emits a user-facing line). Use `--list-reportsuites --format json --output -` to resolve names to RSIDs in a preflight step.

### Preflight Pattern

```bash
# 1. Validate config (no API call, fast)
uv run aa_auto_sdr --validate-config

# 2. Resolve names to exact RSIDs
RSIDS=$(uv run aa_auto_sdr --list-reportsuites --agent-mode | jq -r '.[].rsid')

# 3. Run the actual command with exact IDs
uv run aa_auto_sdr $RSIDS --agent-mode --output-dir /reports
```

---

## Releasing

Releasing starts only when a person asks for it; agent-mode and unattended runs never publish. The tool is read-only against Adobe Analytics, and cutting a release is the one workflow that writes outside the repo (it uploads to PyPI). See [`RELEASING.md`](RELEASING.md) for the runbook. The steps are:

1. Open a PR with the version bump in `src/aa_auto_sdr/core/version.py` and `tests/test_version.py`, and a `CHANGELOG.md` section.
2. Merge it with a squash merge. `main` is protected. RELEASING.md has the command.
3. Optional dry run with "Run workflow" on the `release` workflow. It uploads nothing.
4. Get the owner's go for the merge commit. Then make a signed, annotated tag on it with `git tag -s vX.Y.Z <merge commit> -m "Release vX.Y.Z"` and push it with `git push origin vX.Y.Z`. This publishes the release.
5. Watch the release workflow run. There is no approval step.
6. Check PyPI and the GitHub Release.

The tag push starts [`.github/workflows/release.yml`](.github/workflows/release.yml). It builds and tests the package, checks that the tag matches the version, that the tagged commit is on `main`, and that the tag is a signed, annotated tag whose signature GitHub shows as verified, uploads it to PyPI over OIDC with no token, creates the GitHub Release, and then checks that PyPI and the release hold the built files. The `pypi` environment has no required reviewer, so the tag push is the step that publishes, and a PyPI version can never be reused. An agent may carry out every step, including the tag push, but only when a person asks it to publish that version.

## See Also

- [`RELEASING.md`](RELEASING.md) — how to cut a release and publish to PyPI (started by a person)
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) — credential resolution chain, profile layout, scopes
- [`README.md`](README.md) — human-facing CLI tour
- [`docs/LOGGING_STYLE.md`](docs/LOGGING_STYLE.md) — structured-fields vocabulary used by `--log-format json`
- [`CLAUDE.md`](CLAUDE.md) — design constraints (read-only, API 2.0 only, no shared core with `cja_auto_sdr`)
- `--exit-codes` / `--explain-exit-code CODE` — runtime exit-code lookup
