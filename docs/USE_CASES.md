# Use Cases

This page has one short example for each common scenario, and examples for schedules and CI/CD. For all commands see the [Quick Reference](QUICK_REFERENCE.md). For each option see the [CLI Reference](CLI_REFERENCE.md).

> In a source checkout, put `uv run` before each command. On Windows, activate the virtual environment first.

- [Scenarios](#scenarios)
- [Schedules](#schedules)
- [CI/CD](#cicd)
- [See also](#see-also)

## Scenarios

### Explore a report suite

See what a credential can read before you write a full SDR.

```bash
aa_auto_sdr --list-reportsuites
aa_auto_sdr --describe-reportsuite demo.prod
aa_auto_sdr --list-metrics demo.prod --filter revenue --sort name
```

### Document an implementation

Write a complete reference for an audit, a handover or a new team member. The alias `reports` writes Excel and Markdown, and `all` writes all five formats.

```bash
aa_auto_sdr demo.prod --format reports --output-dir ./audits/$(date +%Y%m%d)
```

### Check a change or a migration

Save a snapshot before the work and another one after it, and then compare them. The comparison reads saved snapshots only and does not contact Adobe.

```bash
# Before the change, and again after it
aa_auto_sdr demo.prod --auto-snapshot --profile prod

# Compare the two most recent snapshots
aa_auto_sdr demo.prod --compare-with-prev --profile prod

# Write the comparison to a file for sign-off
aa_auto_sdr --diff demo.prod@previous demo.prod@latest --profile prod \
  --format markdown --output ./reports/change.md
```

### Compare two environments

Compare a snapshot of the production suite with one of the staging suite.

```bash
aa_auto_sdr --diff prod.json staging.json --diff-labels A=Production B=Staging --changes-only
```

### Keep an audit trail

Save each snapshot in a git repository, e.g., for a SOC 2 or ISO audit. The tool makes the repository in the snapshot folder on the first run.

```bash
# Commit each snapshot
aa_auto_sdr demo.prod --auto-snapshot --git-commit --profile prod

# Also push it to the remote of that repository
aa_auto_sdr demo.prod --auto-snapshot --git-commit --git-push --profile prod

# Without git: keep only the last 30 snapshots of each report suite
aa_auto_sdr demo.prod --auto-snapshot --auto-prune --keep-last 30 --profile prod
```

### See drift over time

Show how much changed across the snapshots of the last 30 days.

```bash
aa_auto_sdr demo.prod --trending-window 30d --profile prod
```

### Watch for changes

Watch a report suite on a repeating interval until you press Ctrl+C. Each cycle fetches, saves a snapshot, and compares it. The tool writes an NDJSON event to stdout for the first capture (`baseline`), for a change (`change`), and for a failed fetch (`error`). A cycle with no changes writes nothing, unless you set `--watch-threshold 0`. A failed fetch does not stop the loop.

```bash
# React to each event with jq
aa_auto_sdr demo.prod --watch --interval 1h --agent-mode --profile prod | jq -c .

# Report a change when 5 or more components changed, or any setting of the report suite
aa_auto_sdr rs1 rs2 --watch --interval 6h --watch-threshold 5 --profile prod

# Publish to Notion when the suite changes
aa_auto_sdr demo.prod --watch --interval 1h --format notion --profile prod
```

### Check the quality

Find names that break a pattern and components that look stale. Each issue has a severity from `CRITICAL` to `INFO`. Fix `CRITICAL` issues before you rely on the report.

```bash
# Add the checks to the SDR
aa_auto_sdr demo.prod --audit-naming --flag-stale

# Write a separate report for a script
aa_auto_sdr demo.prod --audit-naming --quality-report json --output-dir ./quality

# Exit 17 when an issue is HIGH or worse
aa_auto_sdr demo.prod --fail-on-quality HIGH
```

### Work with several organizations

Keep the credential of each client or region in its own profile. Each profile has its own snapshots.

```bash
aa_auto_sdr --profile-add client-a
aa_auto_sdr --profile-test client-a
aa_auto_sdr "Production" --profile client-a
```

This script documents every report suite of several organizations:

```bash
#!/bin/bash
for profile in client-a client-b client-c; do
  echo "=== $profile ==="
  aa_auto_sdr --list-reportsuites --profile "$profile" --format json --output - \
    | jq -r '.[].rsid' \
    | xargs -I {} aa_auto_sdr {} --profile "$profile" \
        --output-dir "./reports/$profile/$(date +%Y%m%d)"
done
```

### Document many report suites

Get the component counts of the whole organization, or write SDRs in parallel. Start with 2 workers when the organization has tight rate limits, and with 4 otherwise. The most is 16. For a large run, use `--dry-run` to see the output paths first, `--sample N` to try a part of the list, and `--fail-fast` to stop at the first failure.

```bash
aa_auto_sdr --inventory-summary --format csv
aa_auto_sdr --batch rs1 rs2 rs3 --workers 4

# rsids.txt has one report suite ID on each line
aa_auto_sdr $(cat rsids.txt) --output-dir ./reports
```

### Fill Adobe's template

Write an SDR for a client in Adobe's official workbook. The [Template-Fill Workflow](TEMPLATE_WORKFLOW.md) says where to get the template and what the tool fills.

```bash
aa_auto_sdr demo.prod --template ~/aa_en_BRD_SDR_template.xlsx --template-organization "Acme Corp"
```

### Publish to Notion

Publish the SDR as a Notion page. A second run updates the same page. Follow the [Notion Setup Guide](NOTION_SETUP.md) first.

```bash
aa_auto_sdr demo.prod --format notion
```

## Schedules

**Linux and macOS (cron).** Cron needs the whole job on one line, and each `%` needs a backslash.

```bash
# Every Monday at 09:00: save a snapshot and keep one year of them
0 9 * * 1 cd /path/to/project && uv run aa_auto_sdr demo.prod --auto-snapshot --auto-prune --keep-last 52 --git-commit --profile prod

# Every day at 02:00: write the SDRs to a folder with the date
0 2 * * * cd /path/to/project && uv run aa_auto_sdr rs1 rs2 --output-dir /reports/$(date +\%Y\%m\%d)
```

**Windows (Task Scheduler).**

```powershell
$action = New-ScheduledTaskAction -Execute "uv" `
  -Argument "run aa_auto_sdr demo.prod --auto-snapshot --profile prod" `
  -WorkingDirectory "C:\path\to\aa_auto_sdr"
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 9am
Register-ScheduledTask -Action $action -Trigger $trigger -TaskName "AA SDR Weekly"
```

## CI/CD

Use the exit code to stop a pipeline. A comparison exits 3 when the number of changes reaches `--warn-threshold`. A quality check exits 17 when it finds an issue at or above `--fail-on-quality`.

```bash
aa_auto_sdr --diff prod.json staging.json --warn-threshold 10 --quiet-diff
echo "Exit code: $?"
```

When `$GITHUB_STEP_SUMMARY` is set, each `--diff` run also adds its result to the job summary.

### Comment on a pull request with the changes

```yaml
name: SDR Drift Check
on:
  pull_request:
    branches: [main]

permissions:
  contents: read
  pull-requests: write   # to post the comment

jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v10.4.2
      - run: uv sync

      - name: Diff against committed baseline
        run: |
          uv run aa_auto_sdr --diff baseline.json git:HEAD:snapshots/demo.prod.json \
            --warn-threshold 10 --format pr-comment --output pr-comment.md
        continue-on-error: true

      - name: Comment on PR
        if: github.event_name == 'pull_request'
        run: gh pr comment "$PR_NUMBER" --body-file pr-comment.md
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          PR_NUMBER: ${{ github.event.pull_request.number }}
```

GitHub gives a pull request from a fork a read-only token, so the comment step fails there.

### Write an SDR on a schedule

```yaml
name: Generate SDR
on:
  schedule:
    - cron: '0 9 * * 1'   # Weekly Monday 09:00
  workflow_dispatch:

jobs:
  generate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v10.4.2
      - run: uv sync

      - name: Generate SDR
        run: uv run aa_auto_sdr ${{ secrets.RSID }} --output-dir ./artifacts
        env:
          ORG_ID: ${{ secrets.ORG_ID }}
          CLIENT_ID: ${{ secrets.CLIENT_ID }}
          SECRET: ${{ secrets.SECRET }}
          SCOPES: ${{ secrets.SCOPES }}

      - uses: actions/upload-artifact@v7
        with:
          name: sdr-reports
          path: ./artifacts/
```

## See also

- [Quick Reference](QUICK_REFERENCE.md): commands by task
- [CLI Reference](CLI_REFERENCE.md): every option
- [Snapshot & Diff](SNAPSHOT_DIFF.md): snapshots, comparisons, trends and watch mode
- [Configuration](CONFIGURATION.md): credentials and profiles
- [`AGENTS.md`](../AGENTS.md): the contract for unattended and CI runs
