# Adobe Analytics Solution Design Reference Generator

<img width="900" alt="Adobe Analytics Solution Design Reference Generator" src="https://github.com/user-attachments/assets/28bea7c7-918b-4402-802b-b4a34f4cd77f" />

[![PyPI version](https://img.shields.io/pypi/v/aa-auto-sdr.svg)](https://pypi.org/project/aa-auto-sdr/)&nbsp;[![Tests](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/tests.yml/badge.svg)](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/tests.yml)&nbsp;[![Lint](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/lint.yml/badge.svg)](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/lint.yml)&nbsp;[![Version Sync](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/version-sync.yml/badge.svg)](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/version-sync.yml)&nbsp;[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)&nbsp;[![Coverage](https://img.shields.io/badge/coverage-99%25-brightgreen.svg)](https://github.com/brian-a-au/aa_auto_sdr/tree/main/tests)&nbsp;[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)&nbsp;[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)&nbsp;[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/brian-a-au/aa_auto_sdr/blob/main/LICENSE)

A production-ready Python CLI that automates the creation of Solution Design Reference (SDR) documentation from your Adobe Analytics implementation. Read-only against Adobe Analytics. API 2.0 only.

Counterpart to [`cja_auto_sdr`](https://github.com/brian-a-au/cja_auto_sdr); shares UX conventions, does not share code.

Companion projects: [`sdr-visualizer`](https://github.com/brian-a-au/sdr-visualizer) turns generated JSON snapshots into self-contained visual catalogs, while [`sdr-grader`](https://github.com/brian-a-au/sdr-grader) provides deterministic, rule-based quality grading.

## What It Is

A **Solution Design Reference** is the documentation that bridges your business requirements and your analytics implementation. It catalogs every dimension, metric, segment, calculated metric, virtual report suite, and classification dataset in your Adobe Analytics report suite — the single source of truth for what you collect and how it's configured.

**The Problem:** Manual SDR documentation is time-consuming, error-prone, and quickly outdated. Teams export data, format spreadsheets, and cross-reference configurations only to repeat the entire process when components change.

**The Solution:** This tool connects to the Adobe Analytics 2.0 API, extracts every component of a report suite, and renders the result in five formats (Excel, CSV, JSON, HTML, Markdown). It also persists snapshots of the normalized model and produces structured diffs between any two snapshots — version control of SDR.

### How It Works

1. **Authenticates** via Adobe OAuth Server-to-Server (env vars, named profile, `.env`, or `config.json`).
2. **Fetches** the supported components from your report suite via the Adobe Analytics 2.0 API. If a component fetch is unavailable, the generated SDR records that fetch degradation. Read-only — no writes ever.
3. **Builds** an `SdrDocument` — the normalized, SDK-agnostic boundary type that all renderers and snapshots consume.
4. **Renders** to your chosen format(s) and optionally **persists a snapshot** under the active snapshot directory (the selected profile's store, or the `default` store when no profile is selected) for later diffing.

### Key Features

| Category | Feature |
|----------|---------|
| **Generation** | Single-RSID generation by ID or name (case-insensitive exact match) |
| | **Template-fill Excel** — point `--template aa_en_BRD_SDR_template.xlsx` at Adobe's BRD/SDR template (or your own customized copy) to fill component data into the official styled workbook while preserving formulas, styles, and untouched cells. See the [Template-Fill Workflow guide](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/TEMPLATE_WORKFLOW.md) for first-run + batch + troubleshooting walkthroughs. Direct download: [`aa_en_BRD_SDR_template.xlsx`](https://cdn.experienceleague.adobe.com/assets/Adobe-Enterprise-Docs/analytics-learn.en/main/help/implementation/implementation-basics/assets/aa_en_BRD_SDR_template.xlsx). |
| | Auto-batch when 2+ identifiers are given on the command line; `--batch` flag still supported |
| | RSIDs and names may be mixed freely in one invocation |
| | `--metrics-only` / `--dimensions-only` slim the SDR; skip API calls for excluded types |
| | `--dry-run` previews would-be output paths without writing (auth still validates) |
| | `--open` opens generated output in OS default app after writing |
| | `--show-timings` prints per-stage timings to stderr at end of run |
| | `--run-summary-json PATH` emits a structured JSON run summary for generation or batch runs, to a file or stdout |
| | Continue-on-error across N report suites with summary banner |
| | Five output formats: Excel, CSV, JSON, HTML, Markdown |
| | Apache Ossie output: `--format ossie` writes a vendor-neutral semantic model of the report suite for AI agents and other tools, plus a portability report ([output formats](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/OUTPUT_FORMATS.md#apache-ossie-format)) |
| | Readable segment and calculated-metric summaries, plus a References appendix of what uses what ([output formats](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/OUTPUT_FORMATS.md#definition-summaries-and-references)) |
| | Four format aliases: `all`, `reports` (excel + markdown), `data` (csv + json), `ci` (json + markdown) |
| | Multi-match name fan-out: a name matching N suites generates N SDRs |
| | `--render-from TOKEN` re-renders saved SDR JSON or a snapshot in any local format, with no auth and no API calls ([CLI reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#offline-render)) |
| **Discovery & Inspection** | `--list-reportsuites`, `--list-virtual-reportsuites` |
| | `--describe-reportsuite <RSID>` — metadata + per-component counts |
| | `--list-{metrics,dimensions,segments,calculated-metrics,classification-datasets} <RSID>` |
| | `--stats [<RSID>...]` — quick component counts per RSID without full SDR build |
| | `--interactive` — pick an RSID interactively; emits to stdout for shell composition |
| | `--filter`, `--exclude`, `--sort`, `--limit` on every list command |
| **Snapshot & Diff** | `--snapshot` opt-in persist alongside generation |
| | `--auto-snapshot` saves a snapshot per RSID on every generate / batch run (uses the `default` store when no profile is selected) |
| | `--auto-prune` + `--keep-last N` / `--keep-since 30d` retention policy |
| | `--list-snapshots [<RSID>]` action — table or json view |
| | `--prune-snapshots [<RSID>] --dry-run` — apply retention policy with optional preview |
| | `--prune-snapshots` confirms before deleting; `--yes` skips the prompt |
| | `--diff <a> <b>` between any two snapshots |
| | Token grammar: bare path / `<rsid>@<ts>` / `<rsid>@latest` / `<rsid>@previous` / `git:<ref>:<path>` |
| | Four diff renderers: console (ANSI-colored), JSON, Markdown, **`pr-comment`** (compact GFM with collapsible `<details>` for GitHub PRs) |
| | Diff modifiers: `--side-by-side`, `--summary`, `--ignore-fields description,tags` |
| | Diff polish: `--quiet-diff`, `--diff-labels A=… B=…`, `--reverse-diff`, `--changes-only`, `--show-only TYPES`, `--max-issues N` |
| | `--warn-threshold N` exits 3 when total component changes ≥ N (CI signal) |
| | `$GITHUB_STEP_SUMMARY` auto-append for `--diff` when env var is set |
| | Identity by component ID, never by name (a name change is *modification*) |
| | Value normalization (whitespace, NaN/None/`""`, order-insensitive `tags`/`categories`) suppresses false-positive diffs |
| **Authentication** | OAuth Server-to-Server (env vars / profile / `.env` / `config.json`) |
| | Named profiles for multi-org users (`~/.aa/orgs/<name>/`) |
| | `--show-config` reports which credential source resolved |
| | `--config-status` / `--validate-config` / `--sample-config` for credential introspection |
| | `--profile-add <name>` interactive credential capture |
| | `--profile-list` / `--profile-show NAME` / `--profile-test NAME` / `--profile-import NAME FILE` |
| | `--profile-import` requires `--profile-overwrite` to replace an existing profile |
| **Output** | `--output -` stdout pipe for json (single-RSID generation) and json/markdown (diff) |
| | Machine-readable JSON error envelope on stderr for pipe-path failures |
| | Atomic writes for local output files (per destination file) |
| | One-command registry setup: `--notion-create-database` builds the SDR Registry database with the full schema under your Notion parent page. |
| **Reliability** | **Read-only against Adobe Analytics, forever** — CI-enforced via meta-test scanning `src/aa_auto_sdr/api/` for any write-shape SDK call |
| | **API 2.0 only, no 1.4 paths** — CI-enforced via meta-test |
| | 90% coverage gate on the unit slice |
| | CI matrix on Linux + macOS + Windows |
| | Atomic snapshot writes; sorted-key JSON for git-friendly diffs |
| **Developer UX** | `--exit-codes` lists every code; `--explain-exit-code <CODE>` prints meaning + remediation |
| | `--completion {bash,zsh,fish}` emits a static shell-completion script |
| | Lightweight fast path for `-V`/`--version`/`-h`/`--help`/`--exit-codes`/`--explain-exit-code`/`--completion` |
| | `--help` prints a usage overview that lists every flag; the [CLI reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md) explains each one |

### Who It's For

- **Adobe Analytics implementers** documenting report suite state for stakeholders or audits
- **Analytics teams** capturing SDR snapshots in git for change tracking
- **Consultants** managing multiple client implementations across orgs (multi-profile)
- **Data Governance** teams needing a structured artifact of every RS configuration over time
- **DevOps Engineers** automating SDR drift detection in CI/CD pipelines

## Quick Start

> **macOS/Linux:** prefix commands with `uv run` (e.g. `uv run aa_auto_sdr --list-reportsuites`).
> **Windows:** activate the venv first (`.venv\Scripts\activate`), then run commands directly.

### Install from PyPI (recommended)

The tool is published on [PyPI](https://pypi.org/project/aa-auto-sdr/), so most users can install it without cloning. `uv` is recommended:

```bash
uv tool install aa-auto-sdr          # isolated install; puts `aa-auto-sdr` on your PATH
# or run once without installing:
uvx aa-auto-sdr --list-reportsuites
# or with plain pip:
pip install aa-auto-sdr
```

Optional features ship as extras:

```bash
uv tool install "aa-auto-sdr[notion]"   # Notion export
```

Verify with `aa-auto-sdr --version`, then skip ahead to [Configure Credentials](#3-configure-credentials-adobe-analytics-api-20-oauth-server-to-server) — installed from PyPI you run `aa-auto-sdr` directly, so the `uv run` prefix in the numbered steps below is only for the from-source path.

To set up a development checkout from source instead, follow the numbered steps below.

### 1. Clone the Repository

```bash
git clone https://github.com/brian-a-au/aa_auto_sdr
cd aa_auto_sdr
```

### 2. Install Dependencies

Install [`uv`](https://docs.astral.sh/uv/) — pick whichever path is convenient:

```bash
# macOS / Linux (recommended)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or via pip on any platform
pip install uv
```

Sync the project (creates `.venv/` and installs all dependencies):

```bash
uv sync --all-extras
```

**Windows:** activate the virtual environment so subsequent commands work without the `uv run` prefix:

```powershell
.venv\Scripts\activate
```

### 3. Configure Credentials (Adobe Analytics API 2.0, OAuth Server-to-Server)

The Adobe Analytics 2.0 API uses **OAuth Server-to-Server** authentication.

#### a. Create an Adobe Developer Console project

1. Visit https://developer.adobe.com/console
2. Create a new project (or open an existing one)
3. Add the **Adobe Analytics API**
4. Choose **OAuth Server-to-Server** as the authentication method
5. The console generates: **Org ID**, **Client ID**, **Client Secret**

#### b. Required scopes

The `SCOPES` value must include these **three** scopes (verified minimum for the read surface this tool exercises):

```text
openid
AdobeID
additional_info.projectedProductContext
```

These two scopes are **recommended** for fuller endpoint coverage and broader org configurations:

```text
read_organizations
additional_info.job_function
```

If your org's IMS rules require either of the recommended scopes for the endpoints this tool calls, you'll see a 403 on `--list-reportsuites` or empty `/dimensions` / `/metrics` responses despite a successful auth handshake. Add them to your `SCOPES` value if that happens.

#### c. Add the integration to a Product Profile

In the **Adobe Admin Console**, add the integration to an Adobe Analytics **Product Profile**. Without this, authentication can succeed while no Analytics companies or report suites are visible. The company check then finds no Analytics company, and every command that talks to Adobe stops with exit 11 and the message "Sign-in worked, but this credential sees no Analytics company." `aa_auto_sdr --show-config` cannot detect this — the first generation attempt is what surfaces the problem.

> RSID is not the same as the Analytics global company ID. The CLI is RSID-first for the user, but Adobe Analytics 2.0 API requests are made in the context of an Analytics **global company ID** (sent as `x-proxy-global-company-id`); the tool resolves it from your Product Profile context internally. See [`docs/CONFIGURATION.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md#analytics-company-context-rsid-vs-global-company-id) for the full explanation.

#### d. Save credentials

Pick **one** of the four sources (resolution precedence: `--profile` or `--config` → `AA_PROFILE` → env vars → `.env` → `config.json`):

**Option 1 — Named profile (recommended for daily use):**

```bash
uv run aa_auto_sdr --profile-add prod
```

Walks through prompts for ORG_ID / CLIENT_ID / SECRET / SCOPES and writes `~/.aa/orgs/prod/config.json`. Use with `--profile prod` on subsequent commands.

**Option 2 — Environment variables:**

macOS / Linux:

```text
export ORG_ID="YOUR_ORG_ID@AdobeOrg"
export CLIENT_ID="YOUR_CLIENT_ID"
export SECRET="YOUR_CLIENT_SECRET"
export SCOPES="openid,AdobeID,additional_info.projectedProductContext"
```

Windows cmd:

```text
setx ORG_ID "YOUR_ORG_ID@AdobeOrg"
setx CLIENT_ID "YOUR_CLIENT_ID"
setx SECRET "YOUR_CLIENT_SECRET"
setx SCOPES "openid,AdobeID,additional_info.projectedProductContext"
```

PowerShell:

```text
$Env:ORG_ID = "YOUR_ORG_ID@AdobeOrg"
$Env:CLIENT_ID = "YOUR_CLIENT_ID"
$Env:SECRET = "YOUR_CLIENT_SECRET"
$Env:SCOPES = "openid,AdobeID,additional_info.projectedProductContext"
```

**Option 3 — `config.json` in repo root:**

```bash
cp config.json.example config.json
# Edit config.json — already gitignored
```

**Option 4 — `.env` file**: same fields as env vars, in a `.env` file in the working directory. When `.env` and `config.json` hold different credentials, the tool uses `.env` and prints a notice.

You can also pass a credential file at any path with `--config <path>`. See [the configuration guide](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md#credential-storage) for the full lookup order.

### 4. Verify Setup & Run

Confirm credentials and connectivity, then generate your first SDR:

```text
$ uv run aa_auto_sdr --show-config        # which credential source resolved
$ uv run aa_auto_sdr --list-reportsuites  # confirms auth + scope; lists visible RSes
$ uv run aa_auto_sdr <RSID>               # default Excel; <RSID> from the list above
```

**Troubleshooting:**

- If `--show-config` succeeds but `--list-reportsuites` returns empty → the integration isn't on a Product Profile (step c).
- If `--list-reportsuites` returns a 403 or `/dimensions` / `/metrics` come back empty despite a successful auth → try adding the recommended scopes (`read_organizations`, `additional_info.job_function`) per step b.
- For full code-by-code remediation: `uv run aa_auto_sdr --explain-exit-code <CODE>`.

### 5. Review Output

Default format produces `<RSID>.xlsx` in the working directory. Use `--format` for alternates:

```text
$ uv run aa_auto_sdr <RSID> --format json    # single JSON file
$ uv run aa_auto_sdr <RSID> --format all     # all five formats at once
$ uv run aa_auto_sdr <RSID> --output-dir /tmp/sdr  # custom directory
```

Browse [`sample_outputs/`](https://github.com/brian-a-au/aa_auto_sdr/tree/main/sample_outputs) for examples of the core file formats and of a diff report in console, JSON and Markdown form. Template-filled workbooks and Notion pages are not included; see the [template workflow](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/TEMPLATE_WORKFLOW.md) and [Notion setup guide](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/NOTION_SETUP.md).

## Common Use Cases

> Commands below omit the `uv run` prefix for brevity (macOS/Linux: prepend `uv run`; Windows: activate venv first).

| Task | Command |
|------|---------|
| **Getting Started** | |
| List visible report suites | `aa_auto_sdr --list-reportsuites` |
| Show resolved credentials source | `aa_auto_sdr --show-config` |
| Print help | `aa_auto_sdr --help` |
| **SDR Generation** | |
| Single RS by RSID | `aa_auto_sdr dgeo1xxpnwcidadobestore` |
| Single RS by name | `aa_auto_sdr "Adobe Store"` |
| Custom output directory | `aa_auto_sdr <RSID> --output-dir /tmp/sdr` |
| Auto-batch — multiple positional identifiers | `aa_auto_sdr rs1 rs2 rs3` |
| Auto-batch with mixed RSIDs and names | `aa_auto_sdr dgeo1xxpnwcidadobestore "Adobe Store" demo.prod` |
| Batch via explicit flag | `aa_auto_sdr --batch RS1 RS2 RS3` |
| Parallel batch | `aa_auto_sdr --batch RS1 RS2 RS3 --workers 4` |
| Parallel + fail-fast | `aa_auto_sdr --batch RS1 RS2 --workers 2 --fail-fast` |
| Naming audit | `aa_auto_sdr RS1 --audit-naming` |
| Flag stale components | `aa_auto_sdr RS1 --flag-stale` |
| Resolve by name | `aa_auto_sdr "Production RS" --name-match fuzzy` |
| Extended-field diff | `aa_auto_sdr --diff snap_a snap_b --extended-fields` |
| Sample batch | `aa_auto_sdr --batch RS1 RS2 RS3 RS4 RS5 --sample 2` |
| Sample reproducibly | `aa_auto_sdr --batch RS1 RS2 RS3 --sample 2 --sample-seed 42` |
| Stratified sample by prefix | `aa_auto_sdr --batch prod.us prod.eu dev.us --sample 2 --sample-stratified` |
| Quality report | `aa_auto_sdr <RSID> --audit-naming --quality-report json` |
| Fail CI on HIGH or worse | `aa_auto_sdr <RSID> --fail-on-quality HIGH` |
| Quality policy from file | `aa_auto_sdr <RSID> --quality-policy ./policy.json` |
| Use a named profile | `aa_auto_sdr <RSID> --profile prod` |
| **Output Formats** | |
| Excel (default) | `aa_auto_sdr <RSID>` |
| JSON | `aa_auto_sdr <RSID> --format json` |
| All five formats | `aa_auto_sdr <RSID> --format all` |
| Pipe JSON to jq | `aa_auto_sdr <RSID> --format json --output - \| jq '.report_suite'` |
| Aliases (excel + markdown) | `aa_auto_sdr <RSID> --format reports` |
| Apache Ossie semantic model + portability report | `aa_auto_sdr <RSID> --format ossie` |
| Template-fill Excel ([download `.xlsx`](https://cdn.experienceleague.adobe.com/assets/Adobe-Enterprise-Docs/analytics-learn.en/main/help/implementation/implementation-basics/assets/aa_en_BRD_SDR_template.xlsx) · [tutorial](https://experienceleague.adobe.com/en/docs/analytics-learn/tutorials/implementation/implementation-basics/creating-and-maintaining-an-sdr)) | `aa_auto_sdr <RSID> --template ~/aa_en_BRD_SDR_template.xlsx` |
| Notion publishing + optional registry database + maintenance modes ([setup guide](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/NOTION_SETUP.md) · [command reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#notion-integration)) | `aa_auto_sdr <RSID> --format notion` |
| **Discovery & Inspection** | |
| List metrics for one RS | `aa_auto_sdr --list-metrics <RSID>` |
| Filter + sort + limit | `aa_auto_sdr --list-metrics <RSID> --filter page --sort name --limit 10` |
| Describe (counts only) | `aa_auto_sdr --describe-reportsuite <RSID>` |
| List as JSON for scripting | `aa_auto_sdr --list-reportsuites --format json --output -` |
| Org-wide inventory rollup | `aa_auto_sdr --inventory-summary` |
| Inventory across selected RSes as CSV | `aa_auto_sdr rs1 rs2 rs3 --inventory-summary --format csv` |
| Inventory as machine-readable JSON | `aa_auto_sdr --inventory-summary --format json` |
| **Snapshot** | |
| Capture snapshot alongside generation | `aa_auto_sdr <RSID> --snapshot --profile prod` |
| Capture snapshots for multiple RSes (auto-batch) | `aa_auto_sdr RS1 RS2 --snapshot --profile prod` |
| Auto-snapshot every run | `aa_auto_sdr <RSID> --auto-snapshot --profile prod` |
| **Diff** | |
| Diff two snapshot files | `aa_auto_sdr --diff a.json b.json` |
| Diff `@previous` against `@latest` | `aa_auto_sdr --diff <RSID>@previous <RSID>@latest --profile prod` |
| Diff at a specific timestamp | `aa_auto_sdr --diff <RSID>@2026-04-26T17-29-01+00-00 <RSID>@latest --profile prod` |
| Diff at a git ref | `aa_auto_sdr --diff git:HEAD~1:snapshots/x.json git:HEAD:snapshots/x.json` |
| Diff to JSON pipe | `aa_auto_sdr --diff a.json b.json --format json --output -` |
| Diff to Markdown file | `aa_auto_sdr --diff a.json b.json --format markdown --output diff.md` |
| Drift over 30 days | `aa_auto_sdr <RSID> --trending-window 30d --profile prod` |
| Drift as JSON for dashboards | `aa_auto_sdr rs1 rs2 rs3 --trending-window 30d --format json` |
| Latest vs previous snapshot | `aa_auto_sdr <RSID> --compare-with-prev --profile prod` |
| Watch for changes | `aa_auto_sdr rs_prod_us --watch --interval 1h --agent-mode \| jq -c .` |
| Watch multiple RSIDs every 6 h | `aa_auto_sdr rs1 rs2 --watch --interval 6h --watch-threshold 5` |
| **Profile / Config** | |
| Create profile interactively | `aa_auto_sdr --profile-add prod` |
| Verify resolved source | `aa_auto_sdr --show-config` |
| **Fast-path / Help** | |
| Print version | `aa_auto_sdr -V` |
| List exit codes | `aa_auto_sdr --exit-codes` |
| Explain one exit code | `aa_auto_sdr --explain-exit-code 11` |
| Generate completion script | `aa_auto_sdr --completion zsh > ~/.zsh/completions/_aa_auto_sdr` |

### Watch mode

Watch mode enters a foreground monitoring loop that fetches, snapshots, and diffs a report suite on a repeating interval, emitting structured NDJSON events on stdout. Pair it with `--agent-mode` and pipe to `jq` to react to changes in real time:

```bash
# Watch a report suite for changes — emits NDJSON events on stdout (Ctrl+C to stop)
uv run aa_auto_sdr rs_prod_us --watch --interval 1h --agent-mode | jq -c .

# Watch and publish to Notion on every change
uv run aa_auto_sdr rs_prod_us --watch --interval 1h --format notion
```

Three event types: `baseline` (first cycle, always emitted), `change` (when `total_changes >= --watch-threshold`, or when any report-suite setting changed), and `error` (per-RSID fetch failure — loop continues). SIGINT exits 0. With `--format notion`, Notion publishes on the baseline cycle and on `change` events; zero-change and error cycles are skipped.

### Git-versioned snapshot audit trail

The snapshot directory is the git repo. The first `--git-commit` initializes it automatically — no separate setup step.

```bash
# Commit each snapshot to a git-versioned audit trail.
uv run aa_auto_sdr rs_prod_us --git-commit

# In a watch loop — each baseline/change cycle commits automatically.
uv run aa_auto_sdr rs_prod_us --watch --interval 1h --git-commit --git-push
```

### Retry tuning

For flaky AA orgs or noisy CI environments, tune retry behavior:

```bash
aa_auto_sdr RSID --max-retries 6 --retry-base-delay 1.0 --retry-max-delay 30.0
```

Defaults are conservative (3 retries, 0.5s base, 10s cap). Retries fire only
on transient failures; permanent errors (auth, validation, unknown RSID)
surface immediately.

### Snapshot envelope

Current schema: `aa-sdr-snapshot/v4` for a full capture, `aa-sdr-snapshot/v5` for a filtered one. Every new snapshot carries a top-level `collected_components` list naming the families the capture requested (see [`docs/SNAPSHOT_DIFF.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/SNAPSHOT_DIFF.md#capture-scope-collected_components)). Snapshot files also carry two top-level fetch-quality keys:

- `degraded_components: list[str]` — component types whose fetch returned no
  data (e.g., when Adobe's VRS endpoint flapped). Empty by default.
- `partial_components: dict[str, str]` — component types whose fetch fell
  back to a reduced expansion level. Empty by default; current releases no
  longer produce partial fetches (the key is kept for snapshots written by
  earlier releases and remains honored by `--diff`).

…plus a `quality` block (`issues`, `summary`) populated when the quality engine runs.

When `--diff` compares two snapshots and a component type cannot be compared
(one side did not collect it, its fetch was degraded or partial at a different
level, or a snapshot without scope has it empty against rows), that section's
diff is suppressed with a single annotation rather than rendering false
added, removed, or "modified" rows. Older majors (`v1`–`v3`) load forward-compat with missing
fields defaulted. See [`docs/SNAPSHOT_DIFF.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/SNAPSHOT_DIFF.md) for the full schema and `CHANGELOG.md` for version history.

### Fetch-quality signal

When Adobe's VRS or classifications endpoint flaps,
`--describe-reportsuite` and `--stats` annotate the affected count cell
with a trailing `*` and emit a footer line per non-healthy
`(rsid, component_type)` pair. The example below shows `--stats` output
(8 columns); `--describe-reportsuite` adds metadata columns (timezone,
currency, parent_rsid) but uses the same `*` marker + footer convention:

```
RSID                      NAME                              DIM    MET    SEG   CALC    VRS    CLS
demo.prod                 Demo Production                   331    122     45     12    0 *      5

* demo.prod virtual_report_suites: fetch degraded
* (counts marked with * may be inaccurate; see logs/SDR_*.log)
```

For JSON output (`--format json`), the equivalent signal is a per-record
`fetch_status` field. Where CSV is available (`--describe-reportsuite`), it
omits both signals — use JSON when machine-parseable fetch quality is needed.
(`--stats` itself supports only `table` and `json`.)

`--list-classification-datasets` emits a stderr banner above the list
when the fetch degrades; exit code stays 0 to preserve pipeline behavior.

## Documentation

| Guide | Description |
|-------|-------------|
| [Quick Reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICK_REFERENCE.md) | Single-page command cheat sheet, grouped by mode |
| [Quickstart](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICKSTART.md) | Step-by-step walkthrough from clone to first SDR |
| [Installation](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/INSTALLATION.md) | Platform setup, install methods, optional extras, dependency reference |
| [Configuration](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md) | Credential sources, OAuth scopes, profile management, diagnostics, troubleshooting |
| [Notion Setup](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/NOTION_SETUP.md) | Step-by-step Notion publishing and SDR Registry setup |
| [CLI Reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md) | Every flag organized by capability, exit codes, machine-readable error envelope |
| [Use Cases & Best Practices](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/USE_CASES.md) | Scenario playbooks, automation, scheduling, CI/CD |
| [Snapshot & Diff](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/SNAPSHOT_DIFF.md) | Snapshot file format, resolver token grammar, diff semantics, trending, watch, common workflows |
| [Output Formats](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/OUTPUT_FORMATS.md) | Five formats + four aliases, when to use each, file layouts |
| [Template-Fill Workflow](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/TEMPLATE_WORKFLOW.md) | Hands-on guide for `--template` — getting Adobe's template, first run, batch, composition with snapshot/git, coverage map, troubleshooting |
| [Logging](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/LOGGING.md) | Log flags, file naming, redaction, canonical events |
| [Logging Style Guide](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/LOGGING_STYLE.md) | Internal logger-call contract — canonical vocabulary, required extras (binds `tests/core/test_logging_vocabulary.py`) |
| [Sample Outputs](https://github.com/brian-a-au/aa_auto_sdr/tree/main/sample_outputs) | Browse representative outputs without installing |
| [`AGENTS.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/AGENTS.md) | Machine-readable contract for unattended / agent-driven runs (`--agent-mode`) |

## Requirements

- Python 3.11+
- Adobe Developer Console project with **Adobe Analytics API** access (OAuth Server-to-Server)
- Integration added to an Adobe Analytics **Product Profile** in Admin Console
- Network connectivity to Adobe APIs

## Project Structure

High-level layout (representative, not exhaustive):

```
aa_auto_sdr/
├── .github/
│   └── workflows/             # tests, lint, version-sync, release-gate, release, codeql
├── src/
│   └── aa_auto_sdr/           # main package (src layout)
│       ├── __init__.py
│       ├── __main__.py        # fast-path entry (sub-100ms for --version/--help/--exit-codes/--completion)
│       ├── api/               # aanalytics2 wrapper, auth, fetchers, normalized models
│       │   ├── client.py      # the only file that imports aanalytics2
│       │   ├── auth.py
│       │   ├── sign_in.py     # the sign-in request of --profile-test
│       │   ├── fetch.py       # per-component fetchers; coerces SDK shapes
│       │   └── models.py      # normalized dataclasses (boundary types)
│       ├── cli/               # argparse + dispatch
│       │   ├── parser.py
│       │   ├── main.py
│       │   ├── list_output.py # table/json/csv rendering for list/inspect
│       │   └── commands/      # one module per command; _generation.py is shared by generate and batch
│       ├── core/              # cross-cutting utilities
│       │   ├── version.py     # canonical __version__
│       │   ├── exceptions.py  # typed exception hierarchy
│       │   ├── exit_codes.py  # central ExitCode enum + ROWS + EXPLANATIONS
│       │   ├── colors.py      # ANSI helpers (auto-disabled for non-TTY / NO_COLOR)
│       │   ├── credentials.py # OAuth credential resolution + precedence
│       │   ├── profiles.py    # ~/.aa/orgs/<name>/ profile CRUD
│       │   ├── notices.py     # one-line notices and warnings on stderr
│       │   ├── constants.py   # BANNER_WIDTH, etc.
│       │   └── json_io.py     # atomic JSON read/write
│       ├── output/            # format writers + diff renderers + error envelope
│       │   ├── protocols.py
│       │   ├── registry.py
│       │   ├── error_envelope.py  # JSON envelope on stderr for pipe-path failures
│       │   ├── _helpers.py
│       │   ├── writers/       # excel.py, excel_template.py, csv.py, json.py, html.py, markdown.py, notion.py, ossie.py
│       │   └── diff_renderers/  # console.py, json.py, markdown.py, pr_comment.py, _filters.py
│       ├── pipeline/          # run coordination
│       │   ├── single.py      # single-RSID
│       │   ├── batch.py       # multi-RSID, sequential, continue-on-error
│       │   └── models.py      # RunResult, BatchResult, BatchFailure
│       ├── sdr/               # SDR assembly
│       │   ├── builder.py     # pure: AaClient + RSID -> SdrDocument
│       │   ├── document.py    # SdrDocument boundary type
│       │   ├── ossie.py       # pure: SdrDocument -> Apache Ossie model + portability report
│       │   └── rebuild.py     # pure: saved SDR JSON / snapshot dict -> SdrDocument (--render-from)
│       └── snapshot/          # version control of SDR
│           ├── store.py       # save/load + path convention
│           ├── schema.py      # aa-sdr-snapshot envelope + validator
│           ├── resolver.py    # token grammar dispatcher
│           ├── git.py         # git show wrapper
│           ├── comparator.py  # diff algorithm + value normalization
│           ├── retention.py   # --keep-last / --keep-since policy
│           └── models.py      # DiffReport, ComponentDiff, FieldDelta
├── tests/                     # pytest suite — unit / integration / meta
│   └── meta/                  # CI-enforced architectural invariants
├── scripts/
│   ├── check_version_sync.py  # version drift gate
│   ├── extract_release_notes.py  # CHANGELOG section for the GitHub Release
│   └── build_sample_outputs.py  # deterministic sample generator
├── docs/                      # user-facing markdown (gitignored docs/superpowers/ excluded)
├── sample_outputs/            # representative outputs, generated from fixture
├── pyproject.toml
├── uv.lock
├── README.md                  # this file
├── CHANGELOG.md
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── SECURITY.md
├── LICENSE
├── config.json.example
└── .env.example
```

## Additional Resources

- [Adobe Analytics 2.0 API documentation](https://developer.adobe.com/analytics-apis/docs/2.0/)
- [`aanalytics2` Python wrapper](https://github.com/pitchmuc/adobe-analytics-api-2.0) — the underlying SDK
- [`uv` package manager](https://github.com/astral-sh/uv)
- [Counterpart project: `cja_auto_sdr`](https://github.com/brian-a-au/cja_auto_sdr) — Customer Journey Analytics equivalent

## Community

Contributions are welcome within the project's narrow scope. Read
[`CONTRIBUTING.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/CONTRIBUTING.md)
before you open a pull request. Report security issues privately as described
in [`SECURITY.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/SECURITY.md).
Do not put a vulnerability, Adobe credentials, or report suite data in a public
issue. Everyone who takes part is expected to follow the
[`CODE_OF_CONDUCT.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/CODE_OF_CONDUCT.md).

## License

MIT. See [`LICENSE`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/LICENSE).

## Trademarks

aa_auto_sdr is an independent project. It is not affiliated with, endorsed by,
sponsored by, or supported by Adobe Inc. Adobe and Adobe Analytics are
trademarks or registered trademarks of Adobe Inc. in the United States and
other countries. This project uses those names only to say which product it
reads data from. For help with an Adobe product, contact Adobe. For help with
this tool, open an issue in this repository.
