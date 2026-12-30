# Adobe Analytics Solution Design Reference Generator

<img width="900" alt="Adobe Analytics Solution Design Reference Generator" src="https://github.com/user-attachments/assets/28bea7c7-918b-4402-802b-b4a34f4cd77f" />

[![PyPI version](https://img.shields.io/pypi/v/aa-auto-sdr.svg)](https://pypi.org/project/aa-auto-sdr/)&nbsp;[![Tests](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/tests.yml/badge.svg)](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/tests.yml)&nbsp;[![Lint](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/lint.yml/badge.svg)](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/lint.yml)&nbsp;[![Version Sync](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/version-sync.yml/badge.svg)](https://github.com/brian-a-au/aa_auto_sdr/actions/workflows/version-sync.yml)&nbsp;[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)&nbsp;[![Coverage](https://img.shields.io/badge/coverage-99%25-brightgreen.svg)](https://github.com/brian-a-au/aa_auto_sdr/tree/main/tests)&nbsp;[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)&nbsp;[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)&nbsp;[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/brian-a-au/aa_auto_sdr/blob/main/LICENSE)

A Python CLI that creates Solution Design Reference (SDR) documentation from your Adobe Analytics implementation. It only reads from Adobe Analytics, and it uses the 2.0 API only.

Companion projects: [`cja_auto_sdr`](https://github.com/brian-a-au/cja_auto_sdr) does the same job for Customer Journey Analytics. [`sdr-visualizer`](https://github.com/brian-a-au/sdr-visualizer) turns JSON snapshots into visual catalogs. [`sdr-grader`](https://github.com/brian-a-au/sdr-grader) grades the quality of an SDR with fixed rules.

## What It Is

A **Solution Design Reference** lists what an analytics implementation collects and how it is configured. It covers the dimensions, metrics, segments, calculated metrics, virtual report suites and classification datasets of a report suite.

**The problem:** An SDR that people write by hand takes a long time, contains mistakes, and is out of date after the next change.

**The solution:** This tool reads every component of a report suite from the Adobe Analytics 2.0 API and writes the SDR for you. It can also save snapshots and show what changed between any two of them.

![Slideshow of aa_auto_sdr in seven steps with sample data: generate the SDR of a report suite, review the components, extract Excel, JSON, Notion and Apache Ossie output, read formulas and rules as text, find quality issues, compare two snapshots, and track the changes over time](https://raw.githubusercontent.com/brian-a-au/aa_auto_sdr/main/docs/showcase.gif)

### How It Works

1. **Sign in** with Adobe OAuth Server-to-Server credentials.
2. **Fetch** the components of the report suite. If Adobe does not return the virtual report suites or the classification datasets, the SDR says so. If another part fails, the run stops with an error.
3. **Build** one document that every output format uses.
4. **Write** the formats you chose, and save a snapshot if you ask for one.

### Key Features

- **Output formats:** Excel, CSV, JSON, HTML and Markdown, and an [Apache Ossie](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/OUTPUT_FORMATS.md#apache-ossie-format) model for AI agents and other tools.
- **Adobe's own template:** fill the official [BRD/SDR workbook](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/TEMPLATE_WORKFLOW.md) and keep its formulas and styles.
- **Notion:** [publish an SDR](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/NOTION_SETUP.md) as a page, with an optional registry of all your report suites.
- **Snapshots and diffs:** [compare any two captures](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/SNAPSHOT_DIFF.md) from files, a snapshot store or git. Components are matched by ID, so a new name is a change and not a new component.
- **Monitoring:** [watch report suites](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#watch-and-scheduled) for changes, and see [drift over time](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#trending-and-drift).
- **Quality checks:** [audit names and find stale components](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#quality-severity-engine), and fail a CI job at or above a severity that you choose.
- **Many report suites:** give several IDs or names in one run, use parallel workers, or get an inventory of the whole organization.
- **Many organizations:** keep the credentials of each one in a [named profile](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md#multi-org-setups).
- **Automation:** `--agent-mode`, JSON errors and documented [exit codes](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#exit-codes) for scripts, CI and AI agents.
- **Read-only:** the tool never creates, changes or deletes anything in Adobe Analytics. Tests in CI enforce this.

### Who It's For

- **Implementers** who document a report suite for stakeholders or an audit
- **Analytics and data governance teams** who track changes over time
- **Consultants** who work with several client organizations
- **DevOps engineers** who check for drift in a pipeline

## Quick Start

The [Quickstart](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICKSTART.md) explains each step in more detail and shows what the tool prints.

### 1. Install

With [`uv`](https://docs.astral.sh/uv/) (recommended), you do not have to install Python yourself. If you do not have `uv`, [install it first](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/INSTALLATION.md#install-uv).

```bash
# With uv
uv tool install aa-auto-sdr

# Or with pip and Python 3.11 or newer
pip install aa-auto-sdr

# Check the installation
aa_auto_sdr --version
```

To run the tool once without an installation, use `uvx aa-auto-sdr`. To publish to Notion, install `"aa-auto-sdr[notion]"`.

To install from source:

```bash
git clone https://github.com/brian-a-au/aa_auto_sdr
cd aa_auto_sdr
uv sync --all-extras
uv run aa_auto_sdr --version
```

In a source checkout, put `uv run` before each command on this page. On Windows, you can activate the environment with `.venv\Scripts\activate` instead. See [Installation](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/INSTALLATION.md) for all install methods and for Windows problems.

### 2. Set Up the Adobe Analytics API

The tool signs in with **OAuth Server-to-Server**. You create this credential one time.

1. Open the [Adobe Developer Console](https://developer.adobe.com/console) and check that you are in the right organization.
2. Create a project, or open one that you have.
3. Select **Add API**, and choose **Adobe Analytics**.
4. Choose **OAuth Server-to-Server**, select a product profile that has access to your report suites, and save.
5. In the [Adobe Admin Console](https://adminconsole.adobe.com/), open your Adobe Analytics product and the **Product Profile** with your report suites. Add the integration to this profile.

Do not leave out step 5. Your own permissions do not apply to the integration. Without a product profile the sign-in works, but the tool sees no report suites and stops with exit code 11.

Copy these four values from the project:

| Value | Name in the environment | Where to find it | Example |
|-------|------|------------------|---------|
| Organization ID | `ORG_ID` | Project overview | `D0F83C645C5E1CC60A495CB3@AdobeOrg` |
| Client ID | `CLIENT_ID` | OAuth Server-to-Server, Credentials | `cm12345abcdef...` |
| Client secret | `SECRET` | "Retrieve client secret" | `p8e-ABC123...` |
| Scopes | `SCOPES` | OAuth Server-to-Server, Scopes | See below |

The scopes must include these three, with commas and no spaces:

```text
openid,AdobeID,additional_info.projectedProductContext
```

Some organizations also need `read_organizations` or `additional_info.job_function`. Add them if the list of report suites is empty, or if Adobe answers with a 403 error. See [Required scopes](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md#2-required-scopes).

### 3. Save the Credential

Choose **one** of these ways. Never commit a credential to git.

**A named profile** is the best choice for daily use. The command asks for the four values and saves them in `~/.aa/orgs/prod/`:

```bash
aa_auto_sdr --profile-add prod
```

Then add `--profile prod` to each command, or set `AA_PROFILE=prod` in your shell.

**Environment variables** are the best choice for CI/CD:

```bash
# macOS and Linux
export ORG_ID="YOUR_ORG_ID@AdobeOrg"
export CLIENT_ID="YOUR_CLIENT_ID"
export SECRET="YOUR_CLIENT_SECRET"
export SCOPES="openid,AdobeID,additional_info.projectedProductContext"
```

```powershell
# Windows PowerShell
$Env:ORG_ID = "YOUR_ORG_ID@AdobeOrg"
$Env:CLIENT_ID = "YOUR_CLIENT_ID"
$Env:SECRET = "YOUR_CLIENT_SECRET"
$Env:SCOPES = "openid,AdobeID,additional_info.projectedProductContext"
```

**A `.env` file** in the folder where you run the tool holds the same four names:

```text
ORG_ID=YOUR_ORG_ID@AdobeOrg
CLIENT_ID=YOUR_CLIENT_ID
SECRET=YOUR_CLIENT_SECRET
SCOPES=openid,AdobeID,additional_info.projectedProductContext
```

**A `config.json` file** in the same folder. This command writes an example, and you replace its values:

```bash
aa_auto_sdr --sample-config > config.json
```

When there is more than one, the tool uses the first of these: `--profile` or `--config`, `AA_PROFILE`, environment variables, `.env`, `config.json`. See [Credential storage](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md#credential-storage).

### 4. Check the Setup

If you saved a profile, add `--profile prod` to each of these commands.

```bash
# Does the credential have the right form? This does not contact Adobe.
aa_auto_sdr --validate-config

# Which source does the tool use?
aa_auto_sdr --show-config

# Does the sign-in work, and which report suites are visible?
aa_auto_sdr --list-reportsuites
```

If something does not work:

| Problem | What to do |
|---------|------------|
| Exit code 10 | A value is missing or has the wrong form. The message names it. |
| Exit code 11, `auth error: ...` | Check the client ID, the secret and the scopes. `aa_auto_sdr --profile-test prod` tests a profile and says what Adobe refused. |
| Exit code 11, `this credential sees no Analytics company`, or an empty list | Add the integration to a Product Profile (step 2). |
| A 403 error for dimensions or metrics | Add the scope `additional_info.job_function`. |
| Any other exit code | Run `aa_auto_sdr --explain-exit-code <CODE>`. |

The Quickstart has more [first-run problems](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICKSTART.md#common-first-run-issues).

### 5. Create Your First SDR

Use a report suite ID or name from the list:

```bash
# Write <RSID>.xlsx to the current folder
aa_auto_sdr <RSID>

# Write all five formats to another folder
aa_auto_sdr <RSID> --format all --output-dir ./reports
```

The workbook has a summary, the coverage and quality of the data, and one sheet for each kind of component. The Quickstart [explains each sheet](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICKSTART.md#step-6-understand-the-output). You can look at examples in [`sample_outputs/`](https://github.com/brian-a-au/aa_auto_sdr/tree/main/sample_outputs) before you install the tool.

## Common Use Cases

Add `--profile NAME` to use a profile.

| Task | Command |
|------|---------|
| Document a report suite by ID or name | `aa_auto_sdr "Adobe Store"` |
| Write all five formats | `aa_auto_sdr <RSID> --format all` |
| Document several report suites in parallel | `aa_auto_sdr --batch rs1 rs2 rs3 --workers 4` |
| Fill Adobe's template | `aa_auto_sdr <RSID> --template ~/aa_en_BRD_SDR_template.xlsx` |
| Save a snapshot with each run | `aa_auto_sdr <RSID> --auto-snapshot` |
| Compare the two latest snapshots | `aa_auto_sdr <RSID> --compare-with-prev` |
| Watch for changes every hour | `aa_auto_sdr <RSID> --watch --interval 1h` |
| Fail a CI job on serious quality issues | `aa_auto_sdr <RSID> --fail-on-quality HIGH` |
| Count the components of every report suite | `aa_auto_sdr --inventory-summary` |

The [Quick Reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICK_REFERENCE.md) has many more commands, and [Use Cases](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/USE_CASES.md) has an example for each scenario.

## Documentation

| Guide | What it is for |
|-------|-------------|
| [Quickstart](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICKSTART.md) | From no credential to the first SDR |
| [Installation](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/INSTALLATION.md) | Install methods, Windows, optional extras |
| [Configuration](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CONFIGURATION.md) | Credentials, scopes, profiles, common failures |
| [Quick Reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/QUICK_REFERENCE.md) | Commands by task |
| [CLI Reference](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md) | Every option |
| [Output Formats](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/OUTPUT_FORMATS.md) | What each format contains |
| [Snapshot & Diff](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/SNAPSHOT_DIFF.md) | Snapshots, comparisons, trends and watch mode |
| [Use Cases](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/USE_CASES.md) | An example for each scenario, scheduling, CI/CD |
| [Template-Fill Workflow](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/TEMPLATE_WORKFLOW.md) | Fill Adobe's BRD/SDR workbook |
| [Notion Setup](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/NOTION_SETUP.md) | Publish to Notion |
| [Logging](https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/LOGGING.md) | Log files and log options |
| [`AGENTS.md`](https://github.com/brian-a-au/aa_auto_sdr/blob/main/AGENTS.md) | The contract for AI agents and unattended runs |

## Requirements

- Python 3.11+
- An Adobe Developer Console project with the **Adobe Analytics API** (OAuth Server-to-Server)
- The integration in an Adobe Analytics **Product Profile**
- Network access to the Adobe APIs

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
