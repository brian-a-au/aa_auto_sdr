# CLI Reference

Every flag and what it does. For onboarding, see [`QUICKSTART.md`](QUICKSTART.md). For the agent-mode contract see [`AGENTS.md`](../AGENTS.md). The full source of truth for exit codes is `src/aa_auto_sdr/core/exit_codes.py` (consumed by `aa_auto_sdr --exit-codes`).

## Quick navigation

- [Common options](#common-options) — global flags
- [Exit codes](#exit-codes) — table + lookup commands
- [Generation](#generation) — single, auto-batch, `--batch`, modifiers
- [Offline render](#offline-render) — `--render-from` rebuilds reports from saved JSON or snapshots
- [Discovery and inspection](#discovery-and-inspection) — list / describe / stats / interactive
- [Snapshot](#snapshot) — capture, auto-snapshot, prune, list
- [Git-versioned snapshots](#git-versioned-snapshots) — commit / push the snapshot trail
- [Diff](#diff) — snapshot comparison, modifiers, polish
- [Trending and drift](#trending-and-drift)
- [Watch and scheduled](#watch-and-scheduled)
- [Quality severity engine](#quality-severity-engine)
- [Inventory and stats](#inventory-and-stats)
- [Batch tuning](#batch-tuning) — workers, sampling
- [Validation cache](#validation-cache)
- [Resilience](#resilience) — retries
- [Profile and config](#profile-and-config)
- [Logging and observability](#logging-and-observability)
- [Notion integration](#notion-integration)
- [Machine-readable errors](#machine-readable-errors)
- [Fast-path actions](#fast-path-actions)

## Common options

| Flag | Applies to | Behavior |
|----|----|----|
| `--format FMT` | generate, discovery/inspection, diff, stats, inventory, snapshot listing, trending, watch, profile list | Each command has its own allowlist: generation formats and aliases (including `ossie`, the two-file [Apache Ossie output](OUTPUT_FORMATS.md#apache-ossie-format), which is in no alias); json/csv for list/inspect; console/json/markdown/pr-comment for diff; table/json for stats, snapshots, and profile list; table/json/csv for inventory; console/json/markdown for trending; json/notion for watch. |
| `--output PATH \| -` | list/inspect, diff, trending, single-SDR JSON pipe | File paths are used by list/inspect, diff, and trending. For single-SDR JSON stdout, use `--output -`; generation files go under `--output-dir` (default: cwd), and `--output PATH` does not choose their destination. |
| `--output-dir DIR` | generate, batch, `--render-from` | Output directory for SDR file(s). Default: cwd. |
| `--filter STR` | list/inspect | Case-insensitive substring on `name`. |
| `--exclude STR` | list/inspect | Case-insensitive substring exclusion on `name`. |
| `--sort FIELD` | list/inspect | Sort by allowlisted field per command. |
| `--limit N` | list/inspect | Cap output to N records. |
| `--config PATH` | all (when needed) | Read the credential from this JSON file (`org_id`, `client_id`, `secret`, `scopes`). It beats `AA_PROFILE`, the environment variables, `.env` and `config.json`. Giving it together with `--profile` is an error (exit 2). |
| `--profile NAME` | all (when needed) | Use named profile for credentials. Also selects the snapshot store for `--snapshot` and `<rsid>@<spec>` diff tokens (both fall back to the `default` store without it); standalone `--list-snapshots` / `--prune-snapshots` require it or `--snapshot-dir`. |
| `--yes` / `-y` | destructive actions | Skip confirmation prompts. Non-tty stdin refuses to prompt and aborts safely without `--yes`. |

## Exit codes

Source of truth: `src/aa_auto_sdr/core/exit_codes.py`. Run `aa_auto_sdr --exit-codes` for the one-line table or `aa_auto_sdr --explain-exit-code CODE` for full remediation.

<!-- check: exit-codes -->

| Code | Meaning |
|----|----|
| 0 | Success |
| 1 | Generic error |
| 2 | Argument / usage error (argparse) |
| 3 | Diff `--warn-threshold` exceeded (diff itself ran successfully) |
| 10 | Bad config or missing credentials |
| 11 | Adobe OAuth Server-to-Server failure |
| 12 | Adobe Analytics API request failed |
| 13 | Report suite or other resource not found |
| 14 | `--batch` partial success — some ok, some failed |
| 15 | Output writer failure |
| 16 | Snapshot resolve / schema / git failure |
| 17 | Quality gate breached: `--fail-on-quality` threshold exceeded |

### The company check and exit codes 11 and 12

Every command that talks to Adobe signs in and then asks Adobe Analytics which companies the credential sees. The tool reads the HTTP status of that answer:

- HTTP 401 or 403, or an answer with no company, exits 11. The message is "Sign-in worked, but this credential sees no Analytics company. In the Adobe Admin Console, add the credential's technical account to an Analytics product profile."
- HTTP 429 or a 5xx that is still there after the retries, another 4xx, or an answer that the tool cannot read exits 12. The message starts with `api error:` and names the HTTP status, or says that the tool could not read the answer. The tool retries a 429 or a 5xx as `--max-retries` says.
- No answer, e.g., a failed connection, exits 12, like any other network failure.

A single report run that writes its SDR JSON to stdout (`--output -`) prints the JSON error envelope on stderr in place of the `auth error:` or `api error:` line. The `type` in the envelope is `NoCompanyAccessError`, `ProductCheckFailedError` or `ApiError`. `--profile-test` reports the same answers with the codes `no_product_access`, `product_check_failed` and `unreachable`.

## Generation

### `aa_auto_sdr <RSID-or-name>`

Generate one SDR for a report suite. Positional argument accepts an RSID exact-match or a report-suite name (case-insensitive exact match). When a name matches multiple suites, an SDR is produced for each.

```bash
uv run aa_auto_sdr dgeo1xxpnwcidadobestore
uv run aa_auto_sdr "Adobe Store" --format json --output-dir /tmp/sdr
```

Default format: Excel. Output filename keys off the canonical RSID.

Exit codes: `0`, `10`, `11`, `12`, `13`, `15`, `17` (when `--fail-on-quality` is set).

An identifier that starts with two hyphens (`--`) exits with code 2 before any sign-in. This usually means a flag and its value were quoted as one argument, such as `"--completion bash"`. Pass them as two arguments instead. The same check applies to every report-suite identifier: positional identifiers for any command, `--batch` values, and the values of `--describe-reportsuite` and the `--list-*` inspection commands. An identifier that starts with one hyphen is still accepted.

### `aa_auto_sdr <RSID...> [<NAME>...]` — auto-batch

Pass two or more identifiers and the tool automatically routes to batch mode — no `--batch` flag needed. **RSIDs and names may be mixed freely** in a single invocation; per-RSID name resolution happens inside the batch loop.

```bash
uv run aa_auto_sdr rs1 rs2 rs3 --output-dir /tmp/sdr
uv run aa_auto_sdr dgeo1xxpnwcidadobestore "Adobe Store" demo.prod --format json
uv run aa_auto_sdr rs1 "Adobe Store" --profile prod --auto-snapshot --auto-prune --keep-last 5
```

`--output -` is rejected when more than one identifier is given (multi-SDR cannot share one stream → exit 15). Same continue-on-error semantics, summary banner, and partial-success exit code as explicit `--batch`.

### `aa_auto_sdr --batch RSID1 RSID2 ...`

Explicit batch form. Equivalent to auto-batch above. Sequential by default; with `--workers N` (see [Batch tuning](#batch-tuning)) workers run in parallel. Continue-on-error: a per-RSID failure does not stop the rest. After the run, a CJA-style summary banner prints counts, success rate, total bytes/duration, and per-RSID ✓/✗ rows.

```bash
uv run aa_auto_sdr --batch RS1 RS2 RS3 --format json --output-dir /tmp/sdr
```

Mutually exclusive with positional RSIDs. `--output -` is rejected.

Exit codes: `0`, `14` (partial), `17` (quality gate, if `--fail-on-quality` is set), or the last failure's exit code if all failed.

### Generation modifiers

| Flag | Behavior |
|---|---|
| `--metrics-only` / `--dimensions-only` (mutex) | Slim the SDR by skipping API calls for excluded component types. With `--snapshot` / `--auto-snapshot` the snapshot records its scope (`aa-sdr-snapshot/v5`), and diffs suppress the excluded families as "not collected" rather than reporting removals. |
| `--dry-run` | Resolve credentials, authenticate, resolve RSID/name → canonical RSIDs, then print what would be written without doing the heavy component fetch or any file writes. Cannot be combined with `--output -` (exit 2). |
| `--open` | After successful generation, open the first output file (single) or output dir (batch) in the OS default app. Best-effort; silently skips on headless. |

```bash
aa_auto_sdr <RSID> --metrics-only --format json --output-dir /tmp/metrics-only
aa_auto_sdr <RSID> --dry-run --auto-snapshot --profile prod
```

### `--template PATH`

> **Workflow guide:** [`docs/TEMPLATE_WORKFLOW.md`](TEMPLATE_WORKFLOW.md) — first-run + batch + troubleshooting walkthroughs, coverage map, log-signals reference.

Path to an existing `.xlsx` template. When set, every resolved `excel` format slot is swapped to `excel-template` (the template-fill writer). Adobe's official `aa_en_BRD_SDR_template.xlsx` is the canonical target; any `.xlsx` with the same anchor layout (sheet names, `B4` section titles, `ID` header markers in rows 5–10) also works.

The fill writer is non-destructive: it matches existing skeleton rows by id and overwrites in-place, leaves non-matching skeleton rows untouched, and appends API-only ids past `max_row` (with a `template_overflow` WARNING).

USAGE (2) if the path is missing, a directory, or non-`.xlsx`. USAGE (2) if combined with `--diff` / `--watch` / a `--list-*` action / `--trending-window` / `--compare-with-prev` / `--inventory-summary` / `--describe-reportsuite`. USAGE (2) if `--format` resolves to a set without `excel` / `excel-template`. USAGE (2) for `--format excel-template` without `--template` on a single report suite, `--batch` or `--render-from`.

### `--template-organization NAME`

Organization string written to `Glossary!C2` — the source-of-truth cell every other sheet's `C2` formula reads. Defaults to the report suite name. Requires `--template`.

## Offline render

### `aa_auto_sdr --render-from TOKEN`

Rebuilds the SDR document from a saved capture and runs the normal writers. There is no authentication, no client, and no Adobe Analytics call, so it works without credentials. Use it to re-render an old capture in another format, fill a template from a snapshot, or regenerate reports after a writer change.

`TOKEN` is one of:

- an SDR JSON file (the `--format json` output);
- any snapshot token `--diff` accepts: a snapshot file path, `<RSID>@<ts>`, `<RSID>@latest`, `<RSID>@previous`, or `git:<ref>:<path>` (see [`SNAPSHOT_DIFF.md`](SNAPSHOT_DIFF.md) for the token forms). `<RSID>@...` tokens need `--profile` or `--snapshot-dir`.

Only an existing file path can be SDR JSON. `git:<ref>:<path>` and `<RSID>@...` tokens must point to a snapshot envelope; SDR JSON read through them fails as a snapshot error (exit 16). A git ref or path that starts with `-` is rejected before git runs.

The report-suite rsid in the input names the output files, so it must be a plain file-name token: no `/` or `\`, no `..`, no control character, none of `<>:"|?*`, and no leading `.`. In a snapshot envelope the top-level `rsid` must also match `components.report_suite.rsid`. Inputs that break either rule are rejected and nothing is written.

The output keeps the capture's own `captured_at`, `tool_version`, capture scope, fetch status, and quality block. A snapshot or SDR JSON that does not record scope (older files) keeps scope unknown: coverage rows say "Scope unknown", never "Collected — no components". The render step is recorded separately: JSON output gains `rendered_at` and `rendered_by_tool_version`, and the other formats add a "Rendered at … from a capture taken at …" line plus two summary rows. Normal generation output never carries these.

Accepted with it: `--format` (any generation format or alias; default `excel`), `--output-dir`, `--output -` (JSON only), `--template` / `--template-organization`, `--profile`, `--snapshot-dir`, `--agent-mode`, and the logging flags (`--quiet`, `--log-level`, `--log-format`, `--color-theme`). Under `--agent-mode` the JSON document goes to stdout; a non-JSON `--format` writes files under `--output-dir`.

Rejected with USAGE (2):

- Positional RSIDs and every other top-level action (`--batch`, `--diff`, `--watch`, `--list-*`, `--describe-reportsuite`, `--stats`, `--inventory-summary`, `--trending-window`, `--compare-with-prev`, `--interactive`, snapshot lifecycle, profile and config actions, fast-path actions).
- Flags that need a fresh capture: `--snapshot`, `--auto-snapshot`, `--auto-prune`, `--keep-last`, `--keep-since`, `--git-commit` / `--git-push` / `--git-message`, `--metrics-only`, `--dimensions-only`, `--dry-run`, `--audit-naming`, `--flag-stale`, `--quality-report`, `--quality-policy`, `--fail-on-quality`, `--name-match`, and the retry, cache, batch, and sampling flags.
- Flags for other modes: list filters (`--filter`, `--exclude`, `--sort`, `--limit`), diff modifiers, `--interval`, `--watch-threshold`, `--open`, `--show-timings`, `--run-summary-json`, `--profile-overwrite`, `--yes`, and every Notion flag.
- `--format notion`. Publish a saved capture to Notion with `--push-to-notion <JSON_FILE>` instead.

Exit codes:

| Code | When |
|---|---|
| `0` | Reports written (or JSON streamed to stdout). |
| `1` | The input file is neither a valid snapshot envelope nor valid SDR JSON: unknown shape, a row without a string `id`, duplicate ids in one family, a missing required field, a field of the wrong type, or an unsafe report-suite rsid. `--push-to-notion` exits 1 for the same kind of bad input. |
| `2` | A flag conflict listed above, or a bad `--template`. |
| `15` | Unknown `--format`, a non-JSON format with `--output -`, or a write failure. |
| `16` | The token cannot be resolved or read (missing file, directory, invalid JSON, `<RSID>@...` without `--profile` / `--snapshot-dir`, git failure), or a snapshot envelope is unsupported or malformed (including the row problems listed for `1`, and an envelope `rsid` that does not match `components.report_suite.rsid`). |

With `--output -` (or `--agent-mode`), errors go to stderr as the JSON error envelope and stdout stays empty.

```bash
# Re-render a saved JSON SDR as Markdown
aa_auto_sdr --render-from ./reports/demo.prod.json --format markdown --output-dir ./reports

# Write the Apache Ossie model and portability report from a saved capture
aa_auto_sdr --render-from ./reports/demo.prod.json --format ossie --output-dir ./reports

# Every local format from the latest snapshot in a profile's store
aa_auto_sdr --render-from demo.prod@latest --profile prod --format all --output-dir ./reports

# Fill Adobe's template from a snapshot committed to git
aa_auto_sdr --render-from git:main:snapshots/demo.prod/2026-05-01T00-00-00+00-00.json \
  --template ./aa_en_BRD_SDR_template.xlsx --output-dir ./reports

# Stream the rebuilt JSON document
aa_auto_sdr --render-from demo.prod@previous --snapshot-dir ./snapshots --format json --output - | jq .collected_components
```

## Discovery and inspection

### `aa_auto_sdr --list-reportsuites` / `--list-virtual-reportsuites`

List every (virtual) report suite visible to the org's credentials. Both accept `--filter STR`, `--exclude STR`, `--sort FIELD`, `--limit N`, `--format json|csv` (default: fixed-width table to stdout), `--output PATH|-`.

### `aa_auto_sdr --describe-reportsuite <RSID-or-name>`

Print metadata + per-component counts (no full SDR built).

### `aa_auto_sdr --list-{metrics,dimensions,segments,calculated-metrics,classification-datasets} <RSID>`

Lists one component type for one RS. Same options as discovery.

```bash
uv run aa_auto_sdr --list-metrics demo.prod --filter page --sort name --limit 10
```

### `aa_auto_sdr --stats [<RSID>...]`

Quick component counts per RSID — no full SDR build, no metadata. Lighter than `--describe-reportsuite`. With no positional args, lists every visible report suite.

- `--format table` (default): `RSID  NAME  DIM  MET  SEG  CALC  VRS  CLS`
- `--format json`: `[{"rsid", "name", "counts": {...}}, ...]`

### When a fetch fails

Adobe sometimes does not return the virtual report suites or the classification datasets. The commands then still exit 0, and show that the result may be incomplete:

- **`--stats`, `--describe-reportsuite` and `--inventory-summary`, table:** the count has a `*`, and a line below the table names the report suite and the component.
- **The same commands, JSON:** the record of the report suite has a [`fetch_status`](../AGENTS.md#fetch_status-field-on-inspectstats-json-output) field.
- **`--describe-reportsuite` and `--inventory-summary`, CSV:** the output does not show the problem. Use JSON when a script has to know.
- **`--list-classification-datasets`:** a warning goes to stderr.

```text
RSID                      NAME                              DIM    MET    SEG   CALC    VRS    CLS
demo.prod                 Demo Production                   331    122     45     12    0 *      5

* demo.prod virtual_report_suites: fetch degraded
* (counts marked with * may be inaccurate; see logs/SDR_*.log)
```

### `aa_auto_sdr --interactive`

Print a numbered menu of visible report suites and the selection prompt to stderr, read the selection (an index or `all`) from stdin, and print only the chosen RSID(s) to stdout. Designed for shell composition:

```bash
RSIDS=$(aa_auto_sdr --interactive --profile prod) && aa_auto_sdr $RSIDS --auto-snapshot
```

Exit 130 on Ctrl-C. Exit 2 (USAGE) on out-of-range index.

## Snapshot

For deeper coverage of snapshot semantics, file format, retention, and the diff resolver see [`SNAPSHOT_DIFF.md`](SNAPSHOT_DIFF.md).

### `<RSID> --snapshot --profile <name>`

Persist the built SDR to `~/.aa/orgs/<profile>/snapshots/<RSID>/<ISO-timestamp>.json` alongside the format outputs. Profile-scoped, but `--profile` is not required: without `--profile` or `--snapshot-dir` the snapshot lands in the `~/.aa/orgs/default/snapshots/` store. Works on `<RSID>` and `--batch`.

`--snapshot --output -` works — the snapshot is an out-of-band side effect.

### `<RSID> --auto-snapshot --profile <name>`

Like `--snapshot` but designed to be set as a default for every run. Combines with `--snapshot` to a single save (no double-write). Profile-scoped like `--snapshot` — without `--profile` or `--snapshot-dir` it uses the `default` store.

### `<RSID> --auto-prune --keep-last N | --keep-since DURATION`

After auto-saving, apply a retention policy and delete older snapshots per RSID. Requires exactly one of `--keep-last` or `--keep-since`; it prunes the same store the run snapshots to (profile store, or the `default` fallback). Silent no-op if `--auto-snapshot` (or `--snapshot`) isn't also set. The policy is checked before sign-in: with no keep rule, or with a bad value, the run exits 10 before it fetches anything or writes any file. This check is skipped under `--dry-run`, because a dry run never prunes.

- `--keep-last N` — keep the N most recent snapshots **per RSID**. The newest full capture (all component families collected) is always kept, even when older than the N most recent, so watch and `--compare-with-prev` still have a covering baseline.
- `--keep-since DURATION` — keep snapshots newer than DURATION (`Nh|Nd|Nw`). Bad format → exit 10. The newest full capture is kept here too.

```bash
uv run aa_auto_sdr <RSID> --profile prod --auto-snapshot --auto-prune --keep-last 5
uv run aa_auto_sdr --batch RS1 RS2 --profile prod --auto-snapshot --auto-prune --keep-since 30d
```

### `aa_auto_sdr --list-snapshots [<RSID>] (--profile <name> | --snapshot-dir <path>)`

List snapshots in the active snapshot dir (`--snapshot-dir` if set, otherwise the profile's snapshot dir). Optional positional `<RSID>` narrows to one suite.

- `--format table` (default): fixed-width columns `RSID`, `CAPTURED_AT`, `PATH`.
- `--format json`: `[{"rsid", "captured_at", "path"}, ...]`. `captured_at` is canonical ISO-8601 (with colons).

### `aa_auto_sdr --prune-snapshots [<RSID>] --keep-last N | --keep-since DURATION (--profile <name> | --snapshot-dir <path>)`

Apply the retention policy and delete snapshots that fail the keep test. Per-RSID. `--dry-run` previews deletions without unlinking.

```bash
uv run aa_auto_sdr --prune-snapshots --profile prod --keep-last 10 --dry-run
uv run aa_auto_sdr --prune-snapshots RS1 --profile prod --keep-since 90d
```

On non-interactive stdin without `--yes` the command refuses with exit code 2. At a terminal, answering no at the prompt also exits 2. In both cases nothing is deleted and the refusal message goes to stderr.

## Git-versioned snapshots

Commit the snapshot directory to git for a versioned, tamper-evident audit trail. These compose with `--snapshot` / `--auto-snapshot` (and the watch loop) — each saved snapshot becomes a commit.

| Flag | Behavior |
|----|----|
| `--git-commit` | After saving a snapshot, commit it to the snapshot directory's git repo. Auto-initializes the directory as a git repo on first use. |
| `--git-message TEXT` | Override the auto-generated commit message. Requires `--git-commit`. |
| `--git-push` | Push after a successful commit. Requires `--git-commit`. |

```bash
uv run aa_auto_sdr <RSID> --auto-snapshot --git-commit --profile prod
uv run aa_auto_sdr <RSID> --watch --interval 1h --git-commit --git-push --profile prod
```

Git timeouts and filesystem failures are reported through the same result path as nonzero Git exits. Single generation returns `SNAPSHOT` for a Git failure. With `--output -`, the SDR JSON goes to stdout first and the commit runs after it; a Git failure there also returns `SNAPSHOT` and writes one JSON error envelope to stderr. A batch whose SDRs succeed but whose Git operations fail returns `PARTIAL_SUCCESS` (see `--exit-codes` for numeric values). Under `--watch`, the snapshot event emits before the Git `error` event and the loop continues. A confirmed commit retains any known SHA if a later operation fails.

Snapshot commits include only the selected report suite directory; unrelated staged and unstaged files remain intact. Repository-probe failures do not trigger initialization.

## Diff

### `aa_auto_sdr --diff <a> <b>`

Compute a structured diff between two snapshot envelopes. Each token is one of:

| Token form | Example | Resolution |
|----|----|----|
| File path | `./snap-a.json` | Read JSON, validate schema, compare. |
| `<rsid>@<timestamp>` | `demo.prod@2026-04-26T17-29-01+00-00` | Look in the active snapshot dir under `<rsid>/`. |
| `<rsid>@latest` | `demo.prod@latest` | Most-recent file in that dir. |
| `<rsid>@previous` | `demo.prod@previous` | Second-most-recent file. |
| `git:<ref>:<path>` | `git:HEAD~1:snapshots/x.json` | `git show <ref>:<path>` from cwd. |

Profile-form tokens (`<rsid>@<spec>`) resolve against the active snapshot dir: `--snapshot-dir` if set, else `~/.aa/orgs/<profile>/snapshots/` when `--profile` is set, else the `~/.aa/orgs/default/snapshots/` fallback (so `--profile` is not strictly required).

`--format console|json|markdown|pr-comment` (default `console`). `--output -` for json/markdown/pr-comment pipes; rejected for console (use `--format json|markdown` for pipes).

```bash
uv run aa_auto_sdr --diff demo.prod@previous demo.prod@latest --profile prod
uv run aa_auto_sdr --diff a.json b.json --format json --output -
uv run aa_auto_sdr --diff git:HEAD~1:snap.json git:HEAD:snap.json
```

Exit codes: `0`, `3` (`--warn-threshold` exceeded), `15` (bad format/output combo), `16` (snapshot resolve / schema / git failure).

### Diff modifiers

| Flag | Behavior |
|---|---|
| `--side-by-side` | Render modified-component fields with before/after columns (console). Markdown's existing layout already includes Before/After columns. |
| `--summary` | Collapse output to per-component-type counts; suppress per-item / per-field detail. |
| `--ignore-fields description,tags` | Comma-separated field names to skip during compare. Match is exact at every nesting level. Filtering happens in the comparator, so the resulting `DiffReport` is clean for piped JSON consumers. |
| `--extended-fields` | Include extended fields (description, tags, category, etc.) in comparison. Off by default. |
| `--quiet-diff` | Suppress unchanged trailers; show only changed sections. |
| `--diff-labels A=… B=…` | Override "Source" / "Target" labels in renderer output. |
| `--reverse-diff` | Swap a and b before compare. |
| `--warn-threshold N` | Exit 3 (`WARN`) if total component changes ≥ N. Report-suite setting changes are always shown but do not count. Diff itself still runs. N must be 0 or more. |
| `--changes-only` | In rendered output, drop component types with no changes. |
| `--show-only TYPES` | Restrict diff output to listed types (CSV: `metrics,dimensions`). |
| `--max-issues N` | Cap each component's added/removed/modified to N items in render. N must be 0 or more. |
| `--color-theme {default,accessible}` | Diff color palette. |

```bash
aa_auto_sdr --diff RS1@previous RS1@latest --profile prod --summary
aa_auto_sdr --diff RS1@previous RS1@latest --profile prod --format pr-comment | pbcopy
aa_auto_sdr --diff a.json b.json --ignore-fields description,tags --warn-threshold 10
aa_auto_sdr --diff a.json b.json --show-only metrics --max-issues 20
```

**`$GITHUB_STEP_SUMMARY`:** when the env var is set (GitHub Actions does this automatically per job), every `--diff` invocation also appends a markdown render to that file. No flag needed; uses the full unfiltered report.

## Trending and drift

For deeper coverage see [`SNAPSHOT_DIFF.md`](SNAPSHOT_DIFF.md).

| Flag | Behavior |
|----|----|
| `--trending-window DURATION` | Rollup across snapshots in a profile-scoped window (`Nh\|Nd\|Nw`). Reads existing snapshots; no API contact. A snapshot in the window that cannot be read or does not validate exits SNAPSHOT (16) and names the file on stderr. |
| `--compare-with-prev` | Diff the latest snapshot against its baseline, scoped by `--profile` or `--snapshot-dir`. The baseline is the newest earlier snapshot whose scope covers the latest one, so filtered snapshots in between are skipped, and so are ones with a degraded fetch where the latest is healthy (listed in JSON `baseline_skipped`). Usually the same pair as `--diff <RSID>@previous <RSID>@latest`. |
| `--snapshot-dir PATH` | Override the active snapshot directory. Honored by `--snapshot`, `--auto-snapshot`, `--diff`, `--list-snapshots`, `--prune-snapshots`, `--compare-with-prev`, `--trending-window`, and `--watch`. |

```bash
aa_auto_sdr <RSID> --trending-window 30d --profile prod
aa_auto_sdr rs1 rs2 rs3 --trending-window 30d --format json --profile prod
aa_auto_sdr <RSID> --compare-with-prev --profile prod
```

For two or more RSIDs, `--compare-with-prev` emits one aggregate result, in input
order, including each suite's outcome and snapshot errors. JSON uses
`aa-compare-with-prev/v1`; see [the envelope contract](SNAPSHOT_DIFF.md#multiple-previous-comparisons).
The final exit code is the maximum per-suite code; a combined output write
failure instead returns output error `15`. Single-RSID output is unchanged.

## Watch and scheduled

```bash
aa_auto_sdr <RSID> --watch --interval 1h --profile prod
```

| Flag | Behavior |
|----|----|
| `--watch` | Foreground monitoring loop. Each cycle: fetch, snapshot, diff, emit one NDJSON event on stdout (`aa-watch-event/v1`). Event types: `baseline` / `change` / `error`. SIGINT/SIGTERM exit 0. |
| `--interval Nh\|Nd\|Nw` | Required with `--watch`. |
| `--watch-threshold N` | Minimum total component change count to emit a `change` event (default `1`; `0` emits every cycle = heartbeat). Changes below N are kept and added to those of later cycles, so slow drift is reported once it adds up to N. A report-suite setting change always emits a `change` event, whatever the threshold. |

Rejected with `--watch`: any `--format` other than `json` or `notion` (those two are allowed — `json` is the NDJSON event stream, `notion` publishes on change), plus `--quality-policy`, `--fail-on-quality`, `--quality-report` (watch runs no audit, so there is nothing to report), `--metrics-only` / `--dimensions-only` (watch captures every component family), and `--dry-run`, `--auto-prune`, `--keep-last`, `--keep-since`, `--run-summary-json` (watch does not apply them) (exit 2). `--interval` or non-default `--watch-threshold` without `--watch` are also rejected.

## Quality severity engine

Naming audits are severity-tagged and machine-readable. Three flags promote them into a CI gate.

| Flag | Behavior |
|----|----|
| `--audit-naming` | Adds a naming-pattern audit block (case-style counts, prefix groupings, recommendations) to the SDR document. |
| `--flag-stale` | Adds a stale-component block listing components matching stale-keyword / version-suffix / date-pattern regexes. |
| `--name-match {exact,insensitive,fuzzy}` | Name-resolution strategy (default `insensitive`). |
| `--quality-report {json,csv}` | Emit a machine-readable quality report alongside the SDR. Default filename `quality_report_<RSID>_<timestamp>.{json,csv}`. |
| `--quality-policy PATH` | Load a JSON policy file. Top-level keys: `fail_on_quality`, `quality_report`, `naming`, `exceptions` (see [Policy file](#policy-file)). CLI flags always win over policy values. Hyphen/underscore canonicalization; optional `quality_policy` / `quality` envelope nesting. |
| `--fail-on-quality {CRITICAL,HIGH,MEDIUM,LOW,INFO}` | Exit `17` (`QUALITY`) if any non-excepted issue at or above the threshold exists. The severity is case-insensitive (`high` works). The SDR and snapshot still emit normally. |

`--quality-report` or `--fail-on-quality` without `--audit-naming` / `--flag-stale` auto-enables both audits. A policy file with `naming` rules always turns on `--audit-naming`, whatever the other flags say. Quality flags outside SDR generation (`--stats`, the list-actions, `--inventory-summary`, `--diff`) exit `USAGE` (2). In batch, `PARTIAL_SUCCESS` (14) outranks `QUALITY` (17).

The policy-file keys `max_issues` and `allow_partial` are not supported (the loader rejects them with `ConfigError`); the unrelated CLI flag `--max-issues` for `--diff` rendering still exists. `--quality-report` cannot be combined with generation's `--output -` JSON pipe (exit 15); use file output so both artifacts have destinations.

### Rule IDs

Every finding carries a stable `rule_id`, a sorted `component_ids` list, and an `occurrences` count, next to the existing `severity`, `category`, `type`, `item_id`, `item_name`, `issue`, and `details` keys.

<!-- check: rule-ids -->

| Rule ID | Finding `type` | Default severity | Flags |
|----|----|----|----|
| `dq.stale_keyword.v1` | `stale_keyword` | MEDIUM (test, old, deprecated, legacy, obsolete, unused) or LOW (temp, backup, copy, archive) | `--flag-stale` |
| `dq.version_suffix.v1` | `version_suffix` | LOW | `--flag-stale` |
| `dq.date_pattern.v1` | `date_pattern` | LOW | `--flag-stale` |
| `dq.naming_case_inconsistency.v1` | `case_inconsistency` | LOW | `--audit-naming` |
| `dq.naming_convention.v1` | `naming_convention` | LOW | `--audit-naming` plus a policy `naming` rule |

`dq.custom.unknown` is the fallback for a finding with no catalogued rule. The trailing `vN` changes only when a rule's meaning changes (what it flags or why). Wording and severity changes keep the same ID, so exceptions and filters keyed on a rule ID keep working.

`occurrences` counts affected components. For `case_inconsistency`, the issue text names the majority style and every minority style with its count, `component_ids` lists every audited component whose style differs from the majority, and `occurrences` counts those components across all audited types (it can exceed the length of `component_ids` when two types share an ID). Per-component findings list one ID and have `occurrences` 1.

JSON output and `--quality-report` keep the full `component_ids` list. Excel, CSV, Markdown, and HTML show at most 50 IDs per finding, followed by `… (+N more)`.

### Policy file

<!-- check: json-policy -->

```json
{
  "fail_on_quality": "medium",
  "quality_report": "json",
  "naming": {
    "dimensions": {"case": "snake_case"},
    "metrics": {"case": "Title Case"},
    "calculated_metrics": {"pattern": "CM - .+"}
  },
  "exceptions": [
    {"rule_id": "dq.stale_keyword.v1", "component_id": "variables/evar12", "reason": "Kept for the 2024 migration audit."},
    {"rule_id": "dq.naming_convention.v1", "component_type": "classifications", "reason": "Names come from the vendor feed."}
  ]
}
```

- **`fail_on_quality`**: a severity, case-insensitive.
- **`naming`**: an object keyed by component type: `dimensions`, `metrics`, `segments`, `calculated_metrics`, `virtual_report_suites`, or `classifications`. Each rule sets `case`, `pattern`, or both.
  - `case` is one of `snake_case` (`page_name`), `camelCase` (`pageName`), `PascalCase` (`PageName`), `Title Case`, `kebab-case` (`page-name`), or `any` (no case check). `snake_case`, `camelCase`, `PascalCase`, and `kebab-case` accept ASCII letters and digits only, so a name with accented letters fails them.
  - `Title Case` means every space-separated word that starts with a letter starts with a capital, as in `Page Name`. After the first word, these small words may stay lowercase: a, an, and, as, at, by, for, in, of, on, or, per, the, to, vs, via, with. So `Time Spent per Visit` passes.
  - `pattern` is a Python regular expression that the whole component name must match. It runs against every name of that type, so a slow pattern (for example one with nested repeats) slows every run that uses the policy. Writing an efficient pattern is the policy author's job.
  - Each component whose name breaks its type's rule produces one `dq.naming_convention.v1` finding at LOW severity. `details.violations` lists `case`, `pattern`, or both.
  - Naming rules run only when the naming audit runs (`--audit-naming`, or the auto-enable described above). They apply to virtual report suites only when a `virtual_report_suites` rule is set.
  - A component whose metadata says `standardComponent: true` (an Adobe standard component) is skipped. When the flag is absent, the component is checked. The API rarely sets the flag on standard dimensions, so Adobe built-in names can still be flagged; add an exception for those.
- **`exceptions`**: a list. Each entry needs a `rule_id` from the table above, a non-empty `reason`, and exactly one of `component_id` (one component) or `component_type` (a whole component type, using the `naming` type names). Wildcard rule IDs are not supported.
  - A matching finding stays in the output with `excepted: true` and `exception_reason`. Human formats show it as `excepted (<reason>)`.
  - Excepted findings do not count toward `--fail-on-quality`. `summary.by_severity` and `summary.total` count non-excepted findings only; `summary.excepted` counts the excepted ones.
  - A `case_inconsistency` finding is excepted only when every component in its `component_ids` is covered by an exception for that rule.
  - An exception that covers no finding of its rule logs a `quality_exception_unmatched` WARNING, which usually points to a typo. Nothing is logged when that rule's audit did not run.

The loader is strict. Unknown keys (at the top level, in a naming rule, or in an exception), unknown component types, unknown case styles, invalid regular expressions, a missing or empty `reason`, an unknown or wildcard `rule_id`, an exception with both or neither of `component_id` / `component_type`, and duplicate exceptions all fail with exit `CONFIG` and a message naming the problem. With `--enable-cache`, the validation cache lives in memory for one run only. Its key includes a hash of the naming rules and exceptions, so audits cached earlier in a run are never reused under different rules.

## Inventory and stats

| Flag | Behavior |
|----|----|
| `--stats [<RSID>...]` | Quick component counts per RSID. With no positional args, lists every visible report suite. See [Discovery and inspection](#discovery-and-inspection) for full description. |
| `--inventory-summary` | Cross-RSID aggregate rollup of component counts (totals, min, max, avg per component type) plus a per-RSID detail block. The `json` output also carries a top-level `report_suites_count`. Mutex with other actions. Format allowlist: `table`, `json`, `csv`. |

```bash
aa_auto_sdr --inventory-summary
aa_auto_sdr rs1 rs2 rs3 --inventory-summary --format csv
aa_auto_sdr --inventory-summary --format json
```

## Batch tuning

Batch, stats, and inventory runs share a successful organization-wide VRS
fetch within the invocation, including a healthy empty response. So does one
name that matches several report suites. `--watch` shares one fetch between the
report suites of a cycle, and fetches again in the next cycle. Concurrent
batch workers join one in-flight fetch. Failed loads are not retained for later
calls; existing retry and degraded-fetch reporting still apply. Sharing is
scoped to the invocation and its client/company, requires no cache flag, and
does not persist across runs or watch cycles.

| Flag | Behavior |
|----|----|
| `--workers N` | Parallel batch workers (1..16, default `1`). Implemented via `ThreadPoolExecutor`. JSON log records on parallel runs include `worker_id`. |
| `--fail-fast` | Stop the batch at the first failure (opt-out of continue-on-error default). Covers both identifier resolution and generation: the first identifier that fails to resolve, or the first RSID that fails to generate, stops the batch. Sequential runs stop submitting; parallel runs cancel pending workers. Identifiers after the failure are recorded as cancelled failures. Without `--fail-fast`, every unresolvable identifier is reported in one run. |
| `--sample N` | Subset N RSIDs before dispatch in an explicit `--batch` or auto-batch (two or more positional identifiers). `N >= len(batch)` is a no-op. A single-RSID run is rejected. |
| `--sample-seed N` | Integer RNG seed for `--sample` (default non-deterministic); requires `--sample`. |
| `--sample-stratified` | Group RSIDs by code prefix (split on first `.` / `_` / `-`) and sample proportionally per group; requires `--sample`. |

When sampling actually applies, the summary banner prints `Sampled X of Y RSIDs (strategy=random[, seed=N])` and the run emits a `batch_sampled` INFO log record.

## Validation cache

| Flag | Behavior |
|----|----|
| `--enable-cache` | Turn on the validation cache, which the quality severity engine uses. The cache lasts for one run. Each report suite is audited once in a run, so the cache normally gets no hits and does not make a run faster. |
| `--clear-cache` | Clear cache state at run start. |
| `--cache-ttl SECS` | Cache entry TTL (default `3600`). |
| `--cache-size N` | LRU max entries (default `1000`). |

DEBUG log records emit `cache_event=hit|miss|evict|expire`. Cache keys include the severity-table version so mapping changes invalidate.

## Resilience

For per-RSID API stability under flaky orgs or noisy CI:

| Flag | Behavior |
|----|----|
| `--max-retries N` | Retry attempts on transient SDK failures (429 / 5xx, connection timeout). Default `3`. |
| `--retry-base-delay SECS` | Initial exponential-backoff delay (default `0.5`). |
| `--retry-max-delay SECS` | Cap between retries (default `10.0`, at most `86400`). |

Retries fire only on transient failures; permanent errors (auth, validation, unknown RSID) surface immediately. When the report suite list or the virtual report suite list spans more than one page of 1,000 rows and a later page comes back as an error, the whole listing is retried; see "VRS Fetch Degradation" in [`AGENTS.md`](../AGENTS.md) for what happens when it keeps failing. See "Note on stall budget" in [`AGENTS.md`](../AGENTS.md) for the worst-case request-count math.

## Profile and config

### Profile management

| Command | Purpose |
|---|---|
| `aa_auto_sdr --profile-add <name>` | Interactive prompt; writes `~/.aa/orgs/<name>/config.json` with mode 0600, in a folder created with mode 0700. Exit 10 if the name breaks the profile name rule (letters, digits, dots, underscores and hyphens, starting with a letter or a digit, 64 characters or fewer), or if an answer is empty. Exit 10 before the first question if a folder already exists under a name that breaks the rule. Exit 130 on Ctrl+C. In these cases nothing is written. |
| `aa_auto_sdr --profile <name> …` | Use a named profile for credentials. |
| `aa_auto_sdr --profile-list` | List profile names in `~/.aa/orgs/`. `--format json` for scripts. |
| `aa_auto_sdr --profile-show <NAME>` | Print profile fields with `client_id` masked (first 4 characters, `****`, last 4) and `secret` shown as `****`. Includes snapshot count for the profile. Exit 10 if not found or if the name is invalid. |
| `aa_auto_sdr --profile-test <NAME> [--format json]` | Live test with two results: sign-in (one token request), then the company check (Analytics discovery, with its HTTP status), which runs only when sign-in worked. Prints one line per result and then PASS/FAIL. A failed result has a code, e.g., `bad_secret`. `--format json` prints the `adobe-credentials/v1/live-test` JSON. Exit 0 on PASS, 10 on config error, 11 on auth failure, 12 on an API or network failure (for example, an exhausted retry budget, or `product_check_failed`). See [`CONFIGURATION.md`](CONFIGURATION.md#test-a-profile-against-adobe) for the codes. |
| `aa_auto_sdr --profile-import <NAME> <FILE>` | Import a JSON config as a profile. Exit 10 on an invalid profile name (the same rule as `--profile-add`), missing file, bad JSON, missing required fields, or if profile already exists (use `--profile-overwrite`). `--profile-overwrite` does not rewrite a profile whose folder name breaks the name rule. It exits 10 and prints the command that renames the folder. |
| `aa_auto_sdr --profile-import <NAME> <FILE> --profile-overwrite` | Allow `--profile-import` to overwrite an existing profile. |

### Credential resolution diagnostics

| Command | Purpose |
|---|---|
| `aa_auto_sdr --show-config [--format json]` | Show which credential source resolved (env / profile / `--config` file / .env / config.json), the masked client ID, the secret as `****`, and the scopes. `--format json` prints the `adobe-credentials/v1/config-check` JSON. |
| `aa_auto_sdr --config-status [--format json]` | Print the full credential resolution chain, with every source checked, which one matched, and the missing fields of a source that holds only some of the four fields. Makes no network call. `--format json` prints the `adobe-credentials/v1/config-check` JSON. Exit 0 when a credential was found, 10 when not. |
| `aa_auto_sdr --validate-config` | Resolve and validate credential shape **without** calling Adobe. Exit 0 on valid, 10 on missing fields or malformed `org_id`. |
| `aa_auto_sdr --sample-config` | Emit a `config.json` template to stdout. |

For the credential resolution model itself, see [`CONFIGURATION.md`](CONFIGURATION.md).

## Logging and observability

For the user-facing logging reference (events, log file naming, redaction), see [`LOGGING.md`](LOGGING.md). For the internal logger-call contract see [`LOGGING_STYLE.md`](LOGGING_STYLE.md).

| Flag | Behavior |
|----|----|
| `--log-level {DEBUG,INFO,WARNING,ERROR,CRITICAL}` | Default: `INFO` (or `LOG_LEVEL` env var). |
| `--log-format {text,json}` | Output format for both console and file. `json` emits NDJSON. |
| `--quiet` / `-q` | Suppress progress banners and INFO console output. Errors and final paths still print. Log file is unaffected. |
| `--show-timings` | Print a per-stage timings block to stderr at end of run. Stages: `auth`, `resolve`, per-RSID `build:<rsid>`, per-format `write:<fmt>:<rsid>`, optional `snapshot:<rsid>`. |
| `--run-summary-json PATH \| -` | Generate/batch only. Emit a structured JSON run summary (started_at, finished_at, duration_seconds, tool_version, profile, per-RSID rsids, timings). In each `rsids` row, `snapshot_path` is the snapshot that the run saved for that suite. It is `null` when none was saved or the suite failed. Conflict: `--run-summary-json -` with `--output -` returns `OUTPUT` (15). |
| `--agent-mode` | Agent-friendly preset: defaults to `--format json --output - --log-format json` for options the user did not explicitly pass. `--output -` implies `--quiet`. |

```bash
uv run aa_auto_sdr <RSID> --log-format json --quiet
uv run aa_auto_sdr --batch demo.prod demo.staging --run-summary-json runs/$(date -u +%Y%m%dT%H%M%SZ).json
```

## Notion Integration

New to the Notion integration? See [NOTION_SETUP.md](NOTION_SETUP.md) for a step-by-step setup walkthrough.

Publishes SDR reports to Notion as structured pages. Requires the optional extra and two env vars:

```bash
uv pip install 'aa-auto-sdr[notion]'
export NOTION_TOKEN=secret_...
export NOTION_PARENT_PAGE_ID=<page-id-of-parent>
```

The integration must be invited to the parent page (Notion: Share → Add connection). See [`CONFIGURATION.md`](CONFIGURATION.md#notion-integration-optional) for credential setup.

```bash
# Publish SDR directly to Notion
aa_auto_sdr examplersid1 --format notion

# Publish with custom output directory (registry stored there too)
aa_auto_sdr examplersid1 --format notion --output-dir ./reports

# Push existing JSON artifact to Notion (no AA API call)
aa_auto_sdr --push-to-notion ./reports/examplersid1.json

# Push an archived snapshot envelope
aa_auto_sdr --push-to-notion ~/.aa/orgs/acme/snapshots/examplersid1/2026-05-14T10-00-00Z.json

# Force a new Notion page even if one already exists for this RSID
aa_auto_sdr examplersid1 --format notion --notion-force-new
aa_auto_sdr --push-to-notion ./reports/examplersid1.json --notion-force-new

# Batch with Notion — serial or parallel (a process-level lock protects .notion_pages.json)
aa_auto_sdr --batch examplersid1 examplersid2 --format notion
aa_auto_sdr --batch examplersid1 examplersid2 --format notion --workers 4
```

### Registry database

Set `NOTION_REGISTRY_DATABASE_ID` to also upsert one row per RSID into a Notion database — an opt-in queryable index over the detail pages. Additional flags:

- `--notion-registry-database <DATABASE_ID>` — override `NOTION_REGISTRY_DATABASE_ID` for this run. Requires `--format notion` or `--push-to-notion`.
- `--no-notion-registry` — skip the registry-database upsert even when the env var is set. The detail page is still written. Requires `--format notion` or `--push-to-notion`.
- `--notion-print-database-schema` — print the canonical property names and types for the registry database and exit. It makes no AA or Notion API calls and needs no credentials. It works in any argument position. It cannot be combined with positional RSIDs, another top-level action, or `--push-to-notion`; those exit `2`.
- `--notion-company NAME` — write `NAME` to the `Company` column of each registry row. When set, the registry row key becomes `(Company, RSID)` instead of RSID alone, which lets one database index multiple Adobe Analytics organizations without RSID collisions. Env-var equivalent: `NOTION_REGISTRY_COMPANY`. Precedence: flag → env → resolved Adobe global company id (generate path); push path uses flag or env only.

```bash
# Print the schema to create in Notion, then enable the registry
aa_auto_sdr --notion-print-database-schema
export NOTION_REGISTRY_DATABASE_ID=<database-id>
aa_auto_sdr examplersid1 --format notion          # writes detail page + upserts a row

# Disable the registry for one run
aa_auto_sdr examplersid1 --format notion --no-notion-registry

# Tag rows with a company name (multi-org registry)
aa_auto_sdr examplersid1 --format notion --notion-company "Acme Corp"
```

### Notion maintenance modes

Three standalone modes maintain the Notion integration without generating SDRs. All three default to **preview** (no changes) and require `--yes` to apply.

```bash
# Preview which orphaned pages would be archived
aa_auto_sdr --notion-prune-orphans

# Archive them (moves to Notion trash, recoverable)
aa_auto_sdr --notion-prune-orphans --yes

# Preview which registry-database properties are missing
aa_auto_sdr --notion-repair-database

# Add the missing properties
aa_auto_sdr --notion-repair-database --yes
```

- `--notion-prune-orphans` — reads `.notion_pages.json` and archives every page recorded in a per-RSID `superseded` list. Pages land in Notion trash and can be recovered. Use after `--notion-force-new` runs accumulate old pages you want cleared. If any archive call fails, the command still prints the `Archived N page(s); M failed.` line, keeps the failed pages in the `superseded` list, and exits `15` (OUTPUT).
- `--notion-repair-database` — compares the live registry database schema against the canonical layout (`--notion-print-database-schema`) and additively creates any missing properties. Never changes existing property types or deletes existing properties; type conflicts are reported and left untouched. Requires a database id (`NOTION_REGISTRY_DATABASE_ID` or `--notion-registry-database`).
- `--notion-create-database` — creates the SDR Registry database under `NOTION_PARENT_PAGE_ID`. See the flag table below.
- `--yes` / `-y` — confirms the actions above. Without it, each mode only previews and changes nothing, on a tty or not.

### Watch with Notion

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

```bash
# Publish to Notion whenever the report suite changes
aa_auto_sdr examplersid1 --watch --interval 1h --format notion
```

<!-- check: notion-modes -->

| Flag | Description |
|------|-------------|
| `--format notion` | Publish SDR to a Notion page as part of generation |
| `--push-to-notion FILE` | Push existing JSON/snapshot artifact to Notion (standalone mode) |
| `--notion-force-new` | Always create a new page, ignoring `.notion_pages.json` |
| `--notion-prune-orphans` | Archive pages in the `superseded` list (preview; `--yes` to apply) |
| `--notion-repair-database` | Add missing registry database properties (preview; `--yes` to apply) |
| `--notion-create-database` | Create the SDR Registry database with the full schema under `NOTION_PARENT_PAGE_ID`. Standalone mode; preview by default, `--yes` creates. Prints the new database id. |
| `--notion-database-title NAME` | Title for the database created by `--notion-create-database` (default: `AA SDR Registry`). |
| `--notion-company NAME` | Tag registry rows with a company name; enables multi-org keying |

Re-runs update the existing Notion page in place. Page IDs are tracked in `.notion_pages.json` in the output directory (or the input file's parent for `--push-to-notion`). Parallel batch (`--workers N>1`) is supported; a process-level lock serializes registry writes. Note Notion's ~3 req/s API rate limit; the client retries HTTP 429 responses automatically.

A failed Notion request (an error response, a timeout, or a network failure) exits 15 (`OUTPUT`) with a one-line error. With `--format notion` in a batch, the failed report suite is recorded and the others continue. `--push-to-notion` exits 1 for bad input.

## Machine-readable errors

When `--output -` (generate JSON pipe) or `--format json|markdown --output -` (diff pipe) is in effect and an error occurs, a one-line JSON envelope writes to stderr:

<!-- check: json-error -->

```json
{"error":{"code":11,"type":"AuthError","message":"...","hint":"Verify credentials in Adobe Developer Console."}}
```

The envelope is stable; agent consumers can parse it without text matching.

## Fast-path actions

These complete in <100ms with no `pandas` / `aanalytics2` import:

<!-- check: fast-path-flags -->

| Command | Purpose |
|---|---|
| `aa_auto_sdr -V` / `--version` | Print the version. |
| `aa_auto_sdr -h` / `--help` | Print a usage summary that lists every flag the parser accepts. This reference explains each flag in more detail. |
| `aa_auto_sdr --exit-codes` | List every exit code with a one-line meaning. |
| `aa_auto_sdr --explain-exit-code <CODE>` | Paragraph explanation: meaning, likely causes, "What to try". |
| `aa_auto_sdr --completion {bash,zsh,fish}` | Emit a static shell-completion script. Redirect to your shell's completion dir. |
| `aa_auto_sdr --notion-print-database-schema` | Print the Notion registry database schema. No API calls and no credentials. |

```bash
aa_auto_sdr --completion zsh > ~/.zsh/completions/_aa_auto_sdr
```
