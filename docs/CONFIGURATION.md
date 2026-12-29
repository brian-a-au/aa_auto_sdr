# Configuration

How to authenticate `aa_auto_sdr` against your Adobe Analytics 2.0 API. See [`QUICKSTART.md`](QUICKSTART.md) for the step-by-step onboarding walkthrough; this page is the deeper reference.

## Adobe Developer Console setup

`aa_auto_sdr` uses **OAuth Server-to-Server**.

### 1. Create a project

1. Visit https://developer.adobe.com/console
2. Create a new project (or open an existing one)
3. Click **Add API** → **Adobe Analytics**
4. Choose **OAuth Server-to-Server** as the auth method

The console gives you four values to capture: **Org ID**, **Client ID**, **Client Secret**, and a list of **Scopes** the integration is granted.

### 2. Required scopes

#### Known-working baseline (validated against a live Adobe Analytics 2.0 org)

The `SCOPES` value must include these **three** scopes. They've been validated against a live Adobe Analytics 2.0 org for the read surface this tool exercises (`/reportsuites`, `/dimensions`, `/metrics`, `/segments`, `/calculatedmetrics`, `/virtualreportsuites`, `/classifications/datasets`).

```
openid
AdobeID
additional_info.projectedProductContext
```

#### Recommended (broader endpoint coverage)

Add either or both if your org's IMS rules require them for the endpoints this tool calls — they're commonly included in Adobe OAuth Server-to-Server integrations, but neither is empirically required for the current read surface:

```
read_organizations
additional_info.job_function
```

#### How to tell if you need the recommended scopes

| Symptom | Likely missing scope |
|---------|----------------------|
| `--list-reportsuites` returns empty despite successful auth | `read_organizations` (or your integration isn't on a Product Profile — see step 3) |
| `--list-metrics`, `--list-dimensions` return 403 or empty | `additional_info.job_function` |

If you hit either symptom with the minimum 3-scope config, add the corresponding recommended scope and re-test.

### 3. Add to a Product Profile

In the **Adobe Admin Console** (https://adminconsole.adobe.com/):

1. Open your Adobe Analytics product
2. Open the **Product Profile** that contains the report suites you want to access
3. Add the integration (the one you just created in Developer Console) to the profile

Without this step, authentication can succeed while no Analytics companies or report suites are visible. The company check then finds no Analytics company, and every command that talks to Adobe stops with exit 11 and the message "Sign-in worked, but this credential sees no Analytics company." `aa_auto_sdr --show-config` cannot detect this — the first generation attempt is what surfaces the problem.

## Analytics company context: RSID vs Global Company ID

This CLI is RSID-first from the user's perspective, but Adobe Analytics 2.0 API calls are made in the context of an Analytics **global company ID**.

Your **RSID** identifies the report suite to document. It is **not** the same as the Analytics company identifier used for API routing and request context.

Under the hood, Adobe Analytics 2.0 requests typically require:

- `Authorization: Bearer <access_token>`
- `x-api-key: <client_id>`
- `x-proxy-global-company-id: <globalCompanyId>`

The tool resolves the accessible Analytics company context internally before making RSID-scoped requests. If the integration is not attached to the right Product Profile, authentication can succeed while no Analytics companies or report suites are visible.

## Credential storage

Pick one source. Resolution precedence (highest wins):

1. `--profile <name>` or `--config <path>`. Giving both is an error (exit 2).
2. The `AA_PROFILE` env var, which names a profile
3. Environment variables already in the shell
4. `.env` file in the working directory
5. `config.json` in the working directory

The four fields always come from one source. The tool does not take some fields from one source and the rest from another.

Run `aa_auto_sdr --show-config` to see which source resolved for a given invocation.

### How the lookup treats each source

- **A profile or a `--config` file** must hold all four fields. If the profile is missing, or a field is missing, the run stops with exit 10. It does not fall back to another source.
- **The environment variables, `.env` and `config.json`** must each hold all four fields or none of them. The lookup uses the first of these sources that holds any of the four fields. When that source holds some of the fields and not all of them, the run stops with exit 10, and the error names the missing fields. The lookup does not go on to a lower source. To fix it, set the missing fields in that source, or remove the fields that it sets. `scopes` counts like the other three fields, and the tool has no built-in scopes.
- **`.env` beats `config.json`.** When both files in the working directory hold a complete credential and the two differ, the tool uses `.env` and prints a notice that says so.
- **A `.env` value is read as written.** The tool does not fill in `${NAME}` or `$NAME` from the environment or from another line of the file. It still removes the quotes around a value. When one of the four credential fields holds `${`, the tool prints a warning that names the field. Write the full value in the file.
- **A `.env` file that cannot be read**, e.g., because of its permissions or because it is not UTF-8, is skipped with a warning on stderr.
- **Only the upper-case names are read in `.env`.** The tool reads `ORG_ID`, `CLIENT_ID`, `SECRET` and `SCOPES`. A line with one of these names in another case, e.g., `secret=...`, is not read, and the tool prints a warning that names it as written in the file. In the environment, the tool also reads only the upper-case names on Linux and macOS. On Windows the system treats environment names in any case.
- **`--config ""`**, e.g., from a shell variable that is not set, is ignored with a warning. The lookup goes on as if `--config` was not given.
- **Unknown keys** in a JSON credential file are ignored. With `--log-level DEBUG` the log names each one. `sandbox` is accepted and ignored.

A notice or a warning is one line on stderr. A notice line has the form `Notice [code]: message`, e.g., `Notice [dotenv_and_config_differ]: ...`. A warning line starts with `warning:`. Each line is printed once per run. It never goes to stdout and never changes the exit code.

An error that stops the credential lookup is one line on stderr in the form `Error [code]: message`, e.g., `Error [partial_source]: ...`. The code is one of the problem codes below. The tool prints this line on every command that looks up a credential, and also for an invalid profile name and for `--profile` given with `--config`. A run that writes its result to stdout, e.g., with `--output -`, prints this line first and then the JSON error envelope on the last line. Both forms come from the credentials standard. With them, a tool that runs `aa_auto_sdr` as a child process and hides its stderr can still find these lines and show them. Releases before 1.27.0 started the notice line with `notice:` and the error line with `error:`.

Releases before 1.27.0 were less strict in three ways. They skipped a source that held only some of the four fields and went on to the next one. They filled in `${NAME}` in a `.env` value. They read the names in `.env` in any case. A setup that relied on one of these can now stop with an error, or use another source. `aa_auto_sdr --config-status` shows what the lookup finds.

### File permissions

The tool writes a profile file with mode 0600 and creates new profile folders with mode 0700. A folder that already exists keeps its mode. Snapshot files are written with mode 0600 too.

Reports, list output and `.notion_pages.json` hold no credential. A new file follows your umask, and a file that is written again keeps its mode.

When the tool reads a credential file that the group or other users can read, it prints one warning with the fix, e.g., `chmod 600 config.json`. The check follows a symlink to its target. It is skipped on Windows.

### Check the configuration without calling Adobe

`aa_auto_sdr --config-status` reports how the tool finds the credential. It makes no network call. It shows:

- Every source in order, and which one matched.
- A source that holds only some of the four fields, with the missing fields. The sources below it are still listed.
- The file path of the source that matched.
- The client ID, masked as the first 4 characters, `****`, and the last 4 characters.
- The secret as `****` when it is set. The tool never prints any character of the secret.
- The scopes.

Add `--format json` to `--config-status` or `--show-config` for JSON on stdout. The JSON has `"schema": "adobe-credentials/v1/config-check"` and reports the secret as `secret_set: true` or `false`. It lists the sources, the problems, the notices and the warnings. The exit code is 0 when a credential was found and 10 when not.

When both `--profile` and `--config` are given, the JSON has the problem `profile_and_config_both_given` and the exit code is 2.

A warning has a code too. `file_readable_by_others` is a code of the credentials standard. The other codes are this tool's own, which the standard allows:

- `file_readable_by_others`. Other users of the computer can read a credential file.
- `dotenv_unreadable`. The `.env` file cannot be read or is not UTF-8, so it was skipped.
- `dotenv_name_not_read`. The `.env` file sets a credential name that is not upper case, so the tool did not read it.
- `dotenv_value_read_as_written`. A credential field in `.env` holds `${`, and the tool read the value as written.
- `empty_config_ignored`. `--config` was given an empty value, so it was ignored.

A problem has a code. `file_unreadable` means that a file the lookup reads cannot be used: a `--config` file that does not exist, or a profile, a `--config` file or a `config.json` that is not valid JSON or does not hold one JSON object. The message names the file. The lookup stops there and does not go on to a lower source. `--profile-test --format json` reports the same code under `problems`.

### Test a profile against Adobe

`aa_auto_sdr --profile-test <name>` reports two results, because one can pass while the other fails:

- **Sign-in.** The tool asks Adobe's sign-in service for a token.
- **Company check.** The tool asks Adobe Analytics which companies the credential sees. This runs only when sign-in worked. The tool reads the HTTP status of the answer, so it can tell a credential with no access from an answer that it could not use.

A failed result has a code:

<!-- check: live-test-codes -->

| Code | Result | Meaning |
|------|--------|---------|
| `bad_client_id` | sign-in | Adobe does not know the client ID. |
| `bad_secret` | sign-in | Adobe knows the client ID and rejected the secret. |
| `scopes_rejected` | sign-in | Adobe rejected one or more scopes. |
| `sign_in_failed` | sign-in | Sign-in failed for another reason. For HTTP 429 or a 5xx, the message names the status and says that the cause can be at Adobe, so wait a few minutes and try again. The tool does not try the sign-in again by itself. The text that the message takes from Adobe is cut to 200 characters after any secret is removed. |
| `no_product_access` | company check | Sign-in worked and Analytics answered that the credential has no access. This is an answer with no Analytics company, or HTTP 401 or 403. Add the credential's technical account to an Analytics product profile in the Admin Console. |
| `product_check_failed` | company check | Sign-in worked and Analytics answered, but the answer shows neither access nor missing access. This is HTTP 429 or a 5xx that is still there after the retries, another 4xx, or HTTP 200 with an answer that the tool cannot read. The message names the HTTP status. Wait a few minutes and try again. The exit code is 12. The SDK signs in again during the company check. When Adobe answers that sign-in without a token, the code is also `product_check_failed`, and the message starts with "The tool could not sign in again for the company check." |
| `unreachable` | either | No answer came, e.g., the connection failed or timed out. This includes the sign-in that the SDK makes again during the company check. At sign-in, it also means that the answer did not come from Adobe, e.g., HTTP 200 with no token. A redirect answer to the token request counts as this, and the tool does not follow it. |

Every other command that talks to Adobe makes the same company check and reads the answer the same way. An answer that would give `no_product_access` exits 11 and prints the "no Analytics company" message after `auth error:`. An answer that would give `product_check_failed` or `unreachable` exits 12 and prints the message after `api error:`.

Add `--format json` for JSON on stdout with `"schema": "adobe-credentials/v1/live-test"`.

The shared rules behind these commands are the Adobe credentials standard, version 1. `known-differences.json` in the repository root lists the rules this tool does not meet yet.

### Option 1 — Named profile (recommended for daily use)

```bash
uv run aa_auto_sdr --profile-add prod
```

Walks through prompts for ORG_ID / CLIENT_ID / SECRET / SCOPES and writes:

```
~/.aa/orgs/prod/config.json
```

Use with `--profile prod` on subsequent commands. Multi-org users create one profile per org.

Every answer must have a value; an empty answer stops the command with exit 10. Press Ctrl+C to cancel; the command exits 130. In both cases no profile is written.

A profile name is one folder under `~/.aa/orgs/`. A name holds letters, digits, dots, underscores and hyphens only. It starts with a letter or a digit, and it is 64 characters or fewer. Every command that reads or writes a profile checks the name first and exits 10 with `error: invalid profile name '<name>'` when the name breaks the rule.

A profile folder that already exists under a name that breaks the rule, e.g., a name with a space, is not read and not written. Releases before 1.27.0 still read such a folder. Every command that names it exits 10 with `error: invalid profile name '<name>'`, before the tool signs in, and changes nothing. This holds for the credential lookup, `--profile-show`, `--profile-test`, `--profile-add`, `--profile-import`, and the reads and writes of its snapshots. `--profile-list` still shows the folder, so that you can see it and rename it.

The error gives the command that renames the folder to a name that keeps the rule. Renaming the folder keeps the credential and the snapshots. Then use the new name with `--profile` or `AA_PROFILE`. On macOS and Linux:

```bash
mv "$HOME/.aa/orgs/my prod" "$HOME/.aa/orgs/my-prod"
```

On Windows, in PowerShell:

```powershell
Move-Item -LiteralPath "$HOME\.aa\orgs\my prod" -Destination "$HOME\.aa\orgs\my-prod"
```

A name that could point outside `~/.aa/orgs/`, e.g., `../other`, is always refused.

### A credential file at any path

```bash
uv run aa_auto_sdr --list-reportsuites --config /path/to/credential.json
```

`--config <path>` reads the four fields from a JSON file with the same keys as a profile. You cannot give `--config` together with `--profile`.

### Option 2 — Environment variables

<!-- check: env-vars -->

| Variable | Required | Notes |
|----------|----------|-------|
| `ORG_ID` | yes | e.g. `D0F83C645C5E1CC60A495CB3@AdobeOrg` |
| `CLIENT_ID` | yes | from Developer Console |
| `SECRET` | yes | the OAuth client secret |
| `SCOPES` | yes | comma-separated list (see above). Write it without spaces after the commas. The tool passes the value to Adobe as written. |
| `AA_PROFILE` | no | names the profile to use when neither `--profile` nor `--config` is given |
| `LOG_LEVEL` | no | honored by the CLI's logging |
| `NO_COLOR` | no | when set to a non-empty value, disables ANSI colors in console output (per [no-color.org](https://no-color.org/)) |
| `GITHUB_STEP_SUMMARY` | no | when set (GitHub Actions sets it per job), `--diff` also appends a markdown render to that file |

These last two are behavioral toggles, not credentials. Notion-related environment variables are documented under [Notion Integration](#notion-integration-optional) below.

Per-platform setup:

```text
# macOS / Linux (current shell)
export ORG_ID="YOUR_ORG_ID@AdobeOrg"
export CLIENT_ID="YOUR_CLIENT_ID"
export SECRET="YOUR_CLIENT_SECRET"
export SCOPES="openid,AdobeID,additional_info.projectedProductContext"

# Windows cmd
setx ORG_ID "YOUR_ORG_ID@AdobeOrg"
setx CLIENT_ID "YOUR_CLIENT_ID"
# ...

# PowerShell
$Env:ORG_ID = "YOUR_ORG_ID@AdobeOrg"
$Env:CLIENT_ID = "YOUR_CLIENT_ID"
# ...
```

### Option 3 — `config.json` in working directory

```bash
cp config.json.example config.json
# Edit config.json with the four required fields
```

`config.json` is in `.gitignore` — do not commit it.

<!-- check: json-config -->

```json
{
  "org_id": "...@AdobeOrg",
  "client_id": "...",
  "secret": "...",
  "scopes": "openid,AdobeID,additional_info.projectedProductContext"
}
```

`scopes` can also be a JSON list, e.g., `["openid", "AdobeID"]`. The tool joins the list with commas, in the same order. This applies to a profile and a `--config` file as well.

### Option 4 — `.env` file

The tool also reads `.env` from the working directory. It reads the file as a source of its own, and it does not search parent folders:

```env
ORG_ID=...@AdobeOrg
CLIENT_ID=...
SECRET=...
SCOPES=openid,AdobeID,additional_info.projectedProductContext
```

Same fields, same gitignore. Write the four names in upper case, as above.

## Multi-org setups

Each Adobe organization needs its own profile (or its own credential set). The named-profile workflow is built for this:

```bash
uv run aa_auto_sdr --profile-add client-a
uv run aa_auto_sdr --profile-add client-b
uv run aa_auto_sdr --list-reportsuites --profile client-a
uv run aa_auto_sdr --list-reportsuites --profile client-b
```

Profiles are isolated under `~/.aa/orgs/<name>/`. Snapshot files are also profile-scoped: `~/.aa/orgs/<name>/snapshots/<RSID>/<ts>.json`.

## Logging

Logging is documented in [`LOGGING.md`](LOGGING.md): flags (`--log-level`, `--log-format`, `--quiet`), file naming, redaction, the canonical events the log file emits, and how to read credential resolution from the log. The internal logger-call contract lives in [`LOGGING_STYLE.md`](LOGGING_STYLE.md).

## Diagnostics

| Command | Purpose |
|---|---|
| `aa_auto_sdr --show-config` | Print which credential source resolved (truncated `client_id`, no secret exposure). |
| `aa_auto_sdr --config-status` | Full credential resolution chain — which sources are present, which one won, and why. |
| `aa_auto_sdr --validate-config` | Validate the resolved credential shape locally. Does not contact Adobe. |
| `aa_auto_sdr --sample-config` | Emit a `config.json` template to stdout. |
| `aa_auto_sdr --profile-list` | List profiles under `~/.aa/orgs/`. |
| `aa_auto_sdr --profile-show <NAME>` | Show a profile's fields with secrets masked. |
| `aa_auto_sdr --profile-test <NAME>` | Live test: OAuth + the company check. Prints PASS / FAIL. |
| `aa_auto_sdr --profile-import <NAME> <FILE>` | Import a JSON config as a named profile. Use `--profile-overwrite` to replace. |

## Common failure modes

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `error: Profile 'X' not found at ~/.aa/orgs/X/config.json` | `--profile X` referenced a non-existent profile | Run `aa_auto_sdr --profile-add X` or fix the path |
| `auth error: ...` (exit 11) | Bad client_id/secret or wrong scopes | Verify in Developer Console; check SCOPES per step 2 above |
| `--list-reportsuites` returns empty even though auth succeeded | Integration not on a Product Profile in Admin Console | Add the integration to a Product Profile |
| `403 Forbidden` on `/dimensions` or `/metrics` | Recommended scope `additional_info.job_function` may be required by your org | Add it to SCOPES (see step 2 above) |
| `error: report suite 'X' not found` (exit 13) | Typo or wrong org for the credentials | `aa_auto_sdr --list-reportsuites` to see what's actually visible |

For full per-code remediation, run `aa_auto_sdr --explain-exit-code <CODE>`.

## Notion Integration (Optional)

Required if using `--format notion` or `--push-to-notion`. Install the extra first:

```bash
uv pip install 'aa-auto-sdr[notion]'
```

<!-- check: env-vars -->

| Env var | Description |
|---|---|
| `NOTION_TOKEN` | Notion internal integration token (Settings & Members → Integrations) |
| `NOTION_PARENT_PAGE_ID` | The Notion page under which SDR pages are created. The integration must be invited to this page (Share → Add connection). `NOTION_PARENT_PAGE_ID` is also the create target for `--notion-create-database`: the registry database is created as a child of this page (and inherits the integration's access to it). |
| `NOTION_REGISTRY_DATABASE_ID` | Optional. Database ID for the SDR Registry. When set, `--format notion` and `--push-to-notion` runs also upsert one row per RSID into the named Notion database after writing the detail page. Unset = byte-identical page-only behavior. The integration must also be invited to the database. The database should have a single data source; if more than one is found, the tool uses the first and logs a `notion_registry_multi_source` warning. |
| `NOTION_REGISTRY_COMPANY` | Optional. Company name written to the `Company` column of the registry row. When set, the registry row key becomes `(Company, RSID)` instead of RSID alone — required when one registry database holds multiple Adobe Analytics organizations. Precedence: `--notion-company` flag → this env var → the resolved Adobe global company id (generate path only); the push path uses the flag or this env var only. Unset leaves the `Company` property blank and keeps RSID-only keying. |

Credentials are env vars only — they are **not** stored in profile `config.json`. The Notion commands also read these variables from `.env` in the working folder, when the environment variable is not set. The tool reads that file the same way as the Adobe credential lookup does. It does not search parent folders, it does not load the file into the environment, and it reads each value as written. Releases before 1.27.0 searched for `.env` from the folder of the installed package upward and loaded it into the environment. So one `.env` file in the folder you run the tool from can hold both the Adobe keys and the Notion keys. The variable names do not overlap. See [`CLI_REFERENCE.md`](CLI_REFERENCE.md#notion-integration) for usage examples.

## See also

- [`QUICKSTART.md`](QUICKSTART.md) — the step-by-step onboarding walkthrough
- [`CLI_REFERENCE.md`](CLI_REFERENCE.md) — every flag with examples
- [`LOGGING.md`](LOGGING.md) — log output, events, redaction
- [Adobe I/O Console](https://developer.adobe.com/console) — credential setup
- [`aanalytics2` SDK getting-started](https://github.com/pitchmuc/adobe-analytics-api-2.0/blob/master/docs/getting_started.md) — underlying SDK auth flow
