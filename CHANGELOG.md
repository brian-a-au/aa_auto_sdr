# Changelog

All notable changes to this project will be documented in this file. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.29.2] — 2026-12-29

### Added

- **Checks for the kinds of bugs that this project had before.** They run in CI and before a release. `mypy --strict` checks the types of `src/`. Ruff has more rules, and `tests/meta/_code_rules.py` has rules for this code base. `tests/contracts/` runs every command against every kind of error, damaged file, flag value and unusual name. New commands, flags, formats and error types are included without a change to the tests. `tests/docs/` compares the docs with the code. A weekly workflow tests the newest dependencies and the repository settings. `CONTRIBUTING.md` describes them.

### Fixed

- **Classification datasets are read from the answer that Adobe documents.** It is one object with a `metrics` list. The tool only read a plain list, so it reported no classification datasets and no problem. A suite that has datasets can now show them as added in the first diff after the update. Adobe sends only the dataset IDs there, so the name is the ID.
- **An answer that is not a listing is no longer read as an empty one.** This applies to report suites, virtual report suites and classification datasets. The command fails, or the family is marked as degraded.
- **A repeated ID gives the same result in any order.** When Adobe lists an ID twice with different content, the row that is kept no longer depends on the order.
- **Every command ends with an error message and the right exit code.** Some errors ended in a traceback or in exit code 1, e.g., a full disk, a folder that cannot be read, a failed sign-in in a listing, or Ctrl+C. A failed sign-in in a single run now exits 11, and a configuration error exits 10. Ctrl+C exits 130, also at a confirmation prompt.
- **Messages name your file.** An error while writing named a temporary file. An error in a snapshot, a policy or a profile did not always name the file.
- **`--prune-snapshots` exits 16 when it cannot delete a file.** Before, it exited 0. A stray file in the folder no longer takes the protection from the newest full capture, and a file with an impossible date is never deleted.
- **Damaged snapshots and SDR files give an error message.** `--push-to-notion`, `--render-from` and the comparisons stopped with a traceback for some of them. A byte-order mark at the start of a JSON or `.env` file is accepted everywhere.
- **Flags are not ignored without a message.** `--dry-run` with an action that writes to Notion or to a profile, and quality flags with an action that runs no audit, now exit 2. So does an empty value, e.g., from a shell variable that is not set, for an identifier, a path, a label, `--trending-window` or `--push-to-notion`. `--trending-window ""` and `--push-to-notion ""` made an SDR before.
- **`--watch` reports whether a cycle was complete.** It read a field that does not exist, so a degraded cycle was never marked. With `--watch-threshold` above 1, a change that came after a degraded capture is no longer lost.
- **`--output -` holds only the result.** The confirmation prompt, the prompts of `--profile-add` and the failure lines of a batch now go to stderr.
- **The template output lists every component that it leaves out.** A component with no name and no description, or with no column to write to, was lost with no message. A template that cannot be read gives an error message.
- **Secrets are masked in more forms.** Logs and error messages now mask the credential in use, also in JSON, in a URL and in structured log fields.
- **Profiles are checked before they are saved.** `--profile-import` refuses a file with a value that cannot be used, e.g., a list or `true`, and exits 10. `--profile-show` prints an empty line and not `None` for a missing value.
- **`--git-commit` leaves your `README.md` alone.** When it made a repository in a folder that already had a `README.md`, it replaced that file with its own text. The first commit is now empty in that case.
- **`--git-push` sets a new upstream branch only when the branch has none.** After a refused push, any failure of the check for an upstream was read as "no upstream", and the tool pushed to `origin` and changed the upstream.
- `--extended-fields` no longer reports a change when only the order of a list in `compatibility` differs. Adobe sends these lists, e.g., the functions of a calculated metric, in a different order from one call to the next.
- A `git:` snapshot gives exit code 16 when git cannot be started, e.g., because of missing permissions. Such a run ended in a traceback.
- `--watch --format notion` reads the columns of the registry database again for each publish. It used the columns from its start, so after a change to the database each new row lacked a value or was refused until a restart.
- A report suite that is given twice is used once, for every command. `--stats` counted it twice.
- `--dry-run` lists the quality report file.
- With `--output -`, the JSON result holds the quality verdict.
- A bad `--sort`, `--limit` or `--format` is reported before the sign-in.
- The help of `--notion-registry-database`, the text for exit code 2 and an error of `--quality-policy` no longer name old releases of the tool.
- Tables on the terminal stay aligned, and a name cannot add a line to a report or send control characters to the terminal.
- A name cannot add HTML to a `pr-comment` diff.
- Rewriting a CSV report keeps the mode of the file.
- On Windows, a failed write of an Excel file left a hidden file such as `.demo.prod.1a2b.xlsx` in the output folder.
- On Windows, a line break in a name was doubled in the HTML report and in a filled template.
- `--render-from` refuses a file whose report suite ID holds a control character or one of `<>:"|?*`, on every system. Such an ID cannot be a file name on Windows.
- A Notion push that fails partway names each page that it made.
- JSON logs hold the stack of a log record that has one.
- The name of a log file no longer holds a character that Windows refuses, e.g., `?` from a suite name. Such a run had no log file there. The names are the same on every system.
- `run_mode` in the logs is `inventory` for `--inventory-summary`. Text of an option value no longer reaches `argv_summary`.
- Segments and metrics used by a definition are listed in the references even when the tool does not know the kind of node that holds them.

## [1.29.1] — 2026-12-24

### Fixed

- **`--run-summary-json` has the path of the saved snapshot.** `snapshot_path` in each `rsids` row was always `null`, for one suite and for a batch. With `--output -` the summary did not have the path at all. It is still `null` when no snapshot was saved or the suite failed. `output_paths` does not change.

## [1.29.0] — 2026-12-24

### Fixed

- **A degraded capture no longer hides a change.** When the fetch of a family failed in one capture, that family was not compared in the next one either, so a change made in between was never reported. Watch, `--compare-with-prev` and `--trending-window` now look past such a capture when the current one is healthy. `baseline_skipped` lists it. In `--watch`, the first healthy cycle can report again a change from the degraded cycle.
- **An unreadable `.notion_pages.json` is an error.** The tool read such a file as empty, made a new page for each suite and then replaced the file, which lost every recorded page ID. The run now exits 15 before it calls Notion, and leaves the file as it is.
- **One suite that cannot be written no longer ends a batch.** A name that is not valid Unicode stopped the whole run with a traceback. The suite is now a failure with `OutputError`, and the batch goes on.
- **`--git-push` works after `git remote add origin <url>`.** The first push failed because the branch had no upstream. It now sets one.
- **A hand-made file such as `baseline.json` is no longer read as the latest snapshot.** This applies to `@latest`, `@previous`, `--compare-with-prev` and `--watch`. A file whose name holds an impossible date no longer stops `--trending-window` or `--keep-since`.
- **Quality flags are rejected where no audit runs.** `--quality-report`, `--quality-policy` and `--fail-on-quality` were ignored with `--compare-with-prev`, `--trending-window`, `--interactive`, `--list-snapshots` and `--prune-snapshots`, so a gate looked like it passed. These combinations now exit 2.
- **`--watch-threshold` above 1 reports slow drift.** Each cycle was compared only with the one before it, so small changes that never reached the threshold in one cycle were never reported. Watch now keeps the same baseline until the changes add up to the threshold. `baseline.captured_at` in the event names the snapshot used. The thresholds 0 and 1 work as before.
- **`scopes` can be a JSON list** in `config.json`, a profile and a `--config` file, as in `cja_auto_sdr`. Before, the list was sent to Adobe as text that it rejects.
- `--profile-add` does not show the secret while it is typed on a terminal.
- `--compare-with-prev --agent-mode` works with `--format console`, as `--diff` does.
- `--stats` and `--inventory-summary` print an error and exit 13 when a suite cannot be found while they count. Before, they stopped with a traceback.
- `--profile-list` leaves out a folder that has no `config.json`.
- Ctrl+D at a confirmation prompt counts as no.
- Bash completion completes file names. In a git commit message, a long family name no longer runs into its counts.
- `run_mode` in the logs is `watch`, `trending` or `compare` for those commands. It was `single` or `batch`. Their log files are now named `SDR_Run_<time>.log`, as documented.

### Changed

- **Fewer API calls.** `--watch` loads the virtual report suite list once per cycle, and not once per suite. One name that matches several suites loads it once. `--stats` and `--inventory-summary` make one report suite call in total, and not one more per suite.
- **JSON and Ossie reports follow your umask, as the other formats do.** They were written with mode 0600, so another user or a build step could not read them, and a rewrite reset the mode. This also applies to list output files and `.notion_pages.json`. Snapshots and profiles are still written with mode 0600.
- The help and docs for `--enable-cache` say that the cache normally gets no hits within a run.

## [1.28.0] — 2026-12-22

### Added

- **Definition outputs list the dimensions that they use.** Each segment and calculated metric has a new field `dimension_references`, e.g., for an eVar or a prop. It is the last column in Excel, CSV, Markdown and HTML, and a list in JSON. The references appendix has a row for each one, with the kind `dimension`. Before, only metrics and segments were listed, so an eVar that a segment uses looked unused. Snapshots and diffs do not change.

### Fixed

- **Saved segments in a formula or a segment are listed.** Adobe writes them as `segment-ref`, which the tool did not read. They are now in `segment_references` and in the references appendix.

## [1.27.1] — 2026-12-09

### Changed

- **Dependabot follows version 1 of the Dependabot standard.** Only minor and patch updates of `ruff`, `pytest`, `pytest-cov` and `pytest-xdist` can merge with no person, and only when the shared review script allows it. The groups are now `dev-minor-and-patch`, `runtime-minor-and-patch` and `actions-minor-and-patch`. `uv` updates run on Monday after a wait of 4 days, and GitHub Actions updates run on Wednesday after a wait of 7 days. Before, the tool group took patch updates only, and every update ran on one day with no stated wait. The review script is now a copy of the shared one. It also checks that Dependabot made every commit and that each new file is at least 3 days old on PyPI. The auto-merge workflow only starts for `dependabot/uv/` branches. `docs/DEPENDABOT_AUTOMATION.md` describes the rules.
- **The tool requires `aanalytics2` 0.5.7 or later.** Before, it allowed 0.5.5 and later. Releases before 0.5.7 required `mcp`, `pytest` and `pathlib`, which the tool never uses. In 0.5.7 they are optional. In this repo's lock file, the move to 0.5.7 removed 18 packages, e.g., `mcp`. Before, a person who already had 0.5.5 or 0.5.6 kept it when they upgraded `aa-auto-sdr`, and kept those packages too. They now get 0.5.7.

### Fixed

- **Every workflow pins uv.** Every `setup-uv` step now installs uv 0.13.6, as the Dependabot standard asks. Before, seven steps used the newest uv. A test checks each workflow.
- **The release workflow builds the package with no development packages.** The `build` job used to install every development package and extra, and it ran lint, tests and the wheel smoke test. Now a `checks` job runs lint, the lockfile and version checks, and the tests. The `build` job runs the tag checks, because no development package is installed there. It syncs only the new `build` group, which holds `hatchling`, and builds with `uv build --no-build-isolation`. A `check-dist` job then checks the file hashes, the README links and the wheel install. `publish` needs `build` and `check-dist`. The built files are the same as before.

## [1.27.0] — 2026-12-08

**This release can change which credential the tool uses.** It applies Level 3 of the Adobe credentials standard, which makes the credential lookup strict. A setup that worked before can now stop with an error, or use another source. Releases 1.26.0 and 1.26.1 printed a notice or a warning in each of these situations, and those messages named this release. Run `aa_auto_sdr --config-status` to see what the lookup finds.

### Changed

- **A source that holds only some of the four credential fields is an error.** The lookup uses the first source that holds any of `org_id`, `client_id`, `secret` and `scopes`. When the environment variables, `.env` or `config.json` hold some of them and not all, the run stops with exit 10 and the code `partial_source`, and the error names the missing fields. Before, the tool skipped that source with the notice `partial_source_skipped` and went on to the next one. To fix it, set the missing fields in that source, or remove the fields that it sets. `--config-status` still lists the sources below the partial one.
- **A value in `.env` is read as written.** The tool no longer fills in `${NAME}` from the environment or from another line of the file. Before, it filled the value in and printed the notice `dotenv_value_replaced`. When a credential field in `.env` holds `${`, the tool prints the warning `dotenv_value_read_as_written`, which names the field and never a value.
- **Only the upper-case names are read in `.env`.** The tool reads `ORG_ID`, `CLIENT_ID`, `SECRET` and `SCOPES`. A name in another case, e.g., `secret`, is not read. Before, the tool read it and printed the notice `variable_name_case`. The tool prints the warning `dotenv_name_not_read`, which names the name as written in the file.
- **A profile folder whose name breaks the profile name rule is not read.** Before, the tool read such a folder with a warning and refused only to write into it. Every command that names it now exits 10 with `invalid_profile_name`, before sign-in. The error gives the command that renames the folder, and renaming keeps the credential and the snapshots.
- **A credential error and a notice have a fixed form on stderr.** An error that stops the credential lookup is printed as `Error [code]: message`, e.g., `Error [partial_source]: ...`. A notice is printed as `Notice [code]: message`. Before, they started with `error:` and `notice:`. Under `--output -` the error line comes first and the JSON error envelope follows on the last line of stderr. The form is the advice of the credentials standard for lines on stderr. With it, a tool that runs `aa_auto_sdr` as a child process and hides its stderr, e.g., sdr-grader, can show the reason a run stopped.
- **The Notion settings are read from `.env` in the working folder.** `NOTION_TOKEN`, `NOTION_PARENT_PAGE_ID`, `NOTION_REGISTRY_DATABASE_ID` and `NOTION_REGISTRY_COMPANY` still come from the environment first. Before, the tool then searched for `.env` from the folder of the installed package upward, and loaded the file into the environment. It now reads `.env` in the working folder only, as written, and does not load it into the environment. A `.env` that sat above a source checkout and not in the working folder is no longer read.
- `known-differences.json` lists no difference from the credentials standard. The cases of the standard that were listed there now run and pass.

### Removed

- The notices `partial_source_skipped`, `dotenv_value_replaced` and `variable_name_case`, and the warning `profile_name_breaks_rule`. The situations they announced are now handled as described above.

### Added

- `--format ossie` writes a report suite as an [Apache Ossie](https://github.com/apache/ossie) semantic model, plus a portability report. Apache Ossie is a vendor-neutral specification for semantic models. The tool follows one pinned commit of it, at version `0.3.0.dev0`. This first version is description only. The model holds Adobe IDs and Adobe definitions for AI agents and other tools, and no SQL.
  - The format writes two files next to the other outputs, `<RSID>.ossie.json` (the model) and `<RSID>.ossie.portability.json` (the report). The model file is JSON, which is an accepted Ossie form, and a YAML parser reads it as it is. YAML output may be added later.
  - Dimensions are written as fields, metrics as dataset metrics, and calculated metrics as model metrics. Segments, virtual report suites, classification datasets and all Adobe-only properties are under `nonportable_extensions` with the vendor name `ADOBE_ANALYTICS`.
  - The report is the `ossie_portability` input of sdr-grader. It has one row for every dimension, metric, calculated metric and segment, with an outcome from the Apache Ossie portability vocabulary and a reason. A component that has an ID and is left out always has a row.
  - `ossie` is not part of `all`, `reports`, `data` or `ci`. It works for generation, `--batch` and `--render-from`. `--output -` is rejected with exit 15, because the format writes two files.
  - The same capture gives the same bytes. The files have sorted keys, no time other than the capture time, and no NaN or Infinity.
  - There is no new runtime dependency. The Apache Ossie Python package and `jsonschema` are development dependencies, used only by the tests.
  - See [`docs/OUTPUT_FORMATS.md`](docs/OUTPUT_FORMATS.md#apache-ossie-format).

## [1.26.1] — 2026-11-30

This patch release fixes the findings of a review of 1.26.0. It changes no
lookup result and no exit code. The tool uses the same credential as in
1.26.0 in every case. What a user can see that is new:
- The notice `variable_name_case` for a credential name in `.env` that is
  not upper case.
- The warning `empty_config_ignored` for `--config ""`.
- Codes for two warnings in the config check JSON that had `"code": null`.
- The config check JSON for `--profile` with `--config` and `--format json`.
- The scopes as given in the text form of `--config-status`.

### Correction to 1.26.0
- The 1.26.0 entry says that the tool meets Levels 1 and 2 of the Adobe
  credentials standard. Two Level 1 and 2 rules are still open:
  - Rule L1.4. A profile folder that already exists under a name that breaks
    the profile name rule is still read, with a warning. Release 1.27.0 will
    refuse to read it. `known-differences.json` lists this rule.
  - Rule L2.2. The tool reads the credential names in `.env` in any case. The
    next item says more. `known-differences.json` now lists this rule too.

### Behavior changes
None of these changes which credential the tool uses or any exit code.
- The tool reads the four credential names in `.env` in any case, e.g.,
  `secret` for `SECRET`. A later line such as `secret=...` replaces the value
  of `SECRET`, and a `.env` with only lower-case names wins over a different
  `config.json`. This release keeps that result. It now prints the notice
  `variable_name_case` when a name that is not upper case gave a credential
  field a value that the upper-case name would not give. The notice names the
  names as written in the file and never a value. Release 1.27.0 will read
  only `ORG_ID`, `CLIENT_ID`, `SECRET` and `SCOPES` in `.env`, so in this case
  it will use a different credential or none. Names in the environment are
  not affected. On Linux and macOS the tool reads only the upper-case names
  there, and on Windows the system treats them in any case.
- `--config ""` is still ignored, and the lookup goes on as if `--config` was
  not given. The tool now prints a warning with the code
  `empty_config_ignored` that says so.
- `--config-status --format json` and `--show-config --format json` with both
  `--profile` and `--config` now print the config check JSON on stdout, with
  the problem `profile_and_config_both_given`. The error line on stderr and
  exit code 2 stay as they were.
- The text form of `--config-status` shows the scopes as given. Before, it
  removed spaces and empty items from the list it showed. The JSON form
  already showed the scopes as given, and the tool always sent them to Adobe
  as given.

### Fixed
- Every warning in the config check JSON now has a text `code`, as the shared
  shape of the config check needs. Two warnings had `"code": null`. These are
  the codes of the warnings. The last three are codes of this tool, because
  the standard has no code for them:
  - `file_readable_by_others`, as before.
  - `dotenv_unreadable` for a `.env` file that cannot be read or is not UTF-8.
  - `profile_name_breaks_rule` for a profile that is read under a name that
    breaks the profile name rule.
  - `empty_config_ignored` for `--config ""`.

### Tests
- The copy of the shared cases of the credentials standard is from a newer
  commit. Its codes file now holds the notice code `variable_name_case` and
  three other new notice codes that this tool does not print.

## [1.26.0] — 2026-11-29

This minor release brings the tool to Levels 1 and 2 of the Adobe credentials
standard, version 1. The standard is shared by the Adobe Analytics and
Customer Journey Analytics tools. It says how a tool finds, checks, shows and
protects an OAuth Server-to-Server credential. The tool now prints a notice
where release 1.27.0 will act differently. `known-differences.json`
in the repository root lists the rules the tool does not meet yet.

The lookup order is the same as before. If you did not have the `env` extra
installed, two situations now give a different credential, because
`python-dotenv` is now a required dependency. They are listed first under
"Behavior changes".

### Behavior changes
- `python-dotenv` is now a required dependency, so the tool reads a `.env`
  file in the working directory on every install. Before, it read the file
  only when you had installed the `env` extra. If you did not have the extra,
  the tool now uses a credential in a different way in these situations:
  - You have no profile selected and no complete set of environment
    variables, and the working directory holds a complete `.env` and a
    complete `config.json` with different values. The tool used
    `config.json`. It now uses `.env`, as it already did with the extra, and
    prints a notice that says so. To keep using `config.json`, remove the
    four credential lines from `.env` or pass `--config config.json`.
  - The same situation with a complete `.env` and no complete `config.json`.
    The run used to stop with exit 10. It now uses `.env`.

  Without the extra, you can also see these new lines on stderr about a
  `.env` file in the working directory. They do not change the credential
  or the exit code.
  - A notice when `.env` holds some of the four fields and not all of them.
    The tool skips the file, as before.
  - A notice when the tool fills in `${NAME}` in a credential field of
    `.env`.
  - A warning when other users of the computer can read `.env`.
  - A warning when `.env` cannot be read or is not UTF-8. The tool skips the
    file.

  Setting `PYTHON_DOTENV_DISABLED=1` does not bring back the old result for
  the Adobe credential. The tool reads `.env` with a python-dotenv call that
  this variable does not affect. For the Notion variables in the next item,
  `PYTHON_DOTENV_DISABLED=1` stops the tool from loading `.env` only when
  python-dotenv 1.2.0 or later is installed. The tool accepts python-dotenv
  1.0.0 and later.
  The `env` extra is now empty and stays, so `pip install aa-auto-sdr[env]`
  still works.
- A Notion run (`--format notion`, `--push-to-notion` and the other
  `--notion-*` commands) now reads `NOTION_TOKEN` and the other Notion
  variables from a `.env` file with or without the `env` extra. Before, it
  did so only with the extra, and without it such a run stopped when the
  variables were only in `.env`. The search for this file is the same as
  before. It starts inside the installed `aa_auto_sdr` package and goes up
  through the parent folders. It does not start in the working folder. So it
  finds a `.env` only in a folder above the place where the package is
  installed, e.g. the top folder of a source checkout that holds the virtual
  environment.
  The file is loaded into the environment after the Adobe
  credential lookup has run, so it does not change which Adobe credential the
  run uses. When that file cannot be read, or is not UTF-8, the run prints a
  warning, skips the file, and goes on.
- A `.env` file that cannot be read, or that is not UTF-8, used to stop the
  run with exit 10 when the `env` extra was installed. The tool now prints a
  warning, skips the file, and goes on to `config.json`.
- A profile name now holds letters, digits, dots, underscores and hyphens
  only. It starts with a letter or a digit, and it is 64 characters or fewer.
  Every command that reads or writes a profile checks the name first.
  `--profile-add` and `--profile-import` used to accept other names, e.g.,
  a name with a space, and now refuse them for a new profile. `--profile`,
  `AA_PROFILE`, `--profile-test` and `--profile-show` used to accept a name
  with a path in it, e.g., `../other`, and now exit 10. A profile that
  already exists under a name that breaks the rule is still read, and the
  tool prints one warning. The next item says what the tool no longer
  writes into such a profile.
  The name is also checked before the tool builds a snapshot folder path from
  `--profile`, so `--profile ../other --list-snapshots` now exits 10. A run
  that writes its result to stdout (`--output -` or `--agent-mode`) gets this
  error as the JSON error envelope on stderr, like its other errors.
- The tool no longer writes into a profile folder that already exists under
  a name that breaks the profile name rule, e.g., `my prod`, `_x`, or a name
  of 65 characters. Before, it wrote into such a folder.
  These commands now exit 10 with `invalid profile name`, and they write
  and delete nothing:
  - `--profile-import NAME FILE --profile-overwrite`, which rewrote
    `config.json`, and `--profile-add NAME`.
  - A run with `--profile NAME` and `--snapshot`, `--auto-snapshot`,
    `--git-commit`, `--watch` or `--prune-snapshots`. A dry run of one of
    these is refused too, so that it ends the same way as the real run.
    These runs stop before the tool signs in or fetches anything.
  These still work, with one warning: the credential lookup, `--profile-show`,
  `--profile-test`, and the reads of snapshots and baselines, e.g.,
  `--list-snapshots`, `--diff` and `--compare-with-prev`. A plain report run
  with `--profile NAME` or `AA_PROFILE` still works, because it writes
  nothing into the profile folder. A snapshot run with `--snapshot-dir`
  still works too, because its snapshots go to that folder.
  The warning says that release 1.27.0 will refuse to read such a profile as
  well. The warning and the error both give the command that renames the
  folder to a name that keeps the rule. Renaming the folder keeps the
  credential and the snapshots. Then use the new name with `--profile` or
  `AA_PROFILE`. On macOS and Linux the command looks like this:
  ```bash
  mv "$HOME/.aa/orgs/my prod" "$HOME/.aa/orgs/my-prod"
  ```
  On Windows the tool prints a PowerShell command of this form:
  ```powershell
  Move-Item -LiteralPath 'C:\Users\me\.aa\orgs\my prod' -Destination 'C:\Users\me\.aa\orgs\my-prod'
  ```
- `--profile-test ""` and `--profile-show ""` used to print the usage text and
  exit 2, and `--profile-test "" <RSID>` used to skip the test and generate
  the SDR. An empty name now exits 10 with `invalid profile name`, and an
  extra report suite argument exits 2.
- The log and the error messages now replace the whole value after
  `client_secret=` and `access_token=`. Before, the replacement stopped at
  the first character that was not a letter, a digit, `.`, `_` or `-`, so
  the rest of a value with a character such as `+` stayed in the text.
- The client ID is now masked the same way everywhere: the first 4
  characters, `****`, and the last 4 characters, e.g., `aaaa****4444`. A
  client ID of 8 characters or fewer is shown as `****`. `--show-config`,
  `--config-status` and `--profile-show` used to print `aaaa…4444`, and they
  printed a short client ID in full. The debug log used to hold the first 8
  characters under `client_id_prefix`. It now holds the masked form under
  `client_id_masked`.
- `--show-config`, `--config-status` and `--profile-show` now print a
  `secret:` line that shows `****` when the secret is set. `--show-config`
  also prints the scopes. `--config-status` also prints the source with its
  file path, and the missing fields of a source it skipped as partial.
- `--profile-test` now prints two more lines before `PASS` or `FAIL`: one
  for sign-in and one for the company check. It makes its own token request
  to Adobe's sign-in service first, and runs the company check only when
  sign-in worked. The `PASS` line and the `FAIL [config]`, `FAIL [auth]` and
  `FAIL [api]` lines keep their form. The next items list the cases where
  the label or the exit code changed. The token request does not follow a
  redirect, so the secret is never sent to another address. A redirect
  answer is reported as `unreachable`, with `FAIL [auth]` and exit 11. When
  no answer comes at all, the code is `unreachable`, with `FAIL [api]` and
  exit 12. When Adobe's sign-in service answers HTTP 429 or a 5xx, the code
  is `sign_in_failed`, whatever the body says, with `FAIL [auth]` and exit
  11. The message then says "Adobe's sign-in service answered HTTP 503. The
  cause can be at Adobe, e.g., a rate limit or a fault. Wait a few minutes
  and try again." and gives Adobe's own text after "Adobe said:". A message
  from Adobe or from the SDK is printed with the secret removed and the
  client ID masked. The same holds for the sign-in error of every other
  command.
- The company check of `--profile-test` now reads the HTTP status of the
  answer from Analytics discovery. Before, the SDK hid the status, so every
  answer without a company list gave the message "No companies visible to
  these credentials", `FAIL [auth]` and exit 11. Now these answers act like
  this:
  - HTTP 401 or 403, or an answer with no company, gives the new "no
    Analytics company" message, `FAIL [auth]` and exit 11.
  - HTTP 429 or a 5xx that is still there after the retries, another 4xx,
    or HTTP 200 with an answer that the tool cannot read now gives
    `FAIL [api]` and exit 12. The message names the HTTP status, or says
    that the tool could not read the answer. A 429 or a 5xx is retried as
    `--max-retries` says.
- Every other command that talks to Adobe now makes the same company check
  as `--profile-test` and reads the HTTP status of the answer. This covers a
  report run, a batch run, `--watch`, `--format notion`, `--interactive`,
  `--list-reportsuites` and the other `--list-*` commands,
  `--describe-reportsuite`, `--stats` and `--inventory-summary`. Before,
  these commands found the company through the SDK, which hid the status. So
  every answer without a company list gave `auth error:` with the message
  "No companies visible to these credentials" and exit 11. Now these answers
  act like this:
  - HTTP 401 or 403, or an answer with no company, gives `auth error:` with
    the new "no Analytics company" message and exit 11.
  - HTTP 429 or a 5xx that is still there after the retries, another 4xx, or
    HTTP 200 with an answer that the tool cannot read now gives exit 12. The
    line on stderr starts with `api error:`. It names the HTTP status, or
    says that the tool could not read the answer.
  - The tool now retries a 429 or a 5xx as `--max-retries` says, after the
    SDK's own retries. Before, it did not retry these answers.
  - An answer whose first company has no `globalCompanyId` now gives exit 12
    as an answer that the tool cannot read. Before, it gave exit 11 with
    "getCompanyId() returned a record with no globalCompanyId field".
  - No answer, e.g., a failed connection, still gives `api error:` and
    exit 12.

  A report run with `--output -` prints the JSON error envelope on stderr.
  For the answers that now give exit 12, the envelope has `"code": 12` and
  `"type": "ProductCheckFailedError"`. Before, it had `"code": 11` and
  `"type": "AuthError"`. Two errors with exit 11 also have a new `type`.
  The "no Analytics company" error has `"type": "NoCompanyAccessError"`.
  The sign-in error when Adobe gives no access token has
  `"type": "NoAccessTokenError"`. Before, both had `"type": "AuthError"`.
  The code is still 11. In the
  JSON log (`--log-format json`,
  also set by `--agent-mode`), these answers now give one ERROR record
  `company_check_failed`. HTTP 401 and 403 give the `auth_failure` record
  with the reason `discovery_refused`, where they gave the reason
  `no_companies` before. The reason `missing_global_company_id` is no
  longer used.
- In the company check of `--profile-test`, the SDK asks Adobe's sign-in
  service for a token again. When Adobe answers but gives no token, the run
  now ends with `FAIL [api]` and exit 12. Before, it ended with
  `FAIL [auth]` and exit 11. The code in the JSON is `product_check_failed`,
  and the message starts with "The tool could not sign in again for the
  company check." When no answer comes, the run still ends with
  `FAIL [api]` and exit 12, and the code is `unreachable`. The other
  commands still give `auth error:` with exit 11, or `api error:` with
  exit 12, as before.
- Text that a message takes from Adobe or from the SDK is cut to 200
  characters after any secret is removed. The tool's own words around that
  text do not count toward the limit. The "auth bootstrap failed at ..."
  message of every command now cuts the text of the SDK or network error to
  200 characters. Before, it was not cut.
- When the credential sees no Analytics company, every command now prints
  the same message: "Sign-in worked, but this credential sees no Analytics
  company. In the Adobe Admin Console, add the credential's technical account
  to an Analytics product profile." The exit code is still 11.
- When no credential is found and a source held some of the four fields,
  the error now also names that source and its missing fields.
- A new profile folder is created with mode 0700. This covers `~/.aa`,
  `~/.aa/orgs` and the profile folder, when the tool creates them. A folder
  that already exists keeps its mode. The profile file was already written
  with mode 0600.

### Added
- `--config <path>` reads the credential from a JSON file at any path. It
  beats `AA_PROFILE`, the environment variables, `.env` and `config.json`.
  Giving `--config` together with `--profile` or `--profile-test` is an error
  (exit 2).
- `--format json` on `--show-config` and `--config-status` prints the config
  check as JSON, with `"schema": "adobe-credentials/v1/config-check"`. It
  lists every source that held a value, the masked client ID, `secret_set`,
  the scopes, the problems, the notices and the warnings. A problem has a
  code, e.g., `file_unreadable` or `no_credential`. A credential file that
  the tool cannot use has the code `file_unreadable`. This covers a
  `--config` file that does not exist, and a profile, a `--config` file or a
  `config.json` that is not valid JSON or does not hold one JSON object. The
  JSON of `--profile-test` uses the same codes. There is no `secret` key.
  With `--profile` or `--config`, the list also holds the profile of
  `AA_PROFILE` as a source that was not used. These commands had no JSON
  output before. They print JSON only when `--format json` is on the command
  line, so `--agent-mode` alone leaves their text output as it is.
- `--format json` on `--profile-test` prints the live test as JSON, with
  `"schema": "adobe-credentials/v1/live-test"`. It holds a `sign_in` result
  and a `product_access` result. A failed result has one of these codes:
  - `bad_client_id`
  - `bad_secret`
  - `scopes_rejected`
  - `sign_in_failed`
  - `no_product_access`
  - `product_check_failed`
  - `unreachable`

  In `product_access`, `no_product_access` means that Analytics answered that
  the credential has no access. `product_check_failed` means that Analytics
  answered, but the answer shows neither access nor missing access.
  `unreachable` means that no answer came.
- Notices and warnings about the credential lookup. Each is one line on
  stderr that starts with `notice:` or `warning:`. Each is printed once per
  run, never goes to stdout, and never changes the exit code.
  - A notice when `.env` and `config.json` in the working directory hold
    different complete credentials. The run uses `.env`.
  - A notice when the environment variables, `.env` or `config.json` hold
    some of the four fields and are skipped. The notice names the missing
    fields. Release 1.27.0 will stop with an error here.
  - A notice when the tool fills in `${NAME}` in one of the four credential
    fields in `.env` with the value of a variable. The notice names the
    field and never shows the value. The tool still fills in the value.
    Release 1.27.0 will read it as written. In the JSON of
    `--config-status` and `--show-config` the notice has the code
    `dotenv_value_replaced`.
  - A warning when a credential file can be read by the group or by other
    users, with the `chmod 600` command that fixes it. The check is skipped
    on Windows.
- A debug log line for each key in a JSON credential file that the tool
  does not know. `sandbox` is accepted and ignored.
- `--config` is in `--help` and in the bash, zsh and fish completions.

### Fixed
- `.env.example` said that `AA_PROFILE` overrides `--profile`. The flag has
  always beaten the variable, and the file now says so. It also no longer
  says that you must install `python-dotenv`.

### Tests
- The shared cases of the Adobe credentials standard are copied into
  `tests/standard_cases/` and run by `tests/test_standard_cases.py`. The
  cases listed in `known-differences.json` must fail, and every other case
  must pass. The copy is of commit 7198243 of the standard, which has 89
  cases. The check that no secret is in the output looks for every run of
  4 characters of the secret. The made-up secrets share no text with the
  labels that the tool prints.
- `tests/core/test_credentials_lookup_pins.py` pins which source wins the
  lookup. It was written before the lookup code changed and passes
  unchanged after it.
- Every test now runs with the credential variables cleared, and with a
  temporary home and working folder, so no test reads a real profile or a
  real `config.json`.

## [1.25.0] — 2026-11-11

This minor release ships the fixes from the repository review that change
what a user or a script can see. Each change is listed under "Behavior
changes" with the old and the new behavior. No new exit codes and no new
dependencies. One flag that already worked as the first argument,
`--notion-print-database-schema`, is now a normal flag. The Excel writer is
also about 1.7 times faster.

### Behavior changes
- A report suite identifier that starts with two hyphens, such as
  `aa_auto_sdr "--completion bash"`, used to be looked up as a report suite
  name after sign-in, and the run exited 13. It now exits 2 before any
  credential or network work. An identifier with one leading hyphen is still
  accepted.
- `--git-commit` with `--format json --output -` used to save the snapshot
  and never commit it, and `--git-push` and `--git-message` were ignored. The
  snapshot is now committed after the SDR JSON is written to stdout. A failed
  git step exits 16 with one JSON error envelope on stderr, where it used to
  exit 0.
- `--watch` used to accept `--dry-run`, `--auto-prune`, `--keep-last`,
  `--keep-since`, and `--run-summary-json` and then ignore them. Each of these
  now exits 2 before sign-in.
- `--auto-prune` with no keep rule used to fetch from the API and write every
  output, and then exit 10. It now exits 10 with the same message before
  sign-in and writes nothing. Because this check runs first, a run that also
  has another problem, such as an unknown format or a report suite that is
  not found, now exits 10. The check is skipped under `--dry-run`.
- `--interactive` used to print its selection prompt and the "(no report
  suites visible)" line to stdout, so `RSIDS=$(aa_auto_sdr --interactive)`
  captured the prompt. Both now go to stderr.
- `--prune-snapshots` used to print its refusal to stdout. It now goes to
  stderr. When you answer no at a terminal, it now says
  `aborted; no snapshots were deleted`.
- `--list-segments`, `--list-calculated-metrics`, and
  `--list-classification-datasets` used to show the `rsid` column twice in
  CSV and table output when a name matched several report suites. They now
  show it once. JSON output is unchanged.
- `--notion-prune-orphans --yes` used to exit 0 even when every archive call
  failed. It now exits 15 when any archive call fails.
- `--profile-add` used to print a traceback on Ctrl+C, and to save empty
  answers. It now exits 130 on Ctrl+C and exits 10 on an empty answer, and
  writes nothing in either case.
- `--profile-add` and `--profile-import` used to accept names that write
  outside the profile's own folder, such as `../../escape` or `a/b`. A name
  that is empty, is `.` or `..`, or contains `/` or `\` now exits 10.
- A listing of more than 1,000 report suites or virtual report suites used to
  lose a page without any error when that page came back as an error. The
  listing is now retried. If the page keeps failing, listings and name
  resolution exit 12, and SDR generation records virtual report suites as
  degraded.
- A segment or calculated metric whose `definition` is not an object, or a
  listing row that is not an object, used to end the run with a traceback and
  exit 1. It now exits 12, or gives a degraded classifications section.
- A component whose `name` Adobe returns as null used to be written as the
  text `None`, or `nan`. It is now written as its id. Null `rsid`, `type`, and
  `polarity` use the default the tool already used when the field is absent.
  A `--diff` between a snapshot from before the upgrade and one from after
  shows each such row as modified once.
- A report suite row with a blank rsid is now skipped during name matching.
- The `run_start` log record used to include the value of a `--opt=value`
  flag. It now logs the flag name only.
- `--output stdout` used to switch on `--quiet` while writing a file named
  `stdout.json`. Only `-` means stdout now.
- A batch run summary that could not be written used to name a hidden staging
  file in its error. It now names the path you gave.
- In `--format pr-comment`, a line break in a component name could close a
  block or start a heading. It is now a space. A block that alone was larger
  than the 60K cap used to be dropped whole. The comment now keeps as many
  whole items as fit.
- With pandas 2.x installed, Excel header rows used to be bold with borders,
  because pandas 2 styled them. They are now plain on every pandas version,
  as they already were with pandas 3. A cell longer than 32,767 characters now
  also gives the "Cell contents too long" warning on pandas 2.x, as it already
  did on pandas 3.

### Fixed
- `--notion-print-database-schema` now works in any argument position and is
  listed in `--help` and the shell completions.
- `--watch --keep-last 0` is rejected like any other `--keep-last` value.

### Changed
- The Excel writer writes worksheets with `xlsxwriter` directly instead of
  through pandas. It is about 1.7 times faster, for example 1.1 s to 0.65 s
  at 2,000 components per family. The workbook is unchanged apart from the
  pandas 2.x header style above. The Excel writer no longer imports pandas.

### Documentation
- `--explain-exit-code 16` now covers git commit and push failures.
- `AGENTS.md` and `docs/CLI_REFERENCE.md` describe each behavior change above.

## [1.24.10] — 2026-11-11

This patch ships the safe fixes from a review of the whole repository. No
new flags, no changed defaults, and no changed exit codes on any path that
worked before. Two of the fixes are for Windows.

### Fixed
- `--git-commit` now reads git output as UTF-8 on every platform. Before,
  when the snapshot folder path had a non-ASCII character (for example
  `C:\Users\José\...` on Windows), the first commit worked and every later
  commit failed with `GitInitError`.
- `--keep-last` no longer deletes snapshot files whose names are not
  timestamps, and those files no longer take one of the keep slots. This
  matches what `--keep-since` already did and what `docs/SNAPSHOT_DIFF.md`
  describes.
- CSV written to stdout by the list, describe, and inventory commands no
  longer gets doubled carriage returns on Windows. Rows now end with a
  single `\r\n`, so spreadsheet tools no longer show an empty line between
  rows. Output on Linux and macOS is the same as before.
- A parallel batch (`--workers 2` or more) now cancels the queued report
  suites when a worker raises an unexpected error, such as the Notion token
  check. Before, every remaining suite ran before the error appeared.
- `--template` with a merged range over a cell the writer fills now fails
  with an output error (exit 15) that names the sheet and the cell. Before,
  it crashed with `AttributeError`. `--render-from --template` now also
  exits 15 for a writer error instead of printing a traceback.
- `--profile-import <name>` no longer reports "already exists" when the
  profile folder holds only snapshots, for example
  `~/.aa/orgs/default/snapshots/` from a run with no `--profile`.
- `--render-from` now rejects a `quality.summary.verdict` or
  `quality.summary.policy_threshold` that is a non-string value such as
  `3`, with the same error as the other quality checks (exit 1 for SDR
  JSON, exit 16 for a snapshot). Before, `--format csv` crashed with
  `AttributeError` and the other formats rendered the file.

### Changed
- SDR generation and `--describe-reportsuite` reuse the report suite
  listing fetched to resolve the identifier, so each report suite needs one
  fewer API call. A batch of 3 makes 1 listing call where it made 4. Output,
  exit codes, and log events are unchanged, with two narrow exceptions. A
  report suite whose name Adobe returns as null now gets its RSID as the
  name, where it used to get the text `None`. Retry log records for the
  removed call no longer appear.
- `--describe-reportsuite` fetches the virtual report suite listing once
  when a name matches several report suites, instead of once per suite.

### Documentation
- Fixed the `AGENTS.md` auto-prune example, which combined `--keep-last`
  and `--keep-since`. The parser rejects those two together. A new test
  runs the example through the parser.
- Fixed the drift check in `docs/SNAPSHOT_DIFF.md`. Its jq filter always
  errored. The `--diff` examples now put `@previous` before `@latest`, so
  added and removed are no longer swapped. The doc now names
  `report_suite_deltas`, `--reverse-diff`, and the trending `drift` key.
- Corrected statements about how `--compare-with-prev` picks its baseline,
  which commands emit the JSON error envelope, `"quality": null`, the watch
  `snapshot_path`, the CSV `references` file, the ten-sheet workbook, the
  Overflow reasons, the three Notion maintenance modes, and `--profile-test`
  exit 12.
- Template docs now say that template images are kept only when Pillow is
  installed. The docs no longer say that the `completion` extra gives
  dynamic completion.
- `docs/LOGGING_STYLE.md` now documents six emitted records and 11 fields
  that were missing, and corrects several emitter locations and extras.
- The help text for `--snapshot`, `--auto-snapshot`, and `--fail-fast` now
  matches the behavior.

### Internal
- The 1.4 API meta-test now also catches the SDK's own 1.4 entry points.
  The SDK isolation meta-test now allows `aanalytics2` imports only in
  `api/client.py`.
- The logging vocabulary test now fails when a module that logs is neither
  checked nor named as exempt.
- New test pins for `--sample-seed`, the Windows open command, the
  `min-versions.yml` Python list, and every exit code row in `AGENTS.md`.
- CI: the metrics step in `tests.yml` can now reach its warning branch when
  coverage or the test count cannot be parsed.
- Removed two benchmark scripts that no longer measured anything.

## [1.24.9] — 2026-11-01

This patch fixes bugs found in a review of the 1.24.6 to 1.24.8 fixes. Most
of them are places where an earlier fix did not reach a sibling code path.
No new flags and no changed defaults. A few bad inputs that used to run, or
used to crash, now exit 2 before any work.

### Fixed
- Error messages from the tool now hide client secrets and tokens
  everywhere. Before, only the `--output -` error envelope hid them. The
  plain `auth error:` and `api error:` lines on stderr, and the `error`
  field in `--run-summary-json`, showed them as is.
- `--dry-run` with `--output -` now exits 2. Before, it printed its text
  preview to stdout and exited 0, where callers expect only JSON.
  `--agent-mode` alone is not affected.
- Under `--output -`, a failed `--run-summary-json` write no longer prints
  an error envelope with code 15 when the run exits with another code, such
  as 13 or 17. Stderr now holds one envelope, and its code is the exit code.
  The error names your path, not the temporary staging file.
- `--format notion` and `--push-to-notion` now also split a table by size.
  Before, 99 rows of long non-ASCII text made one table larger than Notion's
  500 KB request limit, and an existing page was left blank.
- `--push-to-notion` now exits 15 when it created the page but could not
  save the local page registry, and it prints the page id. Before, it
  crashed with exit 1, and the next run made a duplicate page. A
  `report_suite` or `components` value that is not an object now gets the
  usual payload error and exit 1 instead of a traceback.
- `--diff --format pr-comment` now keeps a changed value with backticks or
  line breaks inside one code span. Before, the rest of the value rendered
  as Markdown and could close the collapsible block or add a heading.
- `--compare-with-prev` with several RSIDs now prints a plain `error: could
  not write` line when a console or markdown file write fails, the same as
  one RSID. Before, it printed a JSON envelope.
- `--max-issues` and `--warn-threshold` now must be 0 or more. Before, a
  negative `--max-issues` dropped the last items, and a negative
  `--warn-threshold` made identical snapshots exit 3.
- `--retry-max-delay` above `86400` (one day) now exits 2. Before, a value
  such as `1e10` crashed on the first retry with `OverflowError`.
- `--quality-policy` now reads a file that starts with a UTF-8 byte-order
  mark, the same as `config.json`. Before, it exited 10.
- `--template` now rejects a workbook with a damaged member and exits 2.
  Before, the workbook passed the check and the run crashed later with exit 1.
- With `--fail-fast`, an identifier that failed and also appears later in
  the list now gets one row. Before, it also got a cancelled row, which
  changed the counts. One case remains: a report suite name after the
  failure still gets a cancelled row when that suite was already generated
  by its RSID.
- `--trending-window` now counts each component id once, the same as
  `--diff`. Before, a snapshot with a duplicated id showed a drop with no
  removals.
- `--list-virtual-reportsuites` no longer shows `nan` for a missing parent
  RSID or id.

### Tests
- The test suite now refuses network connections to hosts that are not
  local. One test ran `--list-reportsuites` without stubbing credentials, so
  a checkout with a `config.json` logged in to Adobe Analytics on every run.

## [1.24.8] — 2026-11-01

This patch fixes crashes and silent failures in logging, file output, CSV
output and Notion publishing. Several paths that ended in a traceback with
exit 1 now exit with a code that already exists. No new flags and no changed
defaults. Output that worked before is byte for byte the same, except that
list CSV cells that start a formula now get a `'` prefix.

### Fixed
- A command no longer crashes when the log file cannot open. Before, an
  identifier with `/` in it, such as `aa_auto_sdr "Acme / Prod"`, or a
  read-only `logs/` folder gave a traceback and exit 1. The tool now replaces
  path separators in the log filename with `_`. If the file still cannot
  open, the run logs to the console only and prints a warning. On Windows the
  tool also replaces `:` in the log filename, so the log is a normal file you
  can see.
- The text log file is now written as UTF-8. Before, Windows used the system
  code page, and a record with other characters printed a `--- Logging
  error ---` traceback.
- A disk-full error while the Excel writer saves now exits 15. In a batch,
  the other report suites continue. Before, the error escaped as a traceback
  with exit 1.
- A failed `--output FILE` write in the `--list-*` and
  `--describe-reportsuite` commands now prints `error: could not write
  <path>: <reason>` and exits 15, the same as `--diff`. Before, it exited 1
  with a traceback.
- `--list-* --format csv` and `--inventory-summary --format csv` now add a
  `'` before a cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage
  return, the same as the SDR CSV writer. Before, a spreadsheet could run that cell as a formula.
- `--format notion` now publishes large report suites. The writer splits the
  blocks into several requests, and each request stays within Notion's limits
  of 1,000 block elements and 500 KB. Before, a suite with about 1,000
  component rows was rejected and left an empty page. We checked the limits
  with a fake Notion client that enforces them, not against live Notion.
- A failed Notion request, such as an error response, a timeout or a network
  failure, now exits 15 with a one-line error. With `--format notion` in a
  batch, the tool records the failed report suite and the others continue.
  `--push-to-notion` also exits 15 now. Before, both exited 1 with a
  traceback. `--explain-exit-code 15` lists this cause.
- `--push-to-notion` now prints a one-line error and exits 1 when the input
  file is binary or its top-level JSON is not an object. Before, it printed a
  traceback.

## [1.24.7] — 2026-10-31

This patch fixes wrong counts, false "removed" diffs and crashes, and it makes
diffs, trending and two report writers faster. Several paths that ended in a
traceback with exit 1 now exit with a code that already exists. No new flags
and no changed defaults. Output that worked before is byte for byte the same.

### Changed
- `--diff`, `--trending-window`, `--compare-with-prev` and `--watch` skip
  components that are the same in both snapshots, so they no longer compare
  each field of those components. Trending over 20 snapshots of a suite with
  about 7,900 components went from 834 ms to 603 ms on Python 3.14, and
  `--diff` went from 72 ms to 61 ms.
- The Markdown writer is about 16 percent faster, and the HTML writer is about
  13 percent faster. The Markdown writer now finds runs of backticks with one
  regular expression, and the HTML writer escapes each table cell once.

### Fixed
- An error response from the classifications endpoint, such as a 403 or 500,
  is now recorded as degraded. Before, the tool saved it as an empty list. The
  next `--diff` then showed every classification dataset as removed, and
  `--watch` reported a false change. A rate-limit or transient error stub is
  retried first.
- The identifier `nan` no longer matches report suites that have no name.
- A failed `--run-summary-json PATH` write now exits 15 instead of 1. Before,
  the run crashed after it wrote every SDR, and auto-prune, `--open` and the
  quality gate never ran. They now run. The exit code changes only when the
  run would otherwise exit 0. Under `--output -`, stderr gets the JSON error
  envelope.
- `--inventory-summary` now counts a report suite once when you list it twice,
  or list it by both its RSID and its name.
- `--fail-fast` now records each cancelled identifier once. Before, a repeated
  identifier added extra "cancelled" rows to the banner counts and the run
  summary.
- `--trending-window` no longer counts one change twice in a series that mixes
  full and filtered snapshots. A point is now left out when a later point has
  the same or an earlier baseline and covers its scope. Series of only full
  snapshots give the same numbers as before.
- `--render-from` now rejects bad values inside a quality block, such as
  `"total": "many"`, instead of crashing. A snapshot exits 16, and SDR JSON
  gets the existing `invalid SDR JSON` message. Values that rendered before,
  such as `"3"`, still render.
- The template writer now writes text such as `#N/A` as text. Before, Excel
  showed it as an error cell.
- `--format excel-template` without `--template` now exits 2 before any fetch,
  with a clear message. Before, it crashed with exit 1 after all the fetches.
- The Markdown heading stays on one line when a report suite name holds a line
  break. Before, the rest of the name could hide the whole page.

## [1.24.6] — 2026-10-31

This patch fixes crashes, wrong exit codes and wrong output, and it makes
JSON output faster. Several paths that ended in a traceback with exit 1 now
exit with a code that already exists. Windows users get the most fixes,
because several commands assumed a UTF-8 console or file encoding. No new
flags and no changed defaults. Output that worked before is byte for byte
the same.

### Changed
- JSON SDR files and snapshot files are written faster. The tool now builds
  the JSON text with one `json.dumps()` call instead of streaming it with
  `json.dump()`. Writing a file of 7,660 components takes about 77 to 83
  percent less time on Python 3.13 to 3.15, and about 5 to 12 percent less
  on 3.11 and 3.12. A JSON SDR run with a snapshot save on Python 3.14 went
  from 339 ms to 182 ms in a test with a stub SDK. The bytes written are the
  same. `benchmarks/json_write.py` reproduces the write-step numbers.

### Fixed
- `--diff --output FILE` now writes UTF-8. On Windows, the `pr-comment`
  format always crashed on its own emoji, and the other formats crashed on
  names that use other alphabets.
- The `--quality-report` file is now written as UTF-8. On Windows, a
  component name in another alphabet crashed the run.
- `git:<ref>:<path>` diff tokens now read the file as UTF-8. On Windows they
  used the system encoding, which showed false name changes. A file that is
  not valid UTF-8 now exits 16 instead of 1.
- On Windows with Python 3.11 to 3.14, output to a pipe or file no longer
  crashes on characters the code page lacks. `--config-status` crashed on its
  own markers, and `--watch` stopped at the first event that held a name in
  another alphabet. When stdout is not UTF-8, the tool now writes each such
  character as a `\uXXXX` escape. Inside JSON that escape decodes to the same
  character, so `--agent-mode` and watch output stay valid JSON.
- A failed write for `--diff --output` or `--trending-window --output` now
  exits 15 instead of 1. The old file is still kept.
- A corrupt `--template` workbook is now rejected before the run starts, with
  exit 2. Before, it crashed in the middle of the run with exit 1, and a
  batch stopped with no summary.
- Values that are too large are now rejected instead of crashing:
  - `--trending-window`, e.g., `5000000w`, exits 2.
  - `--keep-since` exits 10, even with `--dry-run`.
  - `--watch --interval`, e.g., `3000000d`, exits 2 before the first cycle.
  - `--max-retries` of 1024 or more no longer overflows the backoff math.
- `--retry-base-delay` and `--retry-max-delay` now reject `nan` and `inf`
  with exit 2. Before, `nan` was accepted and the first retry crashed.
- With `--output -`, stdout now holds only the SDR JSON. The "wrote run
  summary" notice for `--run-summary-json PATH` now goes to stderr. A name
  that matches more than one report suite now prints the JSON error
  envelope, and its message lists the candidates.
- The JSON error envelope now hides secrets such as an `Authorization`
  header, the same way log records and watch events do.
- `--diff` now keeps the first row when an older snapshot repeats a component
  id, as the builder does. Before, those snapshots showed a false
  modification.
- Console-format `--diff` and `--compare-with-prev` output files no longer
  contain color codes when you run the command in a terminal.
- On Windows, a diff token such as `C:/snaps/user@corp/demo.json` is now read
  as a path.
- Markdown tables stay intact when a cell holds a carriage return or a
  backtick.
- The batch run summary now records `quality_verdict`.
- `--render-from` now rejects a malformed quality block with a clear error
  instead of a traceback.
- `--config-status` now marks the same credential source the tool uses when
  an env var holds only spaces.
- `config.json` and profile files saved as UTF-8 with a byte-order mark, as
  Windows PowerShell 5 saves them, now load. `--profile-import` accepts them
  too.
- `--profile-show` no longer crashes when `client_id` is null or a number.
- `docs/CONFIGURATION.md` no longer says that spaces in `SCOPES` are removed.
  The tool sends the value as written, so write it without spaces after the
  commas.

## [1.24.5] — 2026-10-30

This patch corrects two dependency floors so that every version the package
accepts actually works. No code changes, no new flags, and no changed
defaults. An install that already has current versions of these packages is
unaffected.

### Fixed
- `requests` now needs 2.32.4 or later instead of 2.0. The old floor let an
  environment keep a release that fails at import on every supported Python
  (`ImportError: cannot import name 'MutableMapping' from 'collections'`), so
  the tool crashed at startup. Releases before 2.32.4 also carry published
  security advisories, the latest being a `.netrc` credential leak.
- `aanalytics2` now needs 0.5.5 or later. Every 0.5.4 release is yanked on
  PyPI, so 0.5.5 was already the lowest version pip would install. The new
  floor states that directly and drops the exclusion of 0.5.3, which it
  already rules out.

## [1.24.4] — 2026-10-28

This patch fixes crashes on unexpected data and cleans up which stream
messages go to. A network failure while signing in, an odd response from
Adobe Analytics, or a damaged snapshot file now gives a typed exit code
instead of a traceback. Error messages from the discovery, inspection, and
snapshot commands now go to stderr, so stdout holds only the payload a
script asked for. A sampled batch preview now lists the report suites the
real run would generate, and a parallel batch reports its results in input
order. No new flags and no changed defaults.

### Fixed
- Wrong credentials now exit 11 with a message naming what to check. Before,
  the run ended with a traceback and `TypeError: string indices must be
  integers`. When Adobe does not return an access token, the SDK's token
  helper returns a JSON string instead of a dictionary, and the next line
  indexes that string. Sign-in exchanges a token twice, and both exchanges
  now report the same way.
- A network failure while signing in now exits 12. Before, it ended the run
  with a traceback. The whole bootstrap is covered, not just the company
  lookup: setting up the SDK, exchanging the credentials for a token, looking
  up the company, and building the API handle. An unexpected response shape
  from any of them exits 12 as well. This matches what the component fetchers
  already did.
- A failure while building the client now gives a typed exit code on every
  command. The company lookup is retried, so an exhausted retry budget used
  to escape as an error no command caught, and the run ended with a traceback
  and exit 1. `--watch` had no handling for any failure here and now reports
  all of them, so `aa_auto_sdr <RSID> --watch --interval 1h` with no
  credentials exits 10 instead of printing a traceback. `--profile-test`
  reports an api failure as `FAIL [api]` beside its existing `FAIL [auth]`
  and `FAIL [config]` lines.
- Classifications are now reported once per dataset. The listing returns one
  row per dataset and metric pair, so a dataset compatible with three metrics
  arrived three times. Before, those rows collapsed onto the last one during
  a diff and made the unchanged count wrong. The row that is kept is the same
  whatever order Adobe listed the pairs in: the fields the pairs disagree on
  describe the pair rather than the dataset, so they are left out, and an
  unchanged report suite no longer diffs as modified under
  `--extended-fields`. `--describe-reportsuite`, `--stats`,
  `--inventory-summary`, and `--list-classification-datasets` count the same
  datasets as the generated SDR, because all of them read the same step. One
  note for the upgrade: a snapshot written before this release kept the last
  pair's fields for such a dataset, so the first `--diff` between an older
  snapshot and a new one reports those datasets as modified when
  `--extended-fields` is on. That is the change in what we record, not drift
  in Adobe Analytics, and it does not repeat.
- A virtual report suite listing that holds a row with no usable id now marks
  the family degraded, and the rows that were readable are still reported.
  Before, the capture was recorded as healthy, so the next diff read the rows
  we could not parse as deleted virtual report suites and `--watch` emitted a
  change event for them.
- A capture no longer keeps two components with the same id in any family. If
  one ever arrives, the first row is kept and a warning names the family and
  the count.
- A segment or calculated metric fetch no longer crashes when Adobe Analytics
  answers with something other than a list of components. Before, the run
  ended with a traceback and exit 1. The run now exits with api error 12, and
  a response that signals a rate limit is retried under `--max-retries` like
  any other transient failure. A response of `null` is also no longer read as
  a report suite with no segments.
- A virtual report suite listing that holds an error mapping instead of rows
  now marks the section degraded. Before, the mapping was counted as one row,
  the parent filter dropped it, and the report said the org had no virtual
  report suites. A row with no usable `id` no longer ends the run with a
  traceback, and a new `vrs_rows_skipped` warning says how many were skipped.
- A snapshot whose component rows are missing an `id` now exits with snapshot
  error 16 and names the row. Before, `--diff`, `--compare-with-prev`, and
  `--trending-window` ended with a traceback and exit 1. Reading a snapshot
  still accepts a repeated id, so a file an earlier release wrote keeps
  loading, and `--watch` can still read back the snapshot it just saved.
  `--render-from` keeps rejecting a repeated id, since there the file is the
  input the user chose.
- A snapshot that omits the optional `components.report_suite` block now
  diffs, and its report suite fields are reported as changes. Before, the
  diff ended with a traceback and exit 1, even though the schema and
  `--render-from` both treat the block as optional.
- `--trending-window` now exits with snapshot error 16 and names the file when
  a snapshot in the window cannot be read or does not validate. Before, one
  damaged file in the window ended the run with a traceback and exit 1.
- Error and warning messages from `--list-reportsuites`,
  `--list-virtual-reportsuites`, `--describe-reportsuite`, the five
  `--list-*` inspection commands, `--stats`, `--inventory-summary`,
  `--trending-window`, `--list-snapshots`, `--prune-snapshots`,
  `--interactive`, the profile commands, and the config commands now go to
  stderr. Before, they went to stdout, so a failed
  `--list-reportsuites --format json --output -` put a human sentence in the
  stream a caller was parsing. This is the same convention generation, batch,
  and diff already followed.
- `--batch --sample N --dry-run` now previews how many report suites the real
  run would generate. Before, the preview listed every resolved report suite,
  because sampling happened after the preview returned. Without
  `--sample-seed` the draw differs between runs, so the preview says the draw
  is illustrative and points at the flag. The dry run's `--run-summary-json`
  now also reports `sampled`, `sample_size`, `sample_seed`,
  `sample_strategy`, and `total_available` instead of reporting no sample at
  all.
- A parallel batch now reports per-report-suite results in the order the
  identifiers were given, in both the summary banner and the `rsids` array of
  `--run-summary-json`. Before, the order followed whichever worker finished
  first, so two identical runs produced different output. Under `--fail-fast`
  the exit code for an all-failed run also no longer depends on completion
  order. Log records still arrive in completion order.
- `--watch` now rejects `--quality-report`, `--metrics-only`, and
  `--dimensions-only` with usage error 2. Before, all three were accepted and
  ignored: watch captures every component family and runs no audit, so a watch
  run with `--metrics-only` still captured everything and a watch run with
  `--quality-report` wrote no report.

## [1.24.3] — 2026-10-28

This patch fixes problems found by a bug hunt over the 1.23 and 1.24 changes.
Old snapshots render again, diff coverage no longer claims fields it skipped,
damaged config files give a clean config error, and template fill no longer
loses or crashes on some rows. No new flags and no changed defaults.

### Fixed
- `--render-from` and `<RSID>@latest` work again on a snapshot written before
  1.21.5 that stored a missing required text field, such as a dimension's
  `parent`, as `"nan"`. Since 1.24.2 these failed with exit 16 and
  `field 'parent' must be string, got NoneType`. Such a value now reads as an
  empty string, so the snapshot loads. For `parent` that is also what a current
  capture writes. Optional fields still read as missing.
- Diff and `--compare-with-prev` JSON `coverage` no longer lists `data_group`
  as compared when `--extended-fields` skipped it against a snapshot written
  before 1.21.25. A new limitation ID, `legacy_capture_fields_not_compared`,
  says that dimension and metric `tags`, `data_group`, and `extra` were not
  compared.
- A damaged credentials file now exits with code 10 and a message naming the
  file. Before, it crashed with a traceback and exit 1. This covers a profile's
  `config.json`, a `config.json` or `.env` in the working folder, and a
  `--profile-import` file. A file is damaged when it cannot be read, is not
  UTF-8 JSON, or does not hold a JSON object. `--config-status` shows a damaged
  `.env` or `config.json` as not matched, and still succeeds when a source
  ranked above it resolves.
- A `--quality-policy` file that cannot be read or is not UTF-8 now exits with
  code 10, as does a naming `pattern` with a repeat count too large to compile.
  Before, these crashed with exit 1. The file is now always read as UTF-8, not
  in the system's default encoding.
- Template fill no longer drops calculated metrics and segments that have no
  matching column on the `metrics-segments` sheet. Those rows now go to the
  `Overflow` sheet. When the sheet has none of the `Type`, `Name`,
  `Description`, or `Format` headers, it is reported as skipped with the reason
  `no_known_columns`.
- Template fill no longer crashes on a name or description that holds a
  control character Excel cannot store, such as the vertical tab that a line
  break pasted from Word leaves. The character is removed from the cell, and a
  value made only of such characters no longer blanks a template cell.
- A credential set to JSON `null`, or a bare `SECRET` line in `.env`, now
  counts as missing. Before, it was sent to Adobe as the text `None`, which
  failed later with an auth error (exit 11) instead of a config error (exit 10).
- `--profile-add` now exits with code 10 when input ends before all four
  fields are entered. Before, it crashed with a traceback.
- `--completion` with an unknown shell now prints its error to stderr. Before,
  it went to stdout, so `aa_auto_sdr --completion zhs > _aa_auto_sdr` wrote the
  error into the completion file.

## [1.24.2] — 2026-10-27

This patch fixes problems found by running the tool against a live demo org.
Readable summaries now cover more of the definitions Adobe Analytics returns.
Snapshots from older releases no longer show false changes in a diff. The
naming audit no longer flags Adobe's standard component names. `--help` and
shell completions now list every flag, and the inventory table stays aligned.
No new flags and no changed defaults.

### Fixed
- Segment summaries now read `streq-in` and `not-streq-in` lists, shown as
  `in ('a', 'b')`, and a metric total inside a container, shown as
  `total(metrics/pageviews) > 10`. Calculated metric summaries now read `if`
  formulas, comparisons (`=`, `!=`, `>`, `<`, `>=`, `<=`), and plain numbers
  used as operands. These were all shown as `[unparsed: …]` before.
- A snapshot written before 1.21.5 no longer shows false changes from the
  text `"nan"` it stored for some missing values, such as
  `~ parent_rsid: "nan" → null`. Those values now read as missing when the
  snapshot loads. The file does not change.
- `--extended-fields` no longer reports dimension and metric `tags`,
  `data_group`, and `extra` as changed when one snapshot was written before
  1.21.25, which did not collect them. A new `diff_legacy_capture_fields`
  warning says which fields were skipped.
- In the `--inventory-summary` table, counts now stay in one column when a
  report suite's ID and name are longer than 40 characters.
- The naming audit now counts a single capitalized word, such as `Visits` or
  `Day`, as PascalCase. Before, Adobe's standard component names counted as a
  different case style from names like `Page Views`, so almost every report
  suite got a `dq.naming_case_inconsistency.v1` finding about built-in
  components that cannot be renamed.
- `--help` now lists every flag. It had fallen behind and left out 52 of them,
  including `--format`, `--output-dir`, `--output`, `--agent-mode`, `--quiet`,
  and `--log-level`. A new test fails if a flag is missing from `--help`.
- `--completion` scripts for bash, zsh, and fish now offer every flag. They
  were built from a short hand-kept list and left out 78 flags. The list now
  comes from the parser, so it cannot fall behind again.

## [1.24.1] — 2026-10-27

This patch lets you install and run aa_auto_sdr on Python 3.11, 3.12, and
3.13 as well as 3.14 and 3.15. It matches the same change in cja_auto_sdr
v3.13.2, so both tools now need Python 3.11 or later.

### Changed
- The minimum Python version is now 3.11. It was 3.14. CI runs the full test
  suite on every version from 3.11 through 3.15 on Linux, macOS, and Windows.
  It also installs the wheel with pip on each of those versions. Output is the
  same on every supported version.

### Fixed
- On Python 3.11 to 3.13, a path under a folder you can't open no longer
  crashes with a `PermissionError` traceback. The tool now treats the path as
  missing, as it already did on 3.14. For example, `--diff locked/a.json b.json`
  now prints `snapshot file not found` and exits with code 16. The fix covers
  snapshot, profile, credential, template, quality policy, and Notion registry
  paths.

## [1.24.0] — 2026-10-27

This release finishes the capture-trust work and aligns aa_auto_sdr with
cja_auto_sdr v3.13.x. Automatic baselines never let a filtered snapshot hide
changes. Quality findings carry stable rule IDs, policy files can set naming
rules per component type and reasoned exceptions, and calculated metrics and
segments gain readable definition summaries and a references appendix. SDR and
diff JSON gain cja-style `coverage` objects, and CSV output is published as a
staged bundle with a `_manifest.json`.

Upgrade notes: CSV runs now also write `<stem>.references.csv` and
`<stem>._manifest.json`. New CSV and Excel columns are added after the existing
ones. `--compare-with-prev` may now pick an older baseline than
`<RSID>@previous` when filtered snapshots sit in between.

### Added
- SDR JSON has a new top-level `coverage` object, shaped like the one in
  cja_auto_sdr. `coverage.families` gives each component family's `state`
  (aa's values: `collected`, `collected_empty`, `excluded`, `degraded`,
  `partial`, `unknown_scope`), `count`, and a human-readable `detail`.
  `coverage.quality` gives the audit `state` (`ran` or `not_run`), `detail`,
  `issue_count`, `severity_counts`, and `gate` (`null` without a
  `--fail-on-quality` threshold, else `{threshold, verdict}` with `pass` or
  `fail`). Snapshot envelopes do not carry it and are
  unchanged.
- Diff JSON, and each `--compare-with-prev` JSON report, has a new top-level
  `coverage` object that says what the diff compared: `compare_fields`,
  `ignored_fields` (the effective set, including the default extended-field
  set unless `--extended-fields`), `component_types`, `settings_fields`,
  `settings_policy` (`reported`), `show_only`, and `limitations` (stable IDs
  such as `warn_threshold_counts_components_only` and
  `baseline_chosen_by_time`). Watch events are unchanged.
- The CSV writer now stages every file in a dot-prefixed directory next to the
  target and publishes them together, ending with a `<stem>._manifest.json`
  completion manifest (`manifest_version`, `complete`, `generated_at`, and
  `name`, `sheet`, `sha256`, `rows`, and `bytes` per file). If a section
  fails to render, the files from the previous run are left untouched. Files
  that are not part of the new run are never deleted. CSV file names and
  locations are unchanged; the writer's returned paths and its
  `output_write` `count` now include the manifest.
- Every quality finding now carries a stable `rule_id`
  (`dq.stale_keyword.v1`, `dq.version_suffix.v1`, `dq.date_pattern.v1`,
  `dq.naming_case_inconsistency.v1`, `dq.naming_convention.v1`; fallback
  `dq.custom.unknown`), a sorted `component_ids` list, and an `occurrences`
  count. The scheme matches `cja_auto_sdr`. Existing finding keys are
  unchanged. The Excel `Quality` sheet, the CSV `quality_issues` file, and the
  `--quality-report csv` file gain these as extra columns at the end. Human
  formats show at most 50 component IDs per finding, then `… (+N more)`;
  JSON and `--quality-report` keep the full list. `--quality-report csv`
  cells are now formula-neutralized like the SDR CSV files.
- Policy files accept `naming`: per-component-type rules with a `case` style
  (`snake_case`, `camelCase`, `PascalCase`, `Title Case`, `kebab-case`,
  `any`) and an optional full-match `pattern`. Violations produce LOW
  `dq.naming_convention.v1` findings when the naming audit runs. Components
  known to be Adobe standard components (`standardComponent: true`) are
  skipped.
- Policy files accept `exceptions`: a rule ID, a required reason, and one
  component ID or component type. Matching findings stay visible with
  `excepted: true` and `exception_reason`, show as `excepted (<reason>)` in
  human formats, and do not count toward `--fail-on-quality`.
  `quality.summary` adds an `excepted` count; `by_severity` and `total` count
  non-excepted findings only.
- The policy loader validates `naming` and `exceptions` strictly: unknown
  keys or component types, bad case styles, invalid regular expressions,
  missing reasons, unknown or wildcard rule IDs, and duplicate exceptions
  exit `CONFIG` with a message naming the problem. `max_issues` and
  `allow_partial` are still rejected.
- Markdown and HTML reports list quality findings in a table under the
  Quality status line when the audit found anything.
- The in-memory validation cache key (`--enable-cache`) includes a hash of
  the policy naming rules and exceptions, so a cached audit is never reused
  under different rules.
- A policy with `naming` rules always turns on the naming audit, logged as
  `quality_auto_enabled` with `reason=policy_naming`. The existing
  auto-enable record now carries `reason=quality_flags`.
- `quality_exception_unmatched` WARNING when a policy exception covers no
  finding of its rule, to catch typos.
- `Title Case` naming rules allow lowercase small words (a, an, and, as, at,
  by, for, in, of, on, or, per, the, to, vs, via, with) after the first word.
- Segments gain a `definition_summary` column and calculated metrics gain a
  `formula_summary` column: a one-line readable form of the definition, such
  as `Visit where variables/visitnumber > 1 AND metrics/pageviews exists` or
  `metrics/orders / metrics/visits[segment s_222]`. Both families also gain
  `metric_references` and `segment_references` (sorted IDs; lists in JSON,
  joined with `, ` in tabular formats). The field names match `cja_auto_sdr`;
  the values are full component IDs rather than short names. The full definition JSON is still included. The summary covers a conservative
  part of the AA 2.0 grammar; anything else shows raw as `[unparsed: <func>]`.
  Depth and size limits keep very deep or very large definitions safe.
- A references appendix lists, for each calculated metric, segment, and
  virtual report suite, what it references and what references it, resolved
  against the capture. IDs missing from the capture are labeled `unresolved`.
  It appears as a `References` sheet in Excel, `<stem>.references.csv`, a
  `References` section in Markdown and HTML, and a top-level `references`
  block in JSON. CSV output is now nine section files plus the manifest
  (ten section files with a quality audit), and the manifest lists
  `references.csv`.
  Snapshots are unchanged.

### Changed
- Automatic baselines skip filtered snapshots. Watch, `--compare-with-prev`,
  and `--trending-window` points now compare against the newest earlier
  snapshot whose scope covers the current capture (snapshots without scope
  count as full captures), so a `--metrics-only --snapshot` run between two
  full captures no longer hides changes to the families it left out. Diff
  JSON gains `baseline_skipped`, watch `change` events gain
  `baseline: {captured_at, skipped}`, and trending points gain
  `baseline_captured_at`. Explicit `--diff` tokens, including
  `<RSID>@previous`, stay literal. Trending drift counts each change once
  when a filtered snapshot sits inside the window. `--compare-with-prev`
  passes over older snapshots it cannot read, with a
  `baseline_candidate_skipped` warning.
- `--keep-last` and `--keep-since` pruning never deletes the newest full
  capture of a report suite.
- Severity values are case-insensitive in `--fail-on-quality` and in the
  policy file's `fail_on_quality` (`high` now works), matching
  `cja_auto_sdr`. Uppercase values behave as before.
- The `case_inconsistency` message now names every minority case style with
  its count, not just the first one. The same text appears in
  `naming_audit.recommendations`.
- `--fail-on-quality` ignores findings covered by a policy exception. Without
  `exceptions` in the policy, the gate behaves as before.

## [1.23.0] — 2026-10-27

This release adds offline rendering and makes monitoring and template output
more complete. `--render-from` rebuilds reports from a saved SDR JSON file or
snapshot without credentials. Report-suite setting changes now count and
trigger watch on their own. Template fill keeps every row: rows past a sheet's
soft cap, or meant for a missing template sheet, go to an `Overflow` sheet,
and every filled workbook reports its coverage.

### Added
- Report-suite setting changes (timezone, currency, name, and so on) are now
  counted as `settings_changes`, one per changed field, separately from
  component churn. Diff JSON, watch `summary`, and trending (per point and in
  `drift`) carry the count. Any setting change emits a watch `change` event
  and is eligible for Notion publication, whatever `--watch-threshold` is;
  the threshold and diff `--warn-threshold` stay component-only. Watch Git
  commit messages add a `settings:` line.
- Every template-filled workbook now has a `Template Coverage` sheet. It
  reports rows matched, appended, and sent to overflow; template sheets
  skipped because they are missing or their anchors do not match; template
  columns the writer cannot fill; and each component family's coverage state
  (collected, excluded, degraded, partial, or unknown scope), using the same
  states as the other report formats.
- `--render-from TOKEN` renders reports offline from a saved capture. `TOKEN`
  is SDR JSON (`--format json` output) or any snapshot token `--diff` accepts
  (path, `<RSID>@<ts>`, `<RSID>@latest`, `<RSID>@previous`,
  `git:<ref>:<path>`). It rebuilds the document and runs the normal writers,
  including template fill, with the usual `--format`, `--output-dir`, and
  `--output -` rules. It needs no credentials and makes no Adobe Analytics
  calls. The capture's `captured_at`, `tool_version`, scope, fetch status, and
  quality are kept, and inputs that never recorded scope keep it unknown. JSON
  output gains `rendered_at` and `rendered_by_tool_version`; the other formats
  show the render time next to the capture time. Inputs are validated (rows
  without `id`, duplicate ids, missing or wrong-typed fields): a bad snapshot
  exits 16 and bad SDR JSON exits 1. Flags that need a fresh capture or belong
  to another mode, and `--format notion`, are rejected with exit 2. The
  input's report-suite rsid must be a plain file-name token, so a saved file
  can never make the render write outside `--output-dir`. Logs from these runs
  carry `run_mode` `render`.

### Fixed
- `git:<ref>:<path>` tokens (for `--diff`, `--render-from`, and other snapshot
  readers) now reject a ref or path that starts with `-` before calling git,
  so it can never be read as a git option.

### Fixed
- `--summary` diffs and `pr-comment` output now show report-suite setting
  changes. Before, summary mode and PR comments left them out.
- Template fill no longer loses rows past a sheet's soft cap. Each template
  sheet still holds at most 50 rows past its last existing row, but the rows
  past that cap now go to an `Overflow` sheet appended after the template's
  own sheets, instead of being dropped with only a `template_sheet_clipped`
  log line. Components meant for a template sheet that was skipped (missing,
  renamed, or unanchored), which were also left out of the workbook, now go
  there too. Each overflow row keeps the template sheet it belongs in, a
  `Reason` (`clipped` or the skip reason), its component type and ID, and the
  values the template sheet would have received. This matters most on
  `metrics-segments`, where calculated metrics are written first and could
  push every segment out of the workbook. The
  `Overflow` sheet is created only when either happens, and a new
  `template_overflow_sheet_written` warning reports how many rows it holds.
  Overflow does not change the exit code.

## [1.22.0] — 2026-10-27

This release makes every capture say what it collected, and makes comparisons
and reports respect that. Filtered runs can now be saved as snapshots without
their left-out families showing up as deletions, and every report shows the
state of each component family and of the quality audit.

Upgrade note: snapshots from filtered runs use the new
`aa-sdr-snapshot/v5` schema, which older releases refuse to read. Full
captures stay on `aa-sdr-snapshot/v4` and remain readable by older releases.

### Added
- Captures now record their scope. SDR JSON output and every new snapshot
  carry a top-level `collected_components` list naming the component families
  the capture requested. A degraded family is still listed; fetch health stays
  in `fetch_status` / `degraded_components`.
- Diffs read capture scope. A family one side did not collect is suppressed
  as "not collected in source", "not collected in target", or "not collected
  in either snapshot" instead of being reported as added or removed. A
  snapshot without scope that has an empty family against rows is suppressed
  as "capture scope unknown (legacy snapshot)"; one with rows counts as
  collected. A family collected on both sides that really became empty still
  reports its removals. Two snapshots without scope still diff normally.
  `--compare-with-prev`, `--watch`, and `--trending-window` use the same
  rules, and each comparison across different scopes logs a
  `diff_scope_mismatch` warning.
- Diff JSON components carry an additive `comparability` value (`comparable`,
  `excluded`, `unknown`, `degraded`, or `partial`). Watch `summary.by_type`
  entries carry `comparability`, plus `suppression_reason` when suppressed.
  Trending `delta_by_type` entries carry both, and the console and Markdown
  trending tables name the families that were not comparable. Watch Git
  commit messages label such families "not comparable" instead of `+0 -0 ~0`.
- Excel, CSV, Markdown, and HTML reports now show, for each component family,
  whether it was collected with rows, collected empty, left out of the
  capture, degraded, partial (with its expansion level), or of unknown scope,
  and whether a quality audit ran with its verdict and issues. Excel gains
  `Coverage` and `Quality` sheets after `Summary`. CSV gains
  `<stem>.coverage.csv` and, when an audit ran, `<stem>.quality_issues.csv`;
  `<stem>.summary.csv` gains quality verdict, threshold, and issue-count rows.
  Markdown and HTML gain Coverage and Quality sections after the header, and
  empty component sections print the family's state instead of "none". JSON
  output is unchanged.

### Changed
- `--metrics-only` and `--dimensions-only` can now be combined with
  `--snapshot` and `--auto-snapshot`. The snapshot records its scope, so later
  diffs no longer read the excluded families as deletions. Baselines are still
  chosen by time: a filtered snapshot between two full ones hides changes to
  the families it left out, so keep filtered snapshots in a separate
  `--snapshot-dir` when you also run watch or trending.
- Snapshots that leave out any component family are written as
  `aa-sdr-snapshot/v5`. Full captures keep `aa-sdr-snapshot/v4` with the new
  key, so older releases still read them. Older releases refuse v5 files with
  a schema error instead of reading excluded families as deletions.
- Snapshot loading accepts v1–v5. A v5 file without `collected_components`, or
  any file whose list is malformed or omits a degraded or partial family, is
  reported as corrupt. Files without the key load with unknown scope and are
  never rewritten.

## [1.21.25] — 2026-10-27

This patch makes captured SDRs and their automated outputs more complete and
more resilient: dimension and metric metadata survive the SDK boundary,
multi-suite previous comparisons produce one complete result, and a local
output failure no longer stops the rest of a batch.

### Changed
- The minimum supported `aanalytics2` version is now 0.5.4, the first release
  whose dimension and metric methods both return raw responses.
- Multi-suite `--compare-with-prev` JSON is now a single
  `aa-compare-with-prev/v1` envelope instead of one JSON document per suite.
  Consumers that split concatenated documents should read the envelope's
  ordered `results` instead.

### Fixed
- Preserve dimension and metric tags and raw metadata that the SDK's default
  DataFrame selection omitted. Metric `data_group` is retained when supplied;
  `standardComponent` and unmodeled metadata stay in `extra` (absent means
  unknown). Malformed raw component responses now produce contextual API
  errors rather than empty inventories.
- Existing snapshots remain compatible with no schema change. The first new
  capture can show newly visible tags, data groups, and `extra` metadata under
  `--extended-fields`; default diff suppression is unchanged.
- Aggregate multi-suite `--compare-with-prev` output into one complete document,
  preserving every suite and error in stdout and file output. JSON uses the
  `aa-compare-with-prev/v1` envelope; single-suite output remains unchanged.
- Report local output-directory, writer, and quality-report filesystem failures
  as output errors, so batches continue with other report suites and retain
  per-suite failure accounting. Fail-fast cancellation and earlier successfully
  written artifacts keep their existing behavior.

## [1.21.24] — 2026-10-16

### Changed
- Reuse the JSON file payload when saving a snapshot in the same run, avoiding
  a second document conversion while preserving custom writer behavior.
- Reduce Excel export allocation by reading component fields without nested
  copies and materializing one sheet at a time, preserving workbook output.
- Index shared virtual report suites by parent once per invocation, reducing
  repeated filtering while preserving diagnostics and per-consumer row isolation.
- Index preloaded report suites once per batch, stats, or inventory invocation
  to reduce repeated identifier scans while preserving matching and fallback behavior.
- Label timing totals as summed stage time so overlapping batch stages are not
  mistaken for command elapsed time. Structured timing records are unchanged.
- Add offline performance comparisons for resolution, VRS workflows, Excel,
  JSON with snapshots, and trending, with separate timing/allocation samples.

## [1.21.23] — 2026-10-09

### Performance
- Share successful organization-wide virtual report suite enumeration across
  suites in each batch, stats, and inventory invocation, including parallel
  batch workers. Preserve per-suite filtering and degraded-fetch reporting.

## [1.21.22] — 2026-10-09

### Fixed
- Retry failed Notion watch publications after later successful captures, including
  unchanged cycles. Retain the eligible snapshot until publication succeeds or a
  newer eligible capture supersedes it.
- Reuse known Notion page IDs after partial uploads, including within a watch
  invocation when local registry persistence fails.

## [1.21.21] — 2026-10-09

### Fixed
- Keep watch monitoring running after Git timeouts and filesystem failures, with
  snapshot events followed by structured Git errors and completed commit evidence
  preserved when a later operation fails.
- Fail safely when repository discovery is unavailable instead of initializing
  a repository on an uncertain result.
- Limit snapshot commits to their report suite, preserving unrelated staged and
  unstaged files and work left staged by a failed earlier suite.

## [1.21.20] — 2026-10-08

### Fixed
- Report unreadable or incompletely listed watch history as a cycle error before
  fetching or saving that suite, preventing false baselines and Git or Notion
  publication. Other suites and later cycles continue. Missing directories still
  permit a first baseline, and malformed-snapshot recovery preserves damaged files.

## [1.21.19] — 2026-10-08

### Fixed
- Recover watch monitoring after malformed snapshots by selecting the newest
  usable prior capture, or establishing a fresh baseline when none remains.
  Skipped files are preserved and reported through warnings. Unsupported
  schemas, errors reading discovered snapshot files, and snapshots belonging
  to another report suite remain cycle errors.

## [1.21.18] — 2026-10-06

### Fixed
- Honor watch's configured `--max-retries`, `--retry-base-delay`, and
  `--retry-max-delay` during company discovery and subsequent component fetches.
  Explicit retry budgets now control exhaustion and recovery; defaults and
  SDK-internal retries are unchanged.

## [1.21.17] — 2026-10-06

### Fixed
- Exclude suppressed component sections from watch thresholds, event counts,
  logs, Git summaries, and Notion publishing decisions. Degraded fetches and
  mismatched partial-fetch levels no longer trigger false change alerts;
  snapshots retain their raw data and availability markers.
- Parse watch `--ignore-fields` as complete comma-separated field names,
  trimming whitespace and empty entries, so explicit ignores work at every
  nesting level without accidentally ignoring individual letters.

## [1.21.16] — 2026-09-23

### Fixed
- Return `OUTPUT` (15) instead of `GENERIC` (1) when a `--format` value is
  unknown during single or batch generation, matching the list/inspect/diff
  behavior for the same error.
- Render resolved scopes in `--config-status` using the canonical no-space
  comma form (matching `docs/CONFIGURATION.md`); display only, the value used
  for auth is unchanged.

## [1.21.15] — 2026-09-20

### Fixed
- Refresh the Notion registry schema before planning database repairs so stale
  cache entries cannot hide externally introduced type conflicts or report
  already-added properties as missing.
- Invalidate repaired database schema entries after every update attempt so
  subsequent registry writes include newly added properties, including when
  the update response fails after Notion applied the change.

## [1.21.14] — 2026-09-20

### Fixed
- Detect nested `id` and `rsid` definition-reference changes in snapshot diffs,
  including comparisons used by watch and trending. Preserve root component
  identity handling and explicit ignored fields.
- Preserve the actual resolution error code in fail-fast batch dry runs when
  later identifiers are cancelled. Partial success continues to return 14.

## [1.21.13] — 2026-09-04

### Fixed
- Prevent quality-cache collisions between component types, reordered inputs,
  and names or IDs containing separators.

### Changed
- Replace quadratic membership checks in stratified sampling with set lookups,
  preserving seeded sample results and input order.
- Avoid deep-copying normalized component data in CSV, Markdown, and HTML
  writers while preserving output bytes.
- Consolidate batch result handling and simplify retry, severity, and trending
  helpers without changing supported behavior.
- Remove low-value tests, strengthen cache and writer regression coverage, and
  isolate temporary Git fixtures from inherited commit-signing configuration.
- Update the development Ruff dependency to 0.16.5 (Dependabot #104).

## [1.21.12] — 2026-08-30

Local-output integrity patch. User-requested report and analysis files now
publish only after their complete replacement has been serialized beside the
destination. Successful output bytes, paths, stream behavior, and exit
semantics remain unchanged.

### Fixed
- Made Markdown, HTML, standard Excel, template-fill Excel, standalone quality
  reports, file-destination run summaries, diffs, and trending reports atomic
  per destination file. Failed serialization or replacement preserves an
  existing artifact and removes the incomplete staging file.
- Preserved existing destination permission bits and normal process-umask
  behavior for first-time outputs instead of inheriting restrictive temporary
  file permissions.

### Added
- Added shared atomic text and path-serializer primitives with same-directory
  staging, destination-suffix retention, Windows-safe descriptor handling, and
  cleanup for serializer and replacement failures.
- Added regression coverage for failed first writes, preservation of readable
  workbooks, stdout isolation, append-only GitHub summaries, concurrent staging,
  and per-file behavior in multi-format runs.

## [1.21.11] — 2026-08-03

Documentation integrity patch. Repository links in the packaged README now
resolve correctly from the PyPI project page, and the release pipeline prevents
relative documentation links from recurring.

### Fixed
- Replaced repository-relative README links with absolute GitHub targets so
  documentation, sample-output, test, and license links work when the same
  README is rendered as the package description on PyPI.

### Added
- Added an artifact-level release check that reads the long description from
  both the built wheel and sdist, rejects unsafe or repository-relative
  Markdown and HTML targets, and verifies that both artifacts carry the same
  UTF-8 description.
- Added the packaged-README check to the pull-request release gate and the
  trusted-publishing workflow before smoke installation or upload.

## [1.21.10] — 2026-07-16

Dependency patch. It lifts the block on the upstream SDK so new installs get
the fixed release, and it removes the JWT packages from the lock. There are no
functional or CLI changes.

### Changed
- Changed the `aanalytics2` constraint from `<0.5.3` to `!=0.5.3`. The old cap
  blocked the broken `0.5.3` release, which failed at import time because it
  dropped the `pyjwt` dependency while still importing it. Upstream fixed this
  in release `0.5.3.post1` and closed
  [issue #116](https://github.com/pitchmuc/adobe-analytics-api-2.0/issues/116).
  The fix removes JWT authentication from the SDK entirely rather than
  restoring the `pyjwt` dependency. This tool only uses OAuth Server-to-Server
  authentication, so losing JWT support has no effect here. We vetted the fixed
  release before lifting the cap. In a clean environment without `pyjwt`, the
  import succeeds, and every SDK call this tool makes (`configure`, `Login`,
  `Analytics`, and the seven `get` fetch methods) is still present with
  compatible arguments. The new constraint still excludes the broken `0.5.3`
  exactly, so a resolver can never pick it.
- Refreshed `uv.lock` to `aanalytics2 0.5.3.post1`. Because upstream removed
  JWT support, the lock no longer contains `pyjwt`, `cryptography`, `cffi`, or
  `pycparser`. The lock now contains `deprecation`, which upstream added as a
  dependency. `uv audit` reports the same result as before. There are no known
  vulnerabilities, and the one known `pathlib is archived` adverse status
  remains, which only upstream can resolve.

## [1.21.9] — 2026-07-13

Security and dependency patch. It clears every finding reported by `uv audit`
and stops a broken upstream SDK release from reaching new installs. There are no
functional or CLI changes. One adverse status remains, `pathlib is archived`,
which comes from a backport dependency that `aanalytics2` still declares and
cannot be resolved without an upstream change.

### Security
- Refreshed `uv.lock` to the fixed versions of the transitive packages that
  `uv audit` flagged: `pyjwt` 2.12.1 to 2.13.0, `cryptography` 47.0.0 to 49.0.0,
  `idna` 3.13 to 3.18, and `urllib3` 2.6.3 to 2.7.0. All four arrive through
  `aanalytics2` and `requests`, neither of which sets an upper bound on them, so
  the fixed versions resolve without any other change. This clears all sixteen
  advisories across the four packages.

### Fixed
- Capped `aanalytics2` to `<0.5.3` in `pyproject.toml`. Version 0.5.3 dropped the
  `pyjwt` dependency from its metadata but its `token_provider` module still runs
  `import jwt` at load time, so a fresh install that resolved to 0.5.3 failed
  immediately with `ModuleNotFoundError: No module named 'jwt'`. The previous
  floor of `>=0.4.0` let new installs pick up that broken release. The cap holds
  installs on 0.5.1 or 0.5.2, which declare the dependency correctly. Lift the
  cap once a fixed SDK release is vetted.

## [1.21.8] — 2026-07-13

Documentation release. Fixes how the PyPI project page renders the README
banner image and aligns the install guidance with `cja_auto_sdr`. There are no
functional changes. A release is required because PyPI only re-renders a
project's README when a new version is published.

### Fixed
- The README banner image no longer renders stretched on the PyPI project page.
  The `<img>` tag carried an explicit `height` attribute, which PyPI honors
  literally while scaling the width down to the description column, so the image
  was drawn into a box whose proportions no longer matched. Dropping the fixed
  height lets the browser keep the aspect ratio on both PyPI and GitHub. The
  sister project `cja_auto_sdr` avoided the issue only because its banner's
  declared dimensions were close to the column width.

### Changed
- The "Install from PyPI" section now mirrors the wording and layout of
  `cja_auto_sdr` so users moving between the two tools see a consistent surface.

## [1.21.7] — 2026-07-13

Distribution release. The package is now available on PyPI. There are no
functional changes from 1.21.6.

### Added
- Published to PyPI as `aa-auto-sdr`, installable with `pip install aa-auto-sdr`
  or `uv add aa-auto-sdr`. Releases publish automatically from a published
  GitHub Release using OIDC trusted publishing, so no API token is stored in the
  repository.

## [1.21.6] — 2026-07-11

Correctness patch from a repo-wide defect sweep. No new flags. One behavior
change is called out under Changed.

### Fixed
- Component names that start with `=`, `+`, `-`, or `@` no longer become live
  formulas in the Excel, CSV, and template outputs. Names are authored by org
  users in Adobe Analytics, so a name like `=HYPERLINK(...)` used to execute
  when someone opened the file in Excel. The Excel writer now stores such
  values as text, the template writer forces the cell type back to string,
  and the CSV writer prefixes a single quote per the OWASP guidance.
- `--fail-on-quality` now sets exit code 17 on the pipe path (`--output -`,
  which is also the `--agent-mode` default). The gate only worked on the
  file-output path before, so agent runs exited 0 on a failing verdict.
- `--quality-report` combined with `--output -` is now rejected with exit 15.
  The report is a file artifact and was silently skipped before.
- A snapshot write failure on the pipe path now returns exit 15 with a JSON
  error envelope instead of an unhandled traceback.
- Error messages now print to stderr instead of stdout, matching
  `cja_auto_sdr`. Before this, some errors landed in the same stdout stream a
  JSON consumer was parsing, e.g. the `--output -` batch rejection.
- `--version` and `-V` now work in any argv position. They were only handled
  as the first argument, so `aa_auto_sdr --quiet --version` exited 2.
- The watch loop now survives snapshot-store failures. A disk-full error or
  one corrupt stored snapshot used to end the whole watch run. The cycle now
  emits an `error` event and the loop continues, which is what the module
  already promised for fetch failures.
- Parallel `--fail-fast` no longer records an in-flight worker as "cancelled"
  when it cannot be cancelled. Such a worker runs to completion and writes
  its outputs, so the batch summary now records its true outcome.
- Parallel `--fail-fast` now records RSIDs that were never submitted as
  cancelled failures. With more RSIDs than workers, identifiers still waiting
  in the submission queue used to vanish from the batch result, so the summary
  held fewer records than the input.
- A worker that was already running when parallel `--fail-fast` triggered now
  emits its terminal `rsid_complete` or `rsid_failure` log and fires the
  failure callback, matching a normally-completed worker. Such a worker still
  writes output and appears in the summary, so structured-log and progress
  consumers no longer miss its outcome.
- Parallel `--fail-fast` now cancels every remaining future before it blocks on
  any running worker's result. When the pending set held both a running future
  and a not-yet-started one, blocking on the running one first left a window
  where a freed thread could start the queued future before its own cancel ran.
  Cancelling the whole set up front narrows that window.
- An all-failed `--fail-fast` batch now exits with the code of the error that
  triggered the stop, e.g. 12 for an API error, instead of 1. The synthetic
  cancellation records are skipped when choosing the exit code.
- `--git-commit` and `--template` are now rejected when combined with the
  fast-path diagnostic actions `--exit-codes`, `--explain-exit-code`, and
  `--completion`, in either order. These diagnostic flags now short-circuit
  only in their exact standalone form; when extra tokens follow, the run
  defers to the full parser and modifier validators, so `--exit-codes
  --git-commit` no longer exits 0 while silently ignoring the modifier.
- The `--quality-report` plus `--output -` conflict is now reported before the
  credential round-trip, so a missing-credentials environment no longer masks
  it: the run exits 15 (OUTPUT) with the conflict message instead of 10
  (CONFIG).
- The quality cache key now includes component names as well as ids. The
  audits are name-based, so a renamed component with the same id used to
  return a stale cached result within one run.
- Huge duration values, e.g. `--keep-since 999999999999w`, now produce a
  clean usage or config error. They used to raise an unhandled OverflowError.
  The same fix covers `--interval` and `--trending-window`.
- `--keep-since 0h` is now rejected. A zero window set the cutoff to the
  current moment and deleted every snapshot.
- Snapshot validation now parses `captured_at` as a real timestamp instead of
  only checking that the string ends with a timezone offset. A malformed
  value used to pass validation and then crash `--trending-window`.
- `--diff --format json` with no `--output` flag now emits the JSON error
  envelope on failures. The envelope only fired when `--output -` was
  explicit, so implicit stdout got a human error line instead.
- Batch `--dry-run` now exits 14 when some identifiers fail to resolve and
  with the failure's code when all fail. It always exited 0 before, so CI
  could not catch typos in preview mode.
- Dry-run previews now show the right file names for `--template` runs
  (`.xlsx`) and, in batch mode, for `--format notion` (the registry file).
- `--git-commit` and `--template` are now rejected with snapshot-lifecycle,
  profile, config, interactive, and Notion standalone actions. They were
  silently ignored before.
- `--config-status` no longer reports a profile as the matched source when
  its config.json exists but is incomplete. It also no longer shows a later
  source as matched when an explicit profile fails, because resolution never
  falls back from an explicit profile.

### Changed
- `--fail-fast` now also stops sequential batches (`--workers 1`). It was
  silently ignored there before. Unattempted RSIDs are recorded as cancelled
  failures on both paths so the accounting matches.
- `--fail-fast` now also covers the identifier-resolution phase. The first
  identifier that fails to resolve stops the batch, and the identifiers after
  it are recorded as cancelled instead of generating. Without `--fail-fast`,
  every unresolvable identifier is still reported in one run.

### Removed
- Dead code found by the sweep: the unused `WatchEventEmitter` protocol,
  `StopToken.wait`, `resolve_agent_quiet`, `_stub_action`, and the
  unreachable `dataset_id` branch in the quality engine's id adapter. The
  logging worker-id filter now calls `get_current_worker_id()` instead of
  reading the thread-local directly.

## [1.21.5] — 2026-07-02

Correctness & performance patch following up v1.21.4. No new flags and no
changed defaults.

### Fixed
- Virtual-report-suite counts on `--describe-reportsuite`, `--stats`, and
  `--inventory-summary` were always zero. The count paths requested the SDK's
  reduced expansion, whose rows carry only `name` and `vrsid` — no
  `parentRsid` — so the client-side parent filter dropped every row. Count
  paths now request full expansion; the single-call, healthy/degraded
  contract is unchanged.
- The remaining NaN pollution from ragged DataFrame rows is closed for the
  fetchers that have no raw option in the SDK (dimensions, metrics, virtual
  report suites, and the report-suite listing): missing cells no longer
  surface as the literal string `"nan"` (description, type, parent, timezone,
  …) or as `True` for missing booleans (`pathable`, `segmentable`), and
  NaN-valued cells in unknown passthrough columns are dropped from `extra`
  instead of serializing as a bare `NaN` token (invalid strict JSON) in
  snapshots. Same class of bug v1.21.4 fixed for segments/calculated metrics
  via `format="raw"`; affected report suites will show a one-time snapshot
  diff as values correct.

### Changed
- The VRS reduced-expansion fallback rung is removed. With the real SDK it
  could only ever return an empty "partial" result (its rows lack
  `parentRsid`) after spending a second full retry budget — so full-rung
  exhaustion now degrades directly. This halves the VRS worst-case request
  budget (32 → 16 at defaults), retires the `vrs_expansion_fallback` log
  event and the `minimal` expansion level, and means new snapshots no longer
  populate `partial_components`. Snapshots written by earlier releases keep
  loading and diffing exactly as before.
- Report-suite and virtual-report-suite listings page at the API maximum
  (1000 per request) instead of the SDK default (100), cutting listing HTTP
  round trips ~10x for large orgs. Mirrors the v1.21.4 segments/calculated-
  metrics change.
- The Excel writer computes column widths from the already-stringified cells
  instead of re-converting every column through pandas. Output is unchanged.

## [1.21.4] — 2026-07-02

Performance & correctness patch. No new flags and no changed defaults. Faster
light-command startup, fewer redundant API calls, and one data-correctness fix.

### Fixed
- Segments and calculated metrics are now fetched with `format="raw"` instead of
  round-tripping through a pandas DataFrame. The DataFrame path filled absent
  cells of ragged rows with `NaN`, which surfaced as the literal string `"nan"`
  for missing `description` / `created` / `modified` and as `True` for missing
  booleans. Affected report suites will show a one-time snapshot diff on the next
  capture as these values correct to `null` / their true value. The snapshot
  schema (`aa-sdr-snapshot/v4`) is unchanged. Report-suite metadata fields
  (`timezone`, `currency`, `parent_rsid`) may show the same one-time
  correction, since the single-suite lookup no longer round-trips through a
  ragged full-company DataFrame.
- A deterministic `KeyError: "[...] not in index"` from the SDK's column slicing
  is now treated as permanent and fails fast, instead of being retried with the
  full budget (which re-ran the entire paginated fetch before failing the same
  way).

### Changed
- Light commands (`--diff`, `--show-config`, `--list-snapshots`,
  `--trending-window`, and the other no-network paths) no longer import
  `pandas` / `aanalytics2` / `requests` at startup, cutting ~0.3–0.4 s off their
  launch. Meta-tests guard the import boundary.
- The report-suite listing is fetched once per invocation. A single-suite lookup
  now uses the API's server-side `rsid_list` filter, and the batch / stats /
  inventory resolve loops resolve every identifier against one listing instead of
  one per identifier.
- Segments and calculated metrics page at the API maximum (1000 per request)
  instead of 500.
- CSV and HTML writers build each row's dict once instead of once per column;
  trending streams snapshots with a two-envelope window instead of loading the
  whole window into memory; the snapshot/pipe paths reuse a single serialized
  document payload. Output is unchanged.
- Minor internal tidy-ups: retention `keep_last` selection, single log-redaction
  pass, and one fewer git subprocess per commit.

## [1.21.3] — 2026-06-25

Test-coverage patch. No new flags and no change to runtime behavior. Line coverage rose from 94.3% to 99.7% and the suite grew from 2094 to 2252 tests.

### Tests
- `cli/commands/generate.py` and `cli/commands/batch.py` — the two largest remaining gaps — are now near-fully covered. New tests exercise the format/template/writer pre-flight guards, the `--template` → `excel-template` format swap, the stdout-pipe and file-write error paths, dry-run CSV and snapshot listing, the auto-prune policy branches, open-after-write, and the quality gate. Batch adds coverage for per-RSID worker error handling, the partial-success rollup, and the sampling and fail-fast branches.
- `cli/commands/interactive.py`, `discovery.py`, `stats.py`, `profiles.py`, `inventory.py`, `notion_prune.py`, `push_to_notion.py`, and `cli/list_output.py` now have explicit error-path tests: auth / API / config / generic exceptions, `EOFError` on prompt, degraded fetch-status footers, the Notion `object_not_found` and import-guard fallbacks, and the atomic-write temp-file cleanup on a failed replace.
- `cli/commands/trending.py` gains coverage for invalid-format rejection, the JSON / Markdown / console-to-file renderers, and profile-based snapshot-dir resolution.
- `pipeline/workers.py`, `pipeline/single.py`, `snapshot/git.py`, and `snapshot/store.py` are now fully covered. New tests drive the fail-fast cancel loop and the Notion watch-publish path in the parallel batch runner, and the git failure paths (git binary missing, init / add / commit non-zero returns, the `FileNotFoundError` / `TimeoutExpired` guards) via the `_run_git` / `subprocess.run` seam.
- The output layer is now fully covered: the Excel-template writer's styling and anchor branches, the CSV writer edge cases, the Notion block builders, the Notion client-guard import branches, the registry lookups, the diff console and PR-comment renderers, and the trending Markdown renderer.
- `core/logging.py`, `api/fetch.py`, `sdr/quality.py`, `sdr/quality_policy.py`, and the `cli/main.py` dispatch and `--template` validation branches gained targeted error-path and usage-path tests.

## [1.21.2] — 2026-06-25

Test-coverage patch. No new flags and no change to runtime behavior. Line coverage rose from 92.6% to 94.3% and the suite grew from 2052 to 2094 tests.

### Tests
- `cli/commands/watch.py` is now fully covered. New unit tests exercise the real-collaborator adapters (`_WallClock`, `_RealSleeper`, `_BuildSdrFetcher`, `_SnapshotStoreAdapter`, `_NotionWatchPublisher`), the `_build_real_fetcher` / `_build_notion_publisher` constructors, the signal-handler install on the non-injected path, the `--format notion` publisher build, and the fatal-exception guard around the watch loop. These are the paths the `_injected` test seam bypasses.
- `cli/commands/notion_repair.py` is now fully covered: the `NotionRegistryError` branch, the generic-exception branch, the type-conflict report on a dry run, and the type-conflict warning on apply.
- `snapshot/resolver.py` and `output/error_envelope.py` are now fully covered. Added error-path tests for a missing or unreadable snapshot file, non-JSON file contents, malformed `<rsid>@<spec>` tokens, an unknown timestamp, an unknown rsid directory, non-JSON `git:` content, and the empty-hint fallbacks for unknown and remediation-free exit codes.
- Added inspect-command error-path tests for `--list-metrics` and `--describe-reportsuite`: API errors, generic errors, and an invalid `--limit` now have explicit exit-code coverage.
- Added fast-path tests for `__main__` (`--explain-exit-code` with a missing or non-integer code, `--completion` with no shell, `--notion-print-database-schema` combined with other arguments), for `core/json_io` (temp-file cleanup when a write fails partway), and for `core/credentials` (python-dotenv absent, and an unmatched profile reported in the resolution chain).

## [1.21.1] — 2026-06-23

Bug fix for credential resolution from a `.env` file.

### Fixed
- `.env` loading now resolves credentials. A `.env` copied from `.env.example` uses the uppercase env-var keys (`ORG_ID`, `CLIENT_ID`, `SECRET`, `SCOPES`), but `_from_dotenv` passed those keys to the loader unchanged while every other source normalizes to lowercase. All four fields came back empty, so `.env` resolution silently fell through to "No credentials found." The `.env` path now lowercases keys before normalizing, mirroring how the environment-variable path maps `ORG_ID` to `org_id`. The uppercase keys in `.env.example` are the intended contract and are unchanged.

### Tests
- Added a credential-resolution test that writes a `.env` with uppercase keys and asserts it resolves with `source == ".env"`. `python-dotenv` is now in the dev dependency group so this path runs under test.

## [1.21.0] — 2026-06-21

The Notion integration gains `--notion-create-database`: a standalone mode that creates the SDR Registry database with the full canonical schema under `NOTION_PARENT_PAGE_ID` in one command — closing the last manual step in Notion setup. A database created under a page the integration already reaches inherits that access, so no separate "Share with integration" step is needed.

### Added
- `--notion-create-database` — standalone mode; creates the registry database with all `PROPERTY_SCHEMA` properties via a single `databases.create` call (`initial_data_source.properties`). Preview by default; `--yes` creates it and prints the new database id to set as `NOTION_REGISTRY_DATABASE_ID`. Requires `NOTION_TOKEN` and `NOTION_PARENT_PAGE_ID`.
- `--notion-database-title NAME` — optional title for the created database (default: `AA SDR Registry`). Requires `--notion-create-database`.
- New events: `notion_create_planned` (INFO, dry-run preview), `notion_database_created` (INFO, apply), `notion_create_existing_registry` (WARNING, a registry id is already configured), `notion_create_failed` (WARNING, the create call raised).

### Changed
- `--yes` / `-y` now also confirms `--notion-create-database`.

### Constraints
- `--notion-create-database` is a standalone mode: naming it with generation, `--batch`, `--push-to-notion`, `--diff`, `--watch`, `--notion-prune-orphans`, or `--notion-repair-database` exits `ExitCode.USAGE`. `--notion-database-title` without `--notion-create-database` exits `USAGE`.
- AA invariants untouched — the Notion path never imports `aanalytics2`; meta-tests under `tests/meta/` are unaffected.

## [1.20.1] — 2026-06-21

Efficiency, observability, and cleanup patch for the Notion integration. No new user-facing flags.

### Performance
- The resolved Notion data source is now cached per database id per run. Parallel batch and watch no longer re-fetch the database schema on every upsert.

### Added
- `notion_prune_planned` (INFO) — dry-run preview event for `--notion-prune-orphans`, reporting the count of orphaned pages found.
- `notion_repair_planned` (INFO) — dry-run preview event for `--notion-repair-database`, reporting the count of properties to add and type conflicts found.
- Restored the `Page` and `Quality Verdict` hints in `--notion-print-database-schema` output.

### Docs
- Documented the `notion_registry_multi_source` WARNING in `LOGGING_STYLE.md`. Added `notion_repair_planned` (INFO) to the Notion repair events section.
- Added a note in `OUTPUT_FORMATS.md` and `CONFIGURATION.md` that the registry database should be a standard single-data-source database; if more than one data source is found, the tool uses the first and logs a `notion_registry_multi_source` warning.

### Internals
- Deduplicated the `load_dotenv` resolver block and the test fake Notion clients.

## [1.20.0] — 2026-06-20

The Notion integration gains three new standalone modes and two lifted constraints. `--notion-prune-orphans` archives pages that were orphaned by `--notion-force-new`. `--notion-repair-database` additively fixes a registry database whose schema has drifted from the canonical layout. `--notion-company` (and `NOTION_REGISTRY_COMPANY`) adds an optional `Company` column to the registry so one database can index multiple Adobe Analytics organizations. `--watch --format notion` is now supported, publishing to Notion on the baseline cycle and on cycles where changes meet `--watch-threshold`. `--batch --format notion --workers N>1` is now supported; a process-level lock guards `.notion_pages.json` against races.

### Added
- `--notion-prune-orphans` — standalone mode; reads `.notion_pages.json` and archives (Notion trash, recoverable) every page recorded under a per-RSID `superseded` list. Preview by default; `--yes` sends the archive requests.
- `--notion-repair-database` — standalone mode; compares the live registry database schema against the canonical property list and additively creates any missing properties. Never changes existing property types; type conflicts are reported and left untouched. Preview by default; `--yes` applies. Requires a database id (`NOTION_REGISTRY_DATABASE_ID` or `--notion-registry-database`).
- `--notion-company NAME` — optional `Company` column for the registry database row; when set, the registry row key becomes `(Company, RSID)` instead of RSID alone, allowing one database to hold multiple organizations without RSID collisions. Env-var equivalent: `NOTION_REGISTRY_COMPANY`. Precedence: flag → env → Adobe global company id on the generate path; push path uses flag/env only.
- `--yes` / `-y` — confirms the two Notion destructive actions (`--notion-prune-orphans`, `--notion-repair-database`) when called without `--dry-run`.
- New debug events now emitted: `notion_registry_property_missing` (DEBUG, fired when an optional registry property is absent from the live database), `notion_registry_skipped` (DEBUG, fired when no database id resolves and the registry step is skipped).

### Changed
- `--watch --format notion` is now supported. Notion publishes on the baseline cycle and on every `change` event (cycles where `total_changes >= --watch-threshold`). Zero-change cycles and fetch-error cycles never publish.
- `--batch --format notion --workers N>1` (parallel batch with Notion output) is now supported. A process-level lock serializes writes to `.notion_pages.json` so concurrent workers do not race. Note: Notion's API rate limit is approximately 3 requests/s; the client retries HTTP 429 responses automatically.
- `.notion_pages.json` per-RSID value is now `{"current": "<page_id>", "superseded": ["<old_id>", ...]}`. The previous flat shape (`{rsid: page_id}`) still loads without migration.

### Internals
- `output/notion_registry.py`: `collect_superseded` / `drop_superseded` helpers for the `superseded` list; `_REGISTRY_LOCK` (`threading.Lock`) guards all atomic registry writes so parallel workers are safe.
- `output/notion_database.py`: `PROPERTY_SCHEMA` dict is now the single canonical source of truth for the registry database schema. `repair_database()` uses it to compute the diff. The `Company` `rich_text` property is part of the schema and is created by `--notion-repair-database --yes` when absent.
- New event: `notion_property_created` (INFO, emitted by `--notion-repair-database --yes` for each property added), `notion_repair_type_conflict` (WARNING, reported when a property's existing type differs from the canonical type), `notion_repair_complete` (INFO), `notion_prune_planned` (INFO), `notion_page_archived` (INFO), `notion_page_archive_failed` (WARNING), `notion_prune_complete` (INFO), `notion_watch_publish_failed` (WARNING, emitted when Notion publish raises during a watch cycle — the cycle continues).

## [1.19.0] — 2026-06-19

Notion gains an opt-in **SDR Registry database**: one database row per RSID, keyed by an `RSID` rich-text property, with a `url` link to the v1.18.0 detail page. The local `.notion_pages.json` registry shape is unchanged.

### Added
- `NOTION_REGISTRY_DATABASE_ID` env var — when set, `--format notion` and `--push-to-notion` runs also upsert a row into the named Notion database after writing the detail page.
- `--notion-registry-database <id>` — CLI override for the env var.
- `--no-notion-registry` — opt out of the database upsert for one run even when the env var is set.
- `--notion-print-database-schema` — fast-path command that prints the canonical property names and types so manual database setup is mechanical.

### Forward-compat
- `.notion_pages.json` shape is unchanged. v1.18.0 registries load on v1.19.0 with no migration. Database row IDs are not persisted locally; they are recovered each run via `data_sources.query` keyed by the `RSID` property.

### Constraints
- `--watch --format notion` and `--batch --format notion --workers N>1` remain rejected (v1.18.0 rationale unchanged).
- Naming `--notion-registry-database` and `--no-notion-registry` together, or naming either of them without `--format notion` / `--push-to-notion`, exits `ExitCode.USAGE`.
- AA invariants (read-only, 2.0-only) untouched — the Notion writer never imports `aanalytics2`; meta-tests under `tests/meta/` are unaffected.

### Internals
- New module `output/notion_database.py` — row property builder and upsert. `output/notion_client_guard.py` extended to resolve the optional database ID alongside the existing token + parent page ID. Per-run `database_id` / `disable_registry` set as instance attributes on the `NotionWriter` singleton in `pipeline/single.py`, same pattern v1.18.0 uses for `force_new`.

## [1.18.0] — 2026-05-14

Notion is now a first-class output destination. `--format notion` publishes the SDR directly to a Notion page; `--push-to-notion <file>` republishes an existing JSON artifact or snapshot envelope without re-calling the Adobe Analytics API. Idempotent by RSID — re-runs update the existing page in place.

### Added
- `--format notion` — publish SDR directly to a Notion page in a single command.
- `--push-to-notion <file>` — push an existing SDR JSON or snapshot envelope (`aa-sdr-snapshot/v[1-4]`) to Notion without contacting the AA API.
- `--notion-force-new` — force a brand-new Notion page even if one already exists for the RSID; the new ID replaces the old entry in `.notion_pages.json`.
- Idempotent page registry (`.notion_pages.json`) keyed by RSID — atomic JSON via `core.json_io.write_json`. Registry path: `--output-dir` if set, else input file's parent (push) or CWD (generate).
- `notion` optional extra: `uv pip install 'aa-auto-sdr[notion]'` (bundles `notion-client>=2.0.0`).

### Constraints
- `--watch --format notion` rejected by `_validate_notion_modifiers` in `cli/main.py._dispatch()` (returns `ExitCode.USAGE`) — silent loops over the same page aren't useful in v1.
- `--batch --format notion --workers N>1` rejected similarly — concurrent writes to `.notion_pages.json` would race; run batch serially.
- AA read-only and API 2.0-only invariants preserved — the Notion writer never imports `aanalytics2`; meta-tests under `tests/meta/` are untouched.

### Internals
- New writer module `output/writers/notion.py` implementing the existing `Writer` protocol; self-registers in `output.registry.bootstrap()`. Per-run `force_new` set as an instance attribute by `pipeline/single.py` (same singleton-mutation pattern `excel-template` uses for `template_path`).
- Pure block builder in `output/notion_blocks.py` — accepts an `SdrDocument` or a normalized dict so the push path can reuse it without reconstructing a document.
- `output/notion_client_guard.py` isolates the `notion-client` import behind `_require_notion_client` so tests can patch a single guard regardless of whether the extra is installed.

### Forward-compat (v1.19 preview)
- v1.19 is planned to introduce an **SDR Registry database** in Notion: one database row per report suite, with metadata as properties (last updated, component counts) and a relation to the detail page. The v1.18.0 page structure and `.notion_pages.json` registry file are forward-compatible with that design — no breaking changes to the v1.18.0 envelope.

## [1.17.0] — 2026-05-14

`--snapshot-dir` now composes with all snapshot-aware actions. Previously the flag was honored only by `--snapshot`, `--batch`, `--trending-window`, and `--watch`; four commands ignored it and resolved exclusively from `--profile`. No new flags.

### Changed
- `--list-snapshots` and `--prune-snapshots` accept `--snapshot-dir` as an
  alternative to `--profile`. Both previously required `--profile`; now either
  `--profile` or `--snapshot-dir` is sufficient. Error message updated to name
  both flags.
- `--diff` and `--compare-with-prev` use `--snapshot-dir` as the snapshot
  store when resolving `<rsid>@latest`, `<rsid>@previous`, and
  `<rsid>@<timestamp>` tokens. Filesystem paths and `git:` tokens are
  unaffected. `--snapshot-dir` takes precedence over `--profile` (consistent
  with generate/batch/watch behavior since v1.13.0).
- `--diff` and `--compare-with-prev` invoked with neither `--profile` nor
  `--snapshot-dir` now fall back to `~/.aa/orgs/default/snapshots` when
  resolving profile-form tokens, instead of erroring with
  `requires --profile`. This aligns the no-flags behavior with
  generate/batch/watch/trending (which have used the same default-profile
  fallback since v1.13.0). Filesystem paths and `git:` tokens are still
  resolved without touching the snapshot store.
- `--snapshot-dir` help text updated to reflect full command coverage. The
  `--list-snapshots` and `--prune-snapshots` action help strings now name
  both `--profile` and `--snapshot-dir` as acceptable scopes.

## [1.16.1] — 2026-05-12

Fast-fail VRS fetch on the empty-tenant / permanent-shape error mode that
previously burned ~90 s of pointless retries before degrading. The exhaust
path now collapses to ≤ 3 s, and a new additive `vrs_unavailable` WARNING
points operators at the real cause instead of leaving them to interpret a
generic `TransientApiError`.

### Fixed
- `KeyError('content')` raised by `aanalytics2` 0.5.1 on a VRS-list response
  that lacks the `content` key (common on tenants with zero VRS or during
  Adobe-side 5xx) is now classified as permanent on the VRS path only via a
  new `VrsEndpointShapeError(ApiError)`. The resilience layer's retry policy
  skips it; all three VRS rungs in `fetch_virtual_report_suites` (count-only
  fast path, full rung, minimal rung) fail-fast and graceful-degrade. No
  behavior change for any other fetcher.

### Added
- `core.exceptions.VrsEndpointShapeError(ApiError)` — typed signal for the
  permanent VRS-endpoint shape failure.
- `api.resilience.classify_permanent_vrs_shape_error(fn)` — innermost guard
  used by the three VRS SDK call sites.
- `vrs_unavailable rsid=… likely_cause=empty_tenant_or_permanent_endpoint_shape_error`
  WARNING emitted additively alongside the existing exhausted/count-only WARNING
  when the cause of exhaust is the permanent shape error. The existing
  warning's `error_class=` field now reads `VrsEndpointShapeError` rather
  than `TransientApiError`, which is itself a useful operator signal.

## [1.16.0] — 2026-05-12

Template-fill Excel writer. Pointing `--template /path/to/aa_en_BRD_SDR_template.xlsx` at an existing Adobe BRD/SDR `.xlsx` switches the Excel writer to fill mode: each data sheet is located by name + section anchor, the header row is detected by content, and API-derived component data is filled into the rows below — preserving styles, cross-sheet formulas, defined names, column widths, page setup, and every cell the writer doesn't explicitly touch.

### Added
- `--template PATH` modifier flag. Required readable `.xlsx`. When set, every
  resolved `excel` format slot is swapped to `excel-template` (the new format
  key). Aliases (`all` / `reports`) keep producing `excel`; the swap happens
  after alias resolution.
- `--template-organization NAME` modifier flag. String written to
  `Glossary!C2` (the cell every other sheet's `C2` formula references for the
  brand banner). Defaults to the report suite name. Requires `--template`.
- New writer module `output/writers/excel_template.py` (`ExcelTemplateWriter`)
  self-registers under the `excel-template` format key.
- New pure helper module `output/_template_anchors.py` for header detection.
- 5 new logging events: `template_load`, `template_sheet_filled`,
  `template_sheet_skipped`, `template_overflow`, `template_sheet_clipped`.
  The clip event fires when more API components remain than the soft cap
  (max_row + 50) can hold; drops are logged with the count, never silent.

### Dropped (from the v1.16.0 roadmap)
- `--template-overwrite-reserved` — argparse-rejected. The spike listed this
  as a hedge for customer-edited reserved-component rows (`pageName`,
  `linkName`, `campaign`). The cleaner uniform rule is match-by-id, always
  overwrite when the API has data for that id. Customers who hand-edit
  descriptions should edit after generation; the API is the source of truth
  for this writer. Compression posture: 2/3.

### Behavior
- Default behavior unchanged: `--format excel` without `--template` produces
  output byte-equivalent to v1.15.1 (writer-from-scratch path).
- Read-only AA 2.0 invariant preserved: `openpyxl` writes target local
  `.xlsx` files only, never the Adobe Analytics API.
- No new exit codes. Template-validation failures use USAGE (2). openpyxl
  runtime errors bubble as GENERIC (1).
- No snapshot envelope schema bump (still `aa-sdr-snapshot/v4`).
- Watch mode rejects `--template` (NDJSON change-stream posture, not
  file-output workflow). Agent mode naturally rejects via its forced
  `--format json --output -` preset.

### Dependencies
- `openpyxl >= 3.1.0` promoted from dev-deps to runtime deps.

## [1.15.1] — 2026-05-12

Patch release closing three deliberately-deferred items from v1.15.0.

### Added
- `--snapshot-dir <path>` now works for single + batch dispatch
  (was silently ignored — only watch + trending consumed it
  previously). The snapshot directory (and therefore the git repo
  `--git-commit` operates on) can now live anywhere, independent
  of profile resolution.
- Auto-generated watch commit messages now include a
  `(watch cycle <n>)` footer. User-supplied `--git-message <text>`
  remains verbatim — no footer appended.

### Documentation
- Documented the v1.15.0 batch git exit-code escalation behavior
  in the v1.15.0 entry and in AGENTS.md.

### Internal
- Extracted `resolve_snapshot_dir(ns)` from `cli/commands/watch.py` to
  `cli/commands/_shared.py` so generate / batch / watch share one
  precedence chain (`--snapshot-dir > --profile > "default"`). No
  behavioral change for watch mode.

### Behavior
- Default behavior unchanged. No new CLI flags, no new exit codes, no
  envelope schema bump, no new runtime dependencies.
- Read-only AA 2.0 invariant preserved.

## [1.15.0] — 2026-05-11

Git integration. After saving a snapshot (one-shot, batch, or watch cycle),
`--git-commit` stages and commits the per-RSID pathspec to the snapshot
directory's git repo, auto-initializing the directory as a repo on first
use. `--git-push` pushes after each commit. `--git-message` overrides
the auto-generated commit message. Composes naturally with watch mode:
every baseline/change cycle commits, closing the agent-native loop.

### Added
- `--git-commit` modifier flag. After saving a snapshot, stage
  `<snapshot_dir>/<rsid>/*` and commit. Auto-inits the snapshot dir as a
  git repo on first invocation (`.git/`, `README.md`, `commit.gpgsign=false`
  set locally to avoid unattended GPG prompts). Skips commit when there
  is no staged diff (`git diff --cached --quiet`).
- `--git-push` modifier flag. Pushes after a successful commit. Requires
  `--git-commit`. Reads the user's existing `git config` for remote /
  branch / auth — we don't manage credentials.
- `--git-message <text>` modifier flag. Overrides the auto-generated
  commit message verbatim (no template interpolation). Requires
  `--git-commit`.
- `snapshot/git.py` extensions (~150 LOC): `GitOpResult` dataclass,
  `is_git_repository`, `git_init_snapshot_repo`, `git_commit_snapshot`,
  `generate_commit_message`. Reuses the existing `subprocess`-based
  pattern from `git_show` (read path) — no new dependencies.
- `pipeline/single.py`, `pipeline/batch.py`, `pipeline/watch.py` compose
  `git_commit_snapshot` on top of `save_snapshot` without duplicating
  logic. `RunResult.git_op` and `CycleResult.git_op` are new optional
  fields carrying the `GitOpResult` outcome.
- Watch event payload gains an optional `git` block on baseline/change
  events when `--git-commit` is set: `{"committed": bool, "commit_sha":
  str, "pushed": bool}`. On git failure, the original baseline/change
  event still emits, followed by a separate `error` event with
  `error_type="GitCommitError"` or `"GitPushError"`. Schema version
  unchanged (`aa-watch-event/v1` — the additions are additive).
- Three canonical log events: `git_init_repo` (path, initial_commit),
  `git_commit_complete` (rsid, commit_sha, pushed, duration_ms),
  `git_op_failed` (rsid, op, error_class, duration_ms).
- Pre-dispatch validator (`_validate_git_modifiers`) rejects `--git-push`
  and `--git-message` without `--git-commit`, and rejects `--git-commit`
  with non-generating actions (`--diff`, `--stats`, `--list-X`,
  `--trending-window`, `--compare-with-prev`, `--inventory-summary`).

### Roadmap deviations (dropped)
The v1.15.0 row listed "`--git-commit`, `--git-push-on-change`, etc." —
two flags drop from this release.

- **Dropped `--git-init`** — argparse-rejected. cja's `--git-init` is a
  standalone action that initializes a snapshot directory as a git repo.
  aa replaces it with **lazy auto-init**: the first invocation of
  `--git-commit` on a non-repo directory automatically runs the same
  initialization sequence. Detecting `is_git_repository(snapshot_dir)`
  and `git init`-ing if absent costs nothing and matches the agent-mode
  posture of "configure once, run many."
- **Dropped `--git-push-on-change`** — argparse-rejected. The roadmap
  suffix was redundant. `--git-commit` already short-circuits on no-diff
  (`git diff --cached --quiet` skips no-op commits), so "push only on
  change" is the natural behavior of `--git-push` after `--git-commit`.
  The shorter name is cja's; we adopt it for cross-tool UX parity.

Both dropped flags are allowlisted in
`tests/docs/test_agents_md_canonical_sections.py` (v1.10–v1.14 pattern).

### Behavior
- Default behavior unchanged (no `--git-commit` flag → byte-equivalent
  output to v1.14.0).
- Read-only AA 2.0 invariant preserved: git writes are local-filesystem,
  not AA-side.
- Exit codes unchanged. Reuses `ExitCode.SNAPSHOT` (16) on one-shot git
  failure. **Diverges from cja** (which warns and exits 0) for the
  agent-mode deterministic-exit contract.
- Batch git failures escalate to `PARTIAL_SUCCESS` (14) when every SDR
  generated successfully but one or more per-RSID git operations failed.
  Each failed RSID's `error_kind` and `error_message` are surfaced on
  stderr. Matches the single-mode `SNAPSHOT` (16) divergence from cja
  for the agent-mode deterministic-exit contract. If every SDR also
  failed, the existing batch-all-failed precedence still applies.
- Snapshot envelope schema unchanged (v4 from v1.12.0 carries forward).
- No new env vars, no new runtime dependencies (stdlib `subprocess` only).
- Auto-init is idempotent on existing repos.
- `commit.gpgsign=false` is set per-repo via `git config --local`; users
  who want GPG-signed snapshot commits can `git config --unset` inside
  the snapshot dir.

### Internal
- `snapshot/git.py` was previously 44 LOC of read-only `git_show`. v1.15.0
  extends it to ~200 LOC. The boundary holds: every git operation is a
  thin subprocess wrapper. Business logic lives in the pipeline
  orchestrators.
- `RunResult.git_op: GitOpResult | None` and `CycleResult.git_op:
  GitOpResult | None` are additive. Existing consumers ignore the new
  field unchanged.

## [1.14.0] — 2026-05-10

Watch mode. Enters a foreground monitoring loop that fetches, snapshots, and diffs a set of report suites on a repeating interval — emitting structured NDJSON events on stdout so agents and CI pipelines can react to changes without polling the tool themselves.

### Added
- `--watch <RSID>...` — enter the monitoring loop for one or more report suites.
- `--interval Nh|Nd|Nw` — cycle interval, required with `--watch`. Same duration grammar as `--trending-window` and `--keep-since` (e.g. `1h`, `6h`, `1d`).
- `--watch-threshold N` (default `1`) — minimum total change count to emit a `change` event. Pass `0` to emit every cycle including zero-change cycles (heartbeat mode).
- Three canonical log events: `watch_loop_start` (INFO, fires once at dispatch entry, carries `rsids` count, `interval`, `watch_threshold`); `watch_cycle_complete` (INFO, fires once per emitted NDJSON event, carries `cycle`, `rsid`, `change_count`, `emitted`); `watch_loop_stop` (INFO, fires at loop termination, carries `reason` and `cycles_completed`).
- `aa-watch-event/v1` NDJSON schema. Three event types emitted on stdout:
  - `baseline` — first cycle for an RSID, always emitted (no previous snapshot to diff against).
  - `change` — subsequent cycle where `total_changes >= watch_threshold`.
  - `error` — per-RSID fetch failure within a cycle; loop continues.
- `cli/commands/watch.py` (NEW) — watch command entry point and `_LoggingEmitter`.
- `pipeline/watch.py` (NEW) — cycle orchestrator; calls the existing single-RSID fetcher, snapshot store, and comparator.
- `output/watch_event.py` (NEW) — NDJSON event serializer; timestamps are Z-suffixed ISO-8601.
- `redact_text` public alias in `core/logging.py` — scrubs Bearer tokens and secrets from error message strings before they are included in `error` events.

### Roadmap deviations (dropped)
- **`--on-change` is not shipped.** The original roadmap item envisioned a subprocess hook. In practice, `--watch-threshold` controls emission precisely and stdout NDJSON already gives downstream consumers a clean event stream to react to. The v1.10–v1.13 pattern of compressing roadmap complexity into the fewest orthogonal flags applies here: `--watch | jq -c . | xargs ...` is the composable form, not a built-in subprocess spawner. Argparse rejects `--on-change` with the standard unrecognized-argument error.

### Rejected with `--watch`
- `--format` — watch emits NDJSON directly on stdout; per-run output formats do not apply. Rejected with `USAGE` (2).
- `--quality-policy` — the quality engine runs on a completed SDR document; the watch loop does not assemble one. Rejected with `USAGE` (2).
- `--fail-on-quality` — same rationale as `--quality-policy`. Rejected with `USAGE` (2).
- `--interval` or non-default `--watch-threshold` without `--watch` — rejected by the pre-dispatch validator with `USAGE` (2).

### Unchanged
- Default behavior (single SDR / batch / diff / inspect / discovery) — byte-equivalent to v1.13.0.
- Snapshot envelope schema — still `aa-sdr-snapshot/v4` from v1.12.0.
- Exit codes — SIGINT / SIGTERM exit `0`; no new codes added.
- SDK surface — no new `aanalytics2` methods called beyond the existing read surface.
- Environment variables and runtime dependencies — no additions.

## [1.13.0] — 2026-05-10

Drift / trending windows. Applies the snapshot comparator across a
window of snapshots for a single RSID, producing a per-RSID
time-series of component lifecycle counts plus a derived drift
summary. Two new actions ship; one roadmapped flag dropped.

### Added
- `--trending-window <duration> <RSID>...` action — emits a per-RSID
  time-series report from existing snapshot files. Duration grammar
  is `Nh|Nd|Nw` (reuses the retention parser). Default no default —
  duration is required. Three output formats: `console` (default),
  `json` (schema `aa-trending/v1`), `markdown`. Multi-RSID renders
  per-RSID blocks (console / markdown) or wraps in
  `{"reports": [...]}` (json).
- `--compare-with-prev <RSID>...` action — sugar for
  `--diff <RSID>@previous <RSID>@latest`. Uses the existing diff
  resolver, output formats, and flag set. Multi-RSID loops; worst
  exit code wins.
- `snapshot/trending.py` (NEW) — `compute_trending()` orchestrator
  + 6 frozen dataclasses (`WindowSpec`, `ComponentCounts`,
  `LifecycleDelta`, `SnapshotPoint`, `DriftSummary`,
  `TrendingReport`).
- `--snapshot-dir <path>` non-mutex flag — overrides the active
  profile's snapshot directory. Composes with `--trending-window`
  in v1.13.0; other snapshot-aware actions (`--diff`,
  `--list-snapshots`, `--prune-snapshots`) still resolve from
  `--profile` only — opt-in retrofit possible later. Default
  `None` (no behavior change for existing flows).
- `snapshot/_duration.py` (NEW) — `parse_duration()` shared by
  retention (`--keep-since`) and trending (`--trending-window`).
  Pure refactor; existing retention behavior unchanged.
- `output/trending_renderers/` (NEW) — three renderer modules.
- Two INFO log events: `trending_window_resolved` (carries
  `duration`, `start_at`, `end_at`); `trending_compute_complete`
  (carries `rsid`, `snapshot_count`, `total_changes`,
  `volatility_score`).

### Roadmap deviations (dropped)
The v1.13.0 row listed three flags; this release ships two.
- **Removed `--include-drift`** — argparse-rejected. cja's
  `--include-drift` triggers a cross-data-view drift score in its
  org-report flow. aa has no org-report; drift in aa is per-RSID
  lifecycle churn, which is the natural output of `compare()`. A
  separate flag would either duplicate `--trending-window` output
  or invent an aa-specific score and gate it behind redundant
  opt-in. Drift summary is **always included** in
  `--trending-window` output; the cost is a single dict
  comprehension over already-computed `ComponentDiff` records.

Test rejection in `tests/cli/test_v1_13_flags.py` ensures the
removed flag receives a clear argparse error.

### Behavior
- Default behavior unchanged. Both new actions are opt-in.
- `--trending-window` reads existing snapshot files only — no AA
  API calls, no SDR rebuild, no auth required.
- `--trending-window` requires positional RSIDs (no auto-discover);
  no positional → `ExitCode.USAGE` (2).
- Empty window for one RSID → warning + `PARTIAL_SUCCESS` (14);
  empty for all RSIDs → `NOT_FOUND` (13).
- Window upper bound is "now at compute time," not "the most recent
  snapshot's timestamp" — a snapshot taken just outside the window
  is excluded even if it's the most recent on disk.
- `--include-drift` is argparse-rejected; CHANGELOG explains.
- No new exit codes. No new exception classes. No new env vars. No
  new runtime dependencies. No SDK surface change.
- Snapshot envelope schema unchanged (v4 from v1.12.0 carries
  forward).

### Internal
- `snapshot/retention.py::_DURATION_RE` and `_UNIT_TO_HOURS`
  removed; replaced with `from aa_auto_sdr.snapshot._duration
  import parse_duration`. Existing retention tests stay green.
- `snapshot/retention.py::_restore_iso` renamed to
  `restore_iso` (dropped leading underscore — promoted to public
  cross-module API). `snapshot/trending.py::_path_in_window`
  uses it to filter snapshot files into the trending window
  without parsing JSON. No external callers existed before
  v1.13.0 — verified by `grep -rn "_restore_iso"` returning
  zero matches outside `retention.py` itself.

## [1.12.1] — 2026-05-10

Patch release. Polish on top of v1.12.0's quality-engine surface — log
correlation in batch runs, a tighter logging-vocabulary validator, and a
documentation note on a small JSON-output shape change. No new flags, no
new exit codes, no behavior changes for existing flows.

### Changed
- `quality_audit_complete` and `quality_gate_evaluated` log events
  now include the `rsid` extras key. Multi-RSID `--batch` runs can
  correlate every audit / gate decision back to a specific RSID
  without parsing log message bodies. Empty string when the caller
  doesn't supply one (direct `run_audits()` use in tests).
- The two events' message format strings now use keys that match
  their `extra` dict keys exactly (`quality_total=`,
  `quality_by_severity=`) — pre-v1.12.1 the message used `total=` and
  `by_severity=`, which the canonical-event vocabulary validator
  could not unambiguously match against extras keys.

### Fixed
- `tests/core/test_logging_vocabulary.py` validator now uses
  word-boundary matching when inspecting log-message format strings,
  so substring collisions like `severity=` inside `quality_by_severity=`
  no longer false-positive. `src/aa_auto_sdr/sdr/quality.py` is now
  in the instrumented-modules set, so the quality engine's emissions
  are validated alongside other instrumented surfaces.

### Documented
- `PerRsidResult` (the per-RSID record in `--run-summary-json` output)
  carries a new `quality_verdict: str` field as of v1.12.0. The field
  is empty (`""`) when no audits ran; `"pass"` / `"fail"` / `"n/a"`
  when audits + `--fail-on-quality` were active. JSON consumers that
  ignore unknown keys are unaffected; consumers with strict-key
  schemas should add the field to their allowlist. (This shape
  change shipped in v1.12.0; the CHANGELOG note was missed there.)

### Internal
- `tests/cli/test_v1_12_flags.py`: hoisted `argparse` / `logging`
  imports to module top; replaced `cli_main.logger.name` attribute
  reads with the literal `"aa_auto_sdr.cli.main"` so a future logger
  rename surfaces as a clear test failure rather than a silent
  miss-match.
## [1.12.0] — 2026-05-10

Quality severity engine. Promotes v1.9.0 naming-audit findings to a
five-level severity ladder (CRITICAL > HIGH > MEDIUM > LOW > INFO),
adds machine-readable quality reports, and gates CI on quality
breaches via `--fail-on-quality`. Activates the v1.8.0 ValidationCache
scaffold as its first production caller.

### Added
- `--quality-report {json,csv}` — emit a standalone machine-readable
  quality report alongside SDR output. Default filename
  `quality_report_<RSID>_<timestamp>.{json,csv}`.
- `--quality-policy <path>` — JSON policy file. Top-level keys
  `fail_on_quality` and `quality_report`. CLI flags always win over
  policy values. Hyphen / underscore canonicalization; optional
  `quality_policy` / `quality` envelope nesting.
- `--fail-on-quality {CRITICAL,HIGH,MEDIUM,LOW,INFO}` — exit
  `ExitCode.QUALITY` (17) if any issue at or above the threshold
  exists. SDR output and snapshot still emit normally.
- `ExitCode.QUALITY = 17` — new soft-signal exit code (parallel to
  `WARN = 3`); CI-actionable.
- `sdr/quality.py`: `SeverityLevel` (StrEnum), `Issue` (frozen
  dataclass), `run_audits` orchestrator that severity-promotes
  v1.9.0 findings.
- `sdr/quality_policy.py` (NEW) — policy loader, defaults applier,
  report writer.
- ValidationCache integration: `quality.run_audits` is the first
  production caller of the v1.8.0 LRU+TTL cache. Cache key includes
  the severity-table version so v1.12.x mapping changes invalidate.
- Snapshot envelope schema bumps v3 -> v4. Two additive keys inside
  the `quality` block: `issues` and `summary`. v3 envelopes still
  load on v1.12.0.

### Fixed
- `SdrDocument.to_dict()` previously dropped `quality` and
  `fetch_status`. Long-standing gap surfaced by the v1.12.0 work and
  fixed in this release. JSON output for v1.9.0-v1.11.0 users now
  carries the quality block; downstream consumers that ignore
  unknown keys are unaffected.

### Roadmap deviations (dropped)
The v1.12.0 row listed three flags; this release ships all three.
Compression happens at the **policy-schema** and **architecture**
levels:
- **Removed `max_issues` policy key.** cja's policy schema caps issue
  output at N. aa's quality block is compact (severity-promoted v1.9.0
  findings only; no risk of multi-thousand-issue payloads).
- **Removed `allow_partial` policy key.** cja uses this with
  `--fail-on-quality`. aa already has `PARTIAL_SUCCESS` (14) and
  `QUALITY` (17) as orthogonal exit codes.
- **No pandas dependency.** aa's checks operate on normalized
  dataclasses, not dataframes.
- **No per-RSID parallel checks.** aa parallelizes at the batch level
  (v1.8.0); per-RSID checks are O(hundreds), sub-50ms uncached.

Test rejections in `tests/sdr/test_quality_policy.py` ensure the
removed policy keys raise `ConfigError`.

### Behavior
- Default behavior unchanged. None of the three new flags are on by
  default. Existing v1.9.0 audits run with the same outputs plus two
  new keys (`issues`, `summary`) inside the quality block.
- `--quality-report` or `--fail-on-quality` without `--audit-naming` /
  `--flag-stale` auto-enables both audits (logged as
  `quality_auto_enabled`).
- Quality flags outside SDR generation (`--stats`, `--list-X`,
  `--inventory-summary`, `--diff`) exit `USAGE` (2).
- Batch precedence: `PARTIAL_SUCCESS` (14) outranks `QUALITY` (17).
  Build failures are more actionable than quality verdicts; users
  fixing partial failures re-run and then see the gate.
- `BatchResult` gains `quality_verdicts: dict[str, str]` (default
  empty).
- No new exception classes (reuse `ConfigError`). No new env vars.
  No new runtime dependencies.

## [1.11.0] — 2026-05-10

First post-Tier 2 release. `--inventory-summary` cross-RSID aggregate
rollup. One flag adapted from cja's inventory family; one dropped
because the cja semantic doesn't translate to AA's data model.

### Added
- `--inventory-summary [RSID...]` action — emits a cross-RSID
  aggregate rollup of component counts (totals, min, max, avg per
  component type) plus a per-RSID detail block. With no positional
  RSIDs, summarizes every visible report suite (mirrors `--stats`
  precedent). Three output formats: `table` (default), `json`, `csv`.
  Reuses the v1.7.2 `count_only` fetcher path — no new SDK surface.
  Lives in the existing `actions` mutex argparse group, so combining
  it with `--stats` / `--describe-reportsuite` / `--list-X` yields a
  clean argparse error.
- `cli/commands/inventory.py` (NEW) — `run()` handler + `_aggregate()`
  pure helper.

### Roadmap deviations (dropped)
The v1.11.0 row in the roadmap listed two flags; this release ships
one. One flag deliberately removed during spec design:
- **Removed `--inventory-only`** — argparse-rejected. cja uses this
  flag to drop "standard SDR sections" and emit only the inventory
  sheets (`output/inventory/`). aa's SDR document treats calculated
  metrics + segments as first-class sections; aa already has
  `--metrics-only` / `--dimensions-only` (v1.2.0) for component-type
  filtering and `--list-calculated-metrics` / `--list-segments` for
  detail. A separate `--inventory-only` would either duplicate those
  or invent a redundant filter mode.

Test rejection in `tests/cli/test_v1_11_flags.py` ensures the removed
flag receives a clear argparse error.

### Behavior
- Default behavior unchanged. `--inventory-summary` is opt-in.
- `--inventory-summary --format excel` errors with `ExitCode.OUTPUT`
  (15). Allowlist is `{table, json, csv}`.
- Per-RSID fetch failures mark the per-RSID row's components with
  `*` in table output and add a footer disclaimer; `fetch_status`
  appears on the per-RSID JSON row when at least one component is
  non-healthy. Mirrors `--stats` exactly.
- No new exit codes. No new exception classes. No new env vars. No
  new runtime dependencies (stdlib `csv`, `json`).
- No SDK surface change. Snapshot envelope schema unchanged (v3
  carries forward).

## [1.10.0] — 2026-05-09

Tier 2 milestone closes: `--batch` sampling. Three flags adapted from
the CJA `--sample` family; two roadmap-listed flags deliberately
dropped because they target a CJA-only data structure that aa
doesn't build. Mirrors the v1.8.0 (dropped 2/8) and v1.9.0 (dropped
4/8) compression pattern.

### Added
- `--sample N` flag (`--batch`-only): subset N RSIDs from the batch
  list before dispatch. `N >= 1`. When `N >= len(batch)`, the full
  list runs and `BatchResult.sampled = False` (no-op).
- `--sample-seed N` flag: integer RNG seed for reproducible sampling.
  Default: non-deterministic (Python's `random` default).
- `--sample-stratified` flag: group RSIDs by code prefix (split on
  first `.` / `_` / `-`); sample proportionally per group. Without
  this flag, sampling is uniform random.
- Four sampling fields on `BatchResult`: `sampled` (bool),
  `sample_size` (int | None), `sample_seed` (int | None),
  `total_available` (int). All default-valued so existing callers
  continue to construct `BatchResult` unchanged.
- Logging vocabulary gains three keys — `sample_size` (int),
  `sample_seed` (int | None), `sample_strategy` (str: `random` or
  `stratified`) — plus `count_total` (int) for the canonical
  pre-sample population size. All four allowlisted in
  `tests/core/test_logging_vocabulary.py`.
- New canonical INFO event `batch_sampled` (single record per
  sampled batch). Carries `count`, `count_total`, `sample_size`,
  `sample_seed`, `sample_strategy`. Fires only when sampling
  actually applied (`sample_size < len(batch)`).
- `pipeline/sampling.py` (NEW) — pure RNG-driven sampler with
  random and stratified strategies.

### Changed
- `pipeline/batch.py::run_batch` gains three keyword-only sampling
  parameters (`sample_size`, `sample_seed`, `sample_stratified`).
  Existing callers that don't pass them get the v1.9.0 sequential
  / parallel paths unchanged.
- Batch summary banner prints
  `Sampled X of Y RSIDs (strategy=random[, seed=N])` when sampling
  was applied; otherwise the v1.9.0 banner is byte-equivalent.

### Roadmap deviations (dropped)
The v1.10.0 row in the roadmap listed five flags; this release
ships three. Two flags were deliberately removed during spec design:
- **Removed `--memory-limit`** — argparse-rejected. CJA uses this
  flag to guard a cross-DataView component-index dict that aa does
  not build (batch streams to disk; `ValidationCache` is bounded).
  No surface to guard.
- **Removed `--memory-warning`** — argparse-rejected. Same rationale.

Test rejections in `tests/cli/test_v1_10_flags.py` ensure the two
removed flags receive a clear argparse error.

### Behavior
- Default batch invocations (no `--sample`) are byte-equivalent to
  v1.9.0, modulo four extra default-valued fields on `BatchResult`
  (`sampled=False`, `sample_size=None`, `sample_seed=None`,
  `total_available=len(batch)`).
- Per-RSID SDR documents and snapshot files are byte-identical to
  v1.9.0.
- Mode-scoping: `--sample`, `--sample-seed`, `--sample-stratified`
  outside `--batch` exit with `ExitCode.USAGE` (2) and a clear
  error message.
- `--sample N` where `N >= len(batch)` is a no-op: full list runs,
  `BatchResult.sampled = False`.
- No new exit codes. No new exception classes. Snapshot envelope
  schema unchanged (v3 carries forward).

### Other
- Coverage gate ≥90% preserved.
- Vocabulary meta-test extended to recognize the new logging keys.

## [1.9.0] — 2026-05-09

Tier 2 milestone: field-level shaping + naming audits. Four CJA-port
flags adapted to aa_auto_sdr's surface; four roadmap-listed flags
deliberately dropped because they target CJA-only data-model concepts
or are redundant in AA's per-RSID SDR generation (which already
includes names + metadata by default).

### Added
- `--audit-naming` flag: adds a `quality.naming_audit` block to the SDR
  document with case-style counts, prefix groupings, and recommendations
  for mixed-style component sets. Pure post-build pass; no extra API
  calls.
- `--flag-stale` flag: adds a `quality.stale_components` block to the
  SDR document listing components matching stale-keyword regex
  (test/old/temp/deprecated/etc.), version-suffix regex (`_vN`), or
  date-pattern regex (`YYYYMMDD` or `YYYY-MM-DD`). Reasons recorded
  per component.
- `--name-match {exact,insensitive,fuzzy}` flag (default: `insensitive`):
  resolution strategy for `<RSID_OR_NAME>` lookups across all commands.
  `fuzzy` uses `difflib.SequenceMatcher` at threshold 0.85.
- `--extended-fields` flag (in `--diff` mode): includes noisy fields
  (description, tags, category, data_group, extra, compatibility,
  categories, owner_id, created, modified) in diff output. Off by
  default — these fields are now suppressed in default diff output.
- `quality` field on `SdrDocument` (default `None`); top-level `quality`
  key on snapshot envelopes (schema bumped v2 → v3, additive +
  backward-compat).
- New `core/exceptions.py::AmbiguousMatchError` (extends `AaAutoSdrError`,
  maps to existing `ExitCode.NOT_FOUND`).
- `name_match_strategy` log field activated.
- `sdr/quality.py` (NEW) — pure naming-audit + stale-detection module.

### Changed
- `snapshot/comparator.py::compare`: noisy fields (description, tags,
  category, etc.) are now suppressed from diff output by default.
  Pre-v1.9.0 behavior is restored by passing `--extended-fields`. Diff
  output for non-noisy field changes (id, name, type, definition) is
  byte-equivalent to v1.8.0. Note: the `extended_fields` toggle affects
  component fields only; the top-level `quality` block is not diffed
  (see Roadmap deviations — quality-block diffing is deferred).
- `api/fetch.py::resolve_rsid`: gains a keyword-only `name_match`
  parameter (default `"insensitive"`, which preserves pre-v1.9.0
  semantics). New strategies: `exact` (case-sensitive name match)
  and `fuzzy` (SequenceMatcher fallback).
- Snapshot envelope schema: `aa-sdr-snapshot/v2` → `aa-sdr-snapshot/v3`.
  v1 and v2 envelopes remain readable; v3 envelopes are not readable
  by v1.8.0 clients (existing schema-version error fires).

### Roadmap deviations (documented)
The v1.9.0 row in the roadmap listed eight flags; this release ships
four. Four flags were deliberately removed during spec design:
- **Removed `--no-component-types`** — splits "standard vs derived"
  component types, a CJA-only concept (AA has no derived fields).
- **Removed `--lock-stale-threshold`** — belongs to CJA's
  `--org-report` lock subsystem; aa_auto_sdr deliberately has no
  `--org-report` (out of scope per `CLAUDE.md`).
- **Removed `--include-names`** — aa's per-RSID SDR generation
  already includes component names by default. The cja flag exists
  because cja's `--org-report` renders a TABLE where columns are
  opt-in; AA has no equivalent table mode.
- **Removed `--include-metadata`** — aa's SDR document already
  includes report-suite metadata (timezone, segments list, etc.) by
  default.

- **Deferred — quality-block diffing.** Spec §3.6 anticipated that
  `--diff --extended-fields` would also compare `quality.naming_audit`
  and `quality.stale_components` blocks across snapshots. v1.9.0 ships
  the `quality` field on snapshots but `compare()` does not diff it.
  Quality-block diffing is deferred to a future release (likely v1.12.0
  alongside the quality severity engine), where comparison semantics for
  audit results will be designed alongside the severity model.

Test rejections in `tests/cli/test_v1_9_flags.py` ensure the four
removed flags receive a clear argparse error.

### Other
- Coverage gate ≥90% preserved.
- `quality` field is optional (None when neither audit/stale flag
  set); v1.8.0 byte-equivalence preserved for default-flag runs.
- Existing default-flag invocations produce SDR documents and
  snapshots whose deserialized component fields are byte-equivalent
  to v1.8.0 (envelope `schema` field bumps to v3 — version-string
  difference only, not a content change).

## [1.8.0] — 2026-05-09

Tier 2 milestone: parallel batch workers + validation-cache scaffolding.
Workers ship as the headline feature; the cache class lands as
infrastructure for v1.12.0's quality engine. Six v1.7.x cleanup items
deferred during v1.7.2 review also land here.

### Added
- `--workers N` flag on `--batch` runs. Default 1 (sequential, byte-equivalent to v1.7.2). Range 1..16. Uses a `ThreadPoolExecutor` with a single shared `AaClient` across worker threads. Per-RSID log records carry `worker_id` (submission index, 0..N-1).
- `--fail-fast` flag — opt-out of continue-on-error in parallel mode. First worker exception cancels pending futures. Sequential mode (`--workers 1`) ignores the flag.
- `ValidationCache` class in `src/aa_auto_sdr/api/cache.py`. Thread-safe LRU with TTL eviction; `OrderedDict` + `threading.Lock`. Mirrors cja_auto_sdr's `ValidationCache` API. **Cache target deliberately empty in v1.8.0** — no production call sites; v1.12.0's quality engine will be the first caller.
- `--enable-cache`, `--clear-cache`, `--cache-ttl SECONDS` (default 3600), `--cache-size ENTRIES` (default 1000) flags. With `--enable-cache`, a `ValidationCache` instance is constructed and passed through to the worker pool; without it, no cache exists.
- `cache_event` log field — DEBUG-level, values `hit` / `miss` / `evict` / `expire`. Emitted by `ValidationCache` operations.
- `worker_id` log field — INT, emitted on per-RSID records when running parallel. Sequential mode omits the field (preserves v1.7.2 log byte-equivalence).
- `benchmarks/` directory with `v1.7.2_count_only.py` measuring the count_only-vs-full SDK-call-shape speedup. Initial v1.8.0 numbers in `benchmarks/results.md`.

### Changed
- `pipeline/batch.py::run_batch` now dispatches sequential vs parallel based on the new `workers` keyword argument. The existing sequential implementation moves to `_run_sequential` (no behavior change). Callers without the new arg get sequential behavior unchanged.
- `cli/commands/inspect.py::run_list_classification_datasets`: `captured_status` typing tightened from `dict[str, tuple[str, str | None]]` to `dict[str, tuple[FetchStatus, str | None]]` (cleanup item C2).
- `api/fetch.py::fetch_classification_datasets`: bare `_ = count_only` no-op marker replaced with a richer comment pointing at the SDK constraint and the spec's classifications-parity section (cleanup item C6).
- `tests/core/test_logging_vocabulary.py`: `expansion_level` allowed-values extended to include `count_only` (the value already fired from v1.7.2 but wasn't in the allowlist meta-test) (cleanup item C3).

### Roadmap deviations (documented)
The v1.8.0 row in the roadmap listed eight flags; this release ships six. Three flags were deliberately removed during spec design and one new flag added:
- **Removed `--continue-on-error`** — the existing sequential default already continues on error; flag would be redundant.
- **Removed `--shared-cache`** — no implementation under threads (which natively share memory); reserved if a future release adopts a process-based worker model.
- **Removed `--use-cache`** — redundant with `--enable-cache` under our per-run cache design (cross-invocation persistence is out of scope).
- **Added `--fail-fast`** — real behavior change; opts out of the continue-on-error default in parallel mode.

Test rejections in `tests/cli/test_batch_workers_flags.py` ensure attempts to pass the removed flags receive a clear argparse error.

### Fixed
- v1.7.2 cleanup items C1–C6 (test/doc parity, type tightening, benchmark verification). See spec §2.3 for the full list and PR commit log.

### Other
- Coverage gate ≥90% preserved (target: ~92–94% post-release; baseline 93.62% post-v1.7.2).
- Sequential `aa_auto_sdr --batch` runs (without `--workers`) emit log records and snapshot envelopes byte-equivalent to v1.7.2.
- Single shared `AaClient` across worker threads — `aanalytics2` is thread-safe for the read methods this tool uses.

## [1.7.2] — 2026-05-09

Closes VRS hardening Items B + E from the audit spec. Three CLI commands
that PR #27 left as `.data` stop-gaps now fully consume the v1.7.1
`FetchOutcome` channel and surface fetch quality to the user. The same
call sites opt into a `count_only=True` fetcher mode that bypasses the
v1.7.0 reduced-expansion ladder when only counts are needed.

### Added
- `count_only: bool = False` kwarg-only parameter on `fetch_virtual_report_suites` and `fetch_classification_datasets`. For VRS, `count_only=True` calls `extended_info=False` directly, returns `FetchOutcome.healthy(stub_rows)` on success or `FetchOutcome.degraded()` on failure (no fallback to extended_info=True; no ladder). For classifications, the parameter is a documented no-op (the SDK has no expansion knob); accepted for API symmetry.
- `--describe-reportsuite` and `--stats` text/table output: count cells with non-healthy components are rendered with a trailing `*`; a footer lists each non-healthy `(rsid, component_type)` pair plus a generic disclaimer (`* (counts marked with * may be inaccurate; see logs/SDR_*.log)`).
- `--describe-reportsuite` and `--stats` JSON output: each record/row gains an optional `"fetch_status": {component_type: {status, expansion_level}}` field, populated only when at least one component is non-healthy. Plural component-type keys (`virtual_report_suites`, `classifications`).
- `--list-classification-datasets`: when classifications fetch degrades or partial-fetches, a stderr banner appears above the (possibly empty) list — one banner per non-healthy RSID for multi-RSID name lookup. Exit code unchanged (preserves pipeline UX).
- `cli/list_output.py::render_records` gains optional `footers: list[str] | None = None` parameter. Used by describe; ignored by JSON / CSV format paths.
- Helpers in `cli/list_output.py`: `build_footer(records)` and `annotate_cells(records)` shared between describe + stats.

### Changed
- `--describe-reportsuite` and `--stats` now call VRS + classifications fetchers with `count_only=True` internally. For typical orgs with many VRS, this skips the 15-field expansion (a 3–5× speedup on the VRS portion of the call against the v1.7.1 baseline; exact numbers vary by org size).
- `cli/commands/inspect.py::_DESCRIBE_COLS` split into `_DESCRIBE_COLS_TABULAR` (11 cols, used for table + CSV) and `_DESCRIBE_COLS_JSON` (12 cols including `fetch_status`, used for JSON only).

### Fixed
- VRS hardening Item B (latent UX gap from v1.7.1): `--describe-reportsuite` / `--stats` / `--list-classification-datasets` no longer silently render `0` (or an empty list) when Adobe's VRS or classifications endpoint flaps. The console signal makes degraded fetches visible to interactive users who wouldn't otherwise read the rotating log file.
- VRS hardening Item E (latent perf regression since v1.0): describe + stats no longer pull the 15-field VRS expansion just to compute `len()`. Single SDK round-trip per RSID per component-type.

## [1.7.1] — 2026-05-09

Closes VRS hardening Item A from the audit spec — the false-modified-diff
regression that v1.7.0's reduced-expansion ladder created when partial VRS
data lands in snapshots. Same plumbing closes the latent classifications
gap from v1.0 at zero marginal cost.

### Added
- `FetchOutcome[T]` boundary type at `api/models.py` carrying `(data, status, expansion_level)`. Status enum: `"healthy"` / `"partial"` / `"degraded"`. Used internally to plumb fetch quality from `api/fetch.py` through `sdr/builder.py` into the snapshot envelope.
- Snapshot envelope schema bumped to `aa-sdr-snapshot/v2`. Adds `degraded_components: list[str]` and `partial_components: dict[str, str]` top-level keys (always present, possibly empty `[]` / `{}`). Reader accepts both v1 and v2; writer emits v2.
- Diff suppression in all four renderers (console, markdown, json, pr_comment), in both detail and summary modes. When a component-type section comes from a degraded fetch on either side, or a partial fetch with mismatched expansion levels, the comparator suppresses per-row diff and text renderers emit a single annotation (`⚠ <Component> — diff suppressed (<reason>)`); summary-mode tables show `_suppressed_` markers in count cells instead of misleading integers; pr_comment top-line totals and breakdown table exclude suppressed sections; `cli/commands/diff.py::total_changes` (the `--warn-threshold` input) excludes suppressed sections so a degraded snapshot can't spuriously trip `WARN`.
- `ComponentDiff` gains `suppressed: bool` and `suppression_reason: str | None` fields. JSON diff renderer carries these automatically via `dataclasses.asdict`.

### Changed
- Internal: `fetch_virtual_report_suites` and `fetch_classification_datasets` now return `FetchOutcome[T]` instead of `list[T]`. No CLI surface change; user-facing `<RSID>.json` output is unchanged from v1.7.0.
- Internal: `snapshot/schema.py::validate_envelope` is the single source of truth for v1→v2 forward-compat — it mutates v1 envelopes in-place to default the new keys, so every loader path (`load_snapshot`, `resolver._resolve_path`, `_resolve_git`, `_resolve_rsid_at`) gets the same defaulting. v2 envelopes' existing values are not overwritten. Type checks (`list` / `dict`) run uniformly across v1 and v2.

### Fixed
- Snapshot diffs no longer report partial-VRS fetches as "modified" or "removed" rows. v1.7.0's reduced-expansion ladder made partial VRS data routine in snapshots; v1.7.1 plumbs the fetch-status signal end-to-end so the comparator can suppress these false-positive diffs.
- Latent classifications gap (since v1.0): a `fetch_classification_datasets` failure used to silently land in snapshots as an empty list, which a subsequent `--diff` reported as "every classification removed." Now emits `degraded_components: ["classifications"]` and the diff is suppressed.

## [1.7.0] — 2026-05-08

Closes Tier 2 "Retry / backoff knobs" from the feature gap doc, plus
Items C and D from the VRS hardening audit spec.

### Added

- `--max-retries N` (default 3), `--retry-base-delay SECONDS` (default 0.5),
  `--retry-max-delay SECONDS` (default 10.0) under a new "Retry" argparse
  group. Cross-flag mutex (`--retry-max-delay < --retry-base-delay`) exits
  `USAGE` (2) before any work.
- `src/aa_auto_sdr/api/resilience.py` — greenfield module exposing
  `RetryPolicy` (frozen dataclass with validation), `DEFAULT_RETRY_POLICY`,
  `is_retryable(exc)`, `with_retries(fn, *, policy, on_attempt)`. Per
  CLAUDE.md: retry-with-jitter only; no circuit breaker.
- `TransientApiError(ApiError)` typed signal in `core/exceptions.py`. Per
  the 2026-05-08 spike, aanalytics2 0.5.1 sets
  `urllib3.Retry(raise_on_status=False)` so non-2xx responses surface as
  `KeyError`/`ValueError` from the SDK indexing into stub error responses,
  not as `requests.HTTPError`. `_classify_transient_sdk_call` in
  `api/fetch.py` translates these to `TransientApiError` so `is_retryable`
  dispatches on a typed signal.
- Every `client.handle.getX(...)` call in `api/fetch.py` is wrapped via
  either `with_retries(...)` or `_retry_and_normalize(...)`. AST meta-test
  `tests/api/test_retry_threading.py` guards against future drift.
- `_retry_and_normalize` helper at the `api/fetch.py` boundary normalizes
  non-`ApiError` exceptions to `ApiError` so the existing CLI command-level
  `except ApiError` catches translate cleanly to `ExitCode.API` (12).
  Closes a latent v1.6.1 gap where transient fetcher failures would bubble
  past the typed catches and exit 1 + traceback.
- `AaClient.retry_policy` field; `from_credentials` accepts `retry_policy=`
  kwarg. `getCompanyId` bootstrap is wrapped under the same policy.
- Three new canonical events in `LOGGING_STYLE.md`: `retry_attempt` (DEBUG),
  `vrs_expansion_fallback` (WARNING), `vrs_parent_filter` (DEBUG). Five new
  structured fields: `expansion_level`, `pulled`, `filtered`,
  `dropped_no_parent`, `dropped_other_parent`.

### Fixed

- **VRS reduced-expansion ladder (Item C from VRS hardening spec).**
  `fetch_virtual_report_suites` now falls back to `extended_info=False`
  when the full-expansion call exhausts the retry budget, returning
  partial VRS data (id / name / parent_rsid only) instead of the v1.6.1
  empty-list graceful-degrade. Approach C (2-rung ladder) confirmed by
  spike — Approach A's reduced-expansion middle rung would require ~40
  lines of SDK-bypass and is not feasible. The fallback emits a
  `vrs_expansion_fallback` WARNING carrying `expansion_level=minimal`.
  The previous "all rungs fail → return []" floor is preserved as the
  final defense.
- **`vrs_parent_filter` DEBUG record (Item D from VRS hardening spec).**
  When `fetch_virtual_report_suites` drops rows whose `parentRsid` doesn't
  match the requested RSID (or is missing), a structured DEBUG record fires
  with `pulled` / `filtered` / `dropped_no_parent` / `dropped_other_parent`.

### Documentation

- `AGENTS.md`: Output Conventions concrete retry tuning example. New
  `## VRS Reduced Expansion` subsection documents the snapshot-diff
  false-modified caveat pending v1.8.0 (VRS hardening spec Item A).
- `README.md`: retry tuning example.
- `docs/LOGGING_STYLE.md`: three new canonical events activated; expanded
  "Best-effort fetchers" section consolidates v1.7.0 resilience-layer
  narrative.
- Feature gap doc (`docs/superpowers/specs/aa-auto-sdr-feature-gap-vs-cja.md`):
  Tier 2 "Retry / backoff knobs" row struck through with `✅ v1.7.0`.
  VRS hardening spec: Items C and D struck through.

### Reliability

- No new exit codes. No new env vars. No new runtime dependencies.
- v1.6.1 graceful-degrade preserved on full ladder exhaustion (VRS returns
  `[]`, never aborts the SDR).
- v1.6.1 discovery-path `ApiError` normalization preserved unchanged
  (`--list-virtual-reportsuites` still raises clean exit 12; the ladder
  is generate-path only).

## [1.6.1] — 2026-05-08

Patch release. Fixes a hard crash when Adobe's virtual-report-suites endpoint
fails for an org.

### Fixed

- **Generate path** (`aa_auto_sdr <RSID>`):
  `fetch_virtual_report_suites` now catches any exception from the SDK call,
  logs a `WARNING` (with `rsid` / `component_type` / `error_class`), and
  returns `[]` instead of aborting the caller. Field repro: customer org
  returned HTTP 500 from `/reportsuites/virtualreportsuites` four times
  running (initial + three retries); `aanalytics2` 0.5.1 indexes
  `vrsid['content']` on the response envelope without checking for an error
  shape, raising `KeyError: 'content'`. The exception bubbled up through
  `fetch_virtual_report_suites` → `build_sdr` → CLI and killed the entire
  generate run after every other component (331 dimensions, 122 metrics,
  16 segments, 0 calculated metrics) had already fetched cleanly. Mirrors
  the long-standing best-effort pattern used for classifications. The 500
  itself is server-side and out of scope for this tool — the customer's VRS
  list will appear empty until Adobe resolves the endpoint failure, but the
  rest of the SDR now generates normally.
- **Discovery path** (`--list-virtual-reportsuites`):
  `fetch_virtual_report_suite_summaries` now normalizes any SDK-side
  exception (e.g. raw `KeyError`, `RuntimeError`) to `ApiError` so the CLI's
  existing typed-catch contract returns exit code `API` (12) with a clean
  error message instead of an unhandled-exception traceback. Discovery does
  NOT graceful-degrade like the generate path — silently returning `[]` on
  a broken endpoint would falsely suggest the org has no VRS, hiding the
  failure from a user who explicitly asked for the list.

### Tests

- `tests/api/test_fetch.py`: added
  `test_fetch_virtual_report_suites_returns_empty_on_wrapper_error`,
  `test_fetch_virtual_report_suite_summaries_raises_api_error_on_wrapper_failure`,
  and `test_fetch_virtual_report_suite_summaries_passes_through_api_error`.
  Field-shape `KeyError("content")` is the side effect for the failure tests.
- `tests/api/test_fetch_logging.py`: added
  `test_virtual_report_suites_failure_emits_warning` (generate path —
  asserts structured `rsid` / `component_type` / `error_class` fields on
  the WARNING record) and
  `test_virtual_report_suite_summaries_failure_normalizes_to_api_error`
  (discovery path — asserts `ApiError` is raised, no WARNING).

## [1.6.0] — 2026-05-07

Closes Tier 2 "Agent mode" from the feature gap doc.

### Added

- `--agent-mode` CLI preset that defaults `--format json --output - --log-format json` for options the user did not explicitly pass. Explicit user options always win. (Spec §4.1.)
- `cli/option_resolution.py` — explicit-long-option detector (recognizes `--option value` and `--option=value` forms).
- `cli/agent_output.py` — per-command-family stdout capability resolver. Generate / batch suppress the agent-mode `--output -` default (no stdout-capable format); diff / discovery / inspection / stats stream JSON or CSV on stdout under `--agent-mode`.
- Repo-root [`AGENTS.md`](AGENTS.md) — machine-readable contract for unattended / agent-driven runs. Sections covering setup, auth, command reference, exit codes, output conventions, file conventions, agent integration, and see-also.
- `agent_mode: bool` structured field on `run_start`, `run_complete`, and `run_failure` log records (NDJSON-visible under `--log-format json`). Lets log-aggregation queries filter agent-driven runs without joining on `argv_summary`. Spec §4.5 specified `run_start` only; round-1 review extended it to the other two so failure / completion records can be correlated by the same field.

### Changed

- **Argparse abbreviations of long options now reject** instead of silently expanding. Forms like `--prof myprofile` (for `--profile`), `--forma json` (for `--format`), and `--list-rs` (for `--list-reportsuites`) error with `unrecognized arguments` under v1.6.0. The change closes a correctness gap in `--agent-mode`: the explicit-option detector that backs the preset only recognizes canonical long forms, so an abbreviation that argparse silently expanded would have let the preset overwrite the user's explicit choice. Workaround for any pinned scripts: run `aa_auto_sdr --help` and replace each abbreviated flag with its canonical long form. (Set via `allow_abbrev=False` on the parser; round-2 Codex review.)
- **`--output -` and `--run-summary-json -` now consistently imply `--quiet`.** Previously v1.5 advertised this contract in `--quiet` help text but did not enforce it at the logger level — INFO records still landed on stderr alongside stdout JSON. v1.6.0 derives the effective `--quiet` from the resolved output path before `setup_logging` runs, so console INFO chatter is silenced whenever output is stdout-bound. Errors / warnings still print on stderr, the log file is unaffected (`RotatingFileHandler` level is independent), and explicit `--quiet` users see no change. (Round-2 Codex review.)

### Removed

- None.

### Reliability

- No new exit codes. No new env vars. No new runtime dependencies. Existing `--run-summary-json -` + `--output -` mutex (exit `OUTPUT` 15) preserved; `--agent-mode --run-summary-json -` triggers it before any work.

### Tests

- `tests/cli/test_option_resolution.py`, `tests/cli/test_agent_mode_preset.py`, `tests/cli/test_agent_output_resolver.py`, `tests/cli/test_agent_mode_mutex.py`, `tests/cli/test_agent_mode_logging.py`, `tests/cli/test_agent_mode_smoke.py`, `tests/docs/test_agents_md_canonical_sections.py`. ~40 new test cases.
- v1.5 INFO budget asserted unchanged by `tests/core/test_logging_info_budget.py` (`agent_mode` field added to existing `run_start` record; no new record).

## [1.5.0] — 2026-04-29

Third Tier 2 release. **Closes the Tier 2 logging gap**: completes
codebase-wide instrumentation per the binding `LOGGING_STYLE.md` contract,
activates the two reserved canonical events from v1.4, and lands three
v1.4-review carry-over fixes. After this release, the gap doc shows
Tier 2 logging as closed.

### Added

- ~89 logger calls across 22 newly-instrumented modules (codebase total post-v1.5: ~110 calls across 26 modules). Breakdown: `api/fetch.py` (13 — six `component_fetch` INFO + classifications WARNING + 4 metadata DEBUG/ERROR), all five `output/writers/*` (one `output_write` INFO each), `sdr/builder.py` (2 DEBUG), 10 `cli/commands/*` modules (50 calls = 24 entry-function lifecycle pairs + 2 print conversions), `core/credentials.py` (10 — duplicated INFO across four resolve branches), `core/profiles.py` (4), `snapshot/comparator.py` (1), `snapshot/resolver.py` (3), `snapshot/git.py` (1).
- Two canonical events activated: `component_fetch`, `output_write`. Total active canonical events: 10 (was 8).
- Five vocabulary fields activated/added: `component_type`, `format`, `command`, `creds_source`, `snapshot_spec`.
- 12 new test files / ~50 test functions / ~75 parametrized cases. New: per-component fetch logging (`tests/api/test_fetch_logging.py`), parametrized writer logging (`tests/output/test_writer_logging.py`), builder logging, command logging across 10 modules, credentials logging, profiles logging, three snapshot logging files, INFO budget assertion (`tests/core/test_logging_info_budget.py`), `exc_text` JSON parity (`tests/core/test_logging_exc_text_json.py`), `stack_info` redaction coverage (`tests/core/test_logging_stack_info_redaction.py`).
- `docs/LOGGING_STYLE.md`: vocabulary table + canonical events flips, INFO budget table refreshed for v1.5 line counts, new subsections "Per-component fetch records" and "Output file write records."
- `docs/CONFIGURATION.md`: ten-event "Reading the log file" enumeration; new "Per-RSID instrumentation (v1.5.0)" and "Reading credential resolution (v1.5.0)" subsections.

### Changed

- Three progress prints in `cli/commands/{generate,batch}.py` and one warning print in `cli/commands/batch.py` move to logger records: now persisted to log file and gated by `--quiet`. Specifically: `using credentials from: <source>` (both files), the elif/else of `using report suite: <rsid>` in generate.py (the multi-name match `'name' matches N report suites:` print is preserved), `warning: prune failed for <rs>: <exc>` in batch.py, and one `warning: classifications fetch failed (...)` from `api/fetch.py`. **No user-facing result prints (`wrote: <path>`, batch summary banner, multi-name match line, `DRY RUN ...`) are converted.**
- `tests/core/test_logging_redaction_regression.py`: migrated from manual `try/finally` teardown to autouse-fixture pattern matching sibling v1.4 logging test files (v1.4 review carry-over #2). Behavior unchanged.
- `tests/core/test_logging_vocabulary.py`: dropped v1.4 reserved-events exemption; expanded module enumeration from 4 files to 26; extended keyword-to-extras map with v1.5 vocabulary additions.

### Fixed

- `core/logging.JSONFormatter.format` now surfaces `record.exc_text` in NDJSON output when truthy. v1.4's `SensitiveDataFilter` already pre-formats and redacts the traceback; v1.4 excluded it via the reserved-fields filter, leaving JSON consumers (Splunk/ELK/Datadog) without traceback parity. v1.5 surfaces it (already-redacted, safe to emit). Pre-existing v1.3 behavior; not a regression. Closes v1.4 review carry-over #1. **Forward-compatibility-only:** no current call site uses `logger.exception` per v1.4 style guide §6.3 (which prefers `logger.error(..., extra={"error_class": ...})`), so the fix has no immediate effect on any v1.5 record. It activates the moment a future module uses `logger.exception` with `--log-format=json`.

### Notes

- `LOG_LEVEL` env var, `--log-level`, `--log-format`, `--quiet` from v1.3 continue to control the new records.
- `worker_id` and `cache_event` vocabulary fields stay reserved; they activate when parallel batch workers and validation cache ship as separate Tier 2 releases.
- INFO budget at default level grows: single-RSID `--format excel` = 19 lines (was 8–12 in v1.4), batch ≈ 12 + 9N (was 9 + 2N). Justified by the v1.5 success criterion that customer-shared logs answer "for each RSID processed: which component types were fetched and how many" without re-running the tool. RotatingFileHandler defaults (10 MB / 5 backups) handle even N=200 batch runs comfortably.
- Tier 2 logging is **closed.** The next picks are parallel batch workers (recommended first), retry/backoff CLI knobs, validation cache, agent mode, sampling, memory caps, naming audits, field-level shaping. Each ships separately.
- No new exit codes; no new runtime dependencies; no breaking change to CLI surface.

## [1.4.0] — 2026-04-28

Second Tier 2 release. Wires the v1.3 logging framework into the four
modules where customer-shared log triage starts. Lands the binding
`docs/LOGGING_STYLE.md` so future instrumentation passes have a contract.

### Added

- `docs/LOGGING_STYLE.md` — binding style guide. Levels table, structured-
  fields vocabulary, ten canonical event names (eight active in v1.4, two
  reserved for v1.5), message-style rules, de-dup rule.
- 21 `logger.*(...)` call sites across `api/client.py` (5), `cli/main.py`
  (4), `pipeline/batch.py` (4), `snapshot/store.py` (8).
- Eight v1.4-active canonical events: `run_start`, `run_complete`,
  `run_failure`, `rsid_start`, `rsid_complete`, `rsid_failure`,
  `auth_failure`, `snapshot_save`.
- Two reserved canonical events for v1.5: `component_fetch`, `output_write`.
- `batch_id: str` on `BatchResult` — internally generated 8-char hex,
  emitted on every `pipeline/batch.py` log record so a customer-shared
  batch log is grep-able by batch.
- 24 new tests covering per-module event emission, vocabulary drift
  (AST meta-test), NDJSON schema (golden fixture for `run_complete`), and
  redaction regression for the rendered-message, non-str ``record.msg``,
  and ``exc_info`` traceback paths at new call sites.
- `docs/CONFIGURATION.md` — "Reading the log file (v1.4.0)" subsection
  enumerating the eight active events.

### Changed

- `cli/main.run` extracts `_dispatch(ns, parser) -> int` so `run_start`,
  `run_complete`, and `run_failure` have well-defined emit points around
  a single try/except. Behavior is otherwise unchanged — every previously
  reachable `ExitCode` value is still reached on the same input.
- `snapshot/store.prune_snapshots` — per-file `OSError` on `unlink` is now
  logged at WARNING and the loop continues, instead of aborting the whole
  prune. Multi-RSID prunes no longer fail on a single corrupt/locked file.

### Fixed

- `core/logging.SensitiveDataFilter` — redaction now applies to the
  rendered `record.msg % record.args` instead of msg/args separately. The
  v1.3 surface left a leak shape where a credential lived in an arg with
  surrounding context (e.g. `"Bearer"`, `"Authorization:"`) in the format
  string, defeating per-component redaction. Existing redaction patterns
  unchanged; only the application point shifted. Caught by the v1.4
  regression guard at `tests/core/test_logging_redaction_regression.py`.
- `core/logging.SensitiveDataFilter` — also closes two adjacent v1.3 leak
  shapes: (a) non-str `record.msg` (e.g. `logger.error(some_exc)` where the
  exception's `str()` carries a token) is now coerced and redacted before
  format time; (b) `record.exc_info` tracebacks from `logger.exception(...)`
  / `exc_info=True` are pre-formatted, redacted, and stuffed into
  `record.exc_text` with `exc_info` cleared so the formatter cannot
  re-render the raw traceback. Both paths covered by regression tests.

### Notes

- `LOG_LEVEL` env var, `--log-level`, `--log-format`, `--quiet` from v1.3
  continue to control the new records.
- Reserved events (`component_fetch`, `output_write`) and reserved fields
  (`worker_id`, `cache_event`) are documented but unused in v1.4. They
  activate in v1.5 alongside `api/fetch.py` / `output/writers/*`
  instrumentation and parallel-batch / validation-cache features.
- Tier 2 carryover (parallel batch workers, retry/backoff CLI knobs,
  validation cache, agent mode, sampling, memory caps, naming audits,
  field-level shaping) — defer to v1.5+.

## [1.3.0] — 2026-04-28

First Tier 2 release. Adds structured per-run logging — the only
infrastructure parity gap from `cja_auto_sdr` that subsequent Tier 2 work
(parallel workers, retry/backoff knobs, validation cache) depends on for
debuggability.

### Added

- `core/logging.py`: trimmed port of the CJA equivalent. Provides
  `setup_logging(namespace)` (single call site from `cli/main.run()`),
  `infer_run_mode(namespace)`, `SensitiveDataFilter` (redacts bearer
  tokens, `Authorization:` headers, `client_secret=` and `access_token=`
  query/body values — case-insensitive, full-value-to-EOL for
  `Authorization:`), and `JSONFormatter` (NDJSON; Splunk/ELK/Datadog
  ingest directly).
- `--log-level {DEBUG,INFO,WARNING,ERROR,CRITICAL}` flag (default `INFO`,
  with `LOG_LEVEL` environment-variable fallback).
- `--log-format {text,json}` flag (default `text`).
- `--quiet` / `-q` flag. Suppresses INFO console output. Errors and final
  result paths still print. **The log file is unaffected.**
- `--color-theme {default,accessible}` flag for the diff renderer.
  `accessible` swaps green/red → blue/orange for red-green deuteranopia.
- `logs/` directory at the working directory. Per-run timestamped files:
  `SDR_Generation_<RSID>_*.log`, `SDR_Batch_Generation_*.log`,
  `SDR_Diff_*.log`, `SDR_Run_*.log` (catch-all). `RotatingFileHandler`
  at 10 MB / 5 backups. Best-effort: a `mkdir` failure (PermissionError
  or OSError) falls back to console-only with a stderr warning.
- Five-record INFO startup banner per run (log file path, version,
  Python+platform, dependency versions, run mode/level/format) — always
  emitted to file regardless of `--quiet`.
- Meta-test (`tests/meta/test_no_direct_logging_outside_core.py`)
  enforcing that only `core/logging.py` instantiates handlers / calls
  `basicConfig` / `dictConfig` / `fileConfig`. Other modules use
  `logging.getLogger(__name__)` only.
- ~50 new tests covering run-mode inference (11 modes), file-handler
  wiring, mkdir fallback, redaction (4 patterns + case-insensitive +
  Basic/Digest non-Bearer schemes + setup_logging integration),
  NDJSON schema, --quiet semantics, palette switch.

### Changed

- New `setup_logging()`-emitted banner / progress records go to **stderr**
  (so `aa_auto_sdr <RSID> --output -` keeps stdout clean for piping).
  Existing command stdout/stderr behavior is unchanged: final result
  prints (file paths, `--show-config` output, list-reportsuites tables)
  still go to stdout exactly as before.
- `core/colors.py` learns a `set_theme()` switch consulted by `success()`
  and `error()`. `bold()` and `warn()` are theme-agnostic.

### Notes

- `logs/` is git-ignored.
- Tier 2 carryover (parallel batch workers, retry/backoff CLI knobs,
  validation cache, agent mode, sampling, memory caps, naming audits,
  field-level shaping) — defer to v1.4+.
- No exit-code changes. No new policy.

## [1.2.3] — 2026-04-28

Cosmetic alignment release. Brings two internal SCOPES strings — the
`--sample-config` template and the `--explain-exit-code 11` AUTH block —
into line with the no-space comma-separated form declared canonical in
`docs/CONFIGURATION.md` and used by every example in README / QUICKSTART /
CONFIGURATION since #15. No new flags, no new exit codes, no behavior
change. Existing config files using the comma-with-space form continue to
authenticate unchanged (the `aanalytics2` SDK normalizes whitespace before
requesting tokens).

### Changed

- `--sample-config` template emits
  `"scopes": "openid,AdobeID,additional_info.projectedProductContext"`
  (no spaces) — matches the user-facing examples a reader sees in the
  docs.
- `ExitCode.AUTH` explanation (`--explain-exit-code 11`) lists the
  verified-minimum SCOPES as `openid,AdobeID,additional_info.projectedProductContext`
  (no spaces).
- `CLAUDE.md` verified-minimum SCOPES reference switched to the no-space
  canonical form, with a note pointing at `docs/CONFIGURATION.md` as the
  source of truth for the format.

## [1.2.2] — 2026-04-27

Cleanup release. Retires the dead `SANDBOX` config field (collected by
`--profile-add` / `SANDBOX` env var / `config.json` but never forwarded
to `aanalytics2.configure()` — confirmed dead by the post-#12 review
trail). Aligns two internal SCOPES defaults with the comma-separated
form used in every user-facing doc example.

### Changed

- `Credentials` dataclass loses its `sandbox` field. `_from_dict` and
  `_from_env` no longer read `sandbox` / `SANDBOX`. Pre-existing
  `config.json` and `~/.aa/orgs/<name>/config.json` files containing
  `"sandbox": null` (or any value) continue to load — the loader
  silently ignores unknown keys (regression-tested via
  `test_legacy_sandbox_key_in_config_is_ignored`).
- `--profile-add` no longer prompts for a SANDBOX value. The written
  profile JSON contains the four required keys only.
- `--show-config`, `--config-status`, and `--profile-show` no longer
  emit a `sandbox:` line.
- `--sample-config` template emits `{org_id, client_id, secret, scopes}`
  only; the `scopes` default switches from space-separated to
  comma-separated (matches every example in README / QUICKSTART /
  CONFIGURATION and the `aanalytics2.importConfigFile` path).
- `ExitCode.AUTH` explanation (`--explain-exit-code 11`) lists the
  verified-minimum SCOPES as `openid, AdobeID, additional_info.projectedProductContext`
  (comma-separated, matching the user-facing examples).
  *Superseded by 1.2.3 — the no-space form `openid,AdobeID,additional_info.projectedProductContext`
  is the canonical form going forward.*

### Removed

- `SANDBOX` env var is no longer read.
- `"sandbox": null` removed from `config.json.example` and from the
  `docs/CONFIGURATION.md` Option-3 JSON example.
- `tests/core/test_credentials_resolve.py::test_sandbox_propagates_from_env`
  deleted (the env var is no longer plumbed).

### Docs

- `docs/CONFIGURATION.md`: heading `## Multi-org / sandbox setups`
  renamed to `## Multi-org setups`; `--show-config` diagnostics line
  no longer mentions "the sandbox value".
- `docs/superpowers/specs/aa-auto-sdr-feature-gap-vs-cja.md`: rolling
  tracker bumped to v1.2.2.

## [1.2.1] — 2026-04-27

Polish release closing all seven Minor (M-1 … M-7) findings from the
independent v1.2 code review.

### Added

- `--show-timings` reactivated — emits a per-stage timings block (auth,
  resolve, build, write, snapshot) to stderr at end of run for both
  `<RSID>` and `--batch` flows. (M-7)
- `--run-summary-json PATH` reactivated — emits a structured JSON
  summary of the run (per-RSID outcomes, durations, optional timings)
  to a file or stdout (`-`). (M-7)
- `api.fetch.fetch_report_suite_summaries(client)` — typed wrapper
  that returns a sorted list of `ReportSuiteSummary` instances.
  Replaces the v1.0–v1.2 pattern of CLI command code calling
  `fetch._records(client.handle.getReportSuites(...))` directly. (M-1)
- `api.fetch.fetch_virtual_report_suite_summaries(client)` — equivalent
  typed wrapper for VRS list views; introduced as a Task-2 follow-up
  when the M-1 meta-test surfaced the second offender. (M-1)
- `api.models.ReportSuiteSummary` and `api.models.VirtualReportSuiteSummary`
  dataclasses — lightweight RS / VRS summaries (rsid + name [+ parent_rsid])
  for list-style CLI views. (M-1)
- Read-only meta-test extended: `tests/api/test_read_only_contract.py`
  now also fails CI if any module under `src/aa_auto_sdr/cli/commands/`
  reaches into `client.handle.<sdk-method>(...)` directly. (M-1)
- Regression tests for `$GITHUB_STEP_SUMMARY` reflecting the FULL diff
  even when `--show-only` / `--max-issues` filter the rendered output. (M-4)
- Regression test for `--diff-labels foo bar` (no `A=`/`B=` prefix) being
  accepted. (M-5)

### Changed

- `cli/commands/{stats,interactive,discovery}.py` migrated to the
  typed `fetch_report_suite_summaries` / `fetch_virtual_report_suite_summaries`
  wrappers. No user-visible behavior change. (M-1)
- `ExitCode.AUTH` explanation reworded: lists the verified-minimum
  three scopes (`openid AdobeID additional_info.projectedProductContext`)
  and frames `read_organizations` + `additional_info.job_function` as
  recommended for fuller endpoint coverage. Matches commit `4fcf155`. (M-3)
- `ExitCode.USAGE` explanation gains a bullet documenting the new
  `--prune-snapshots` non-interactive refusal scenario. (M-3 / M-6)
- `core/run_summary.py` module docstring refreshed now that
  `--run-summary-json` is wired. (M-2)
- `core/timings.py` gains `format_report(records=None)` rendering helper
  used by `--show-timings`. Supporting library only — no behavior change
  when the flag is unset.

### Breaking changes

- **`--prune-snapshots` non-interactive refusal exit code changed:
  `OK` (0) → `USAGE` (2).** v1.2.0 returned exit 0 when invoked on
  non-interactive stdin without `--yes` (printing `aborted` and silently no-op'ing).
  v1.2.1 returns exit 2 with a clearer message naming `--yes`. CI scripts
  that relied on the old exit 0 to mean "no-op success" need to either
  pass `--yes`, pipe `yes |`, or expect exit 2. (M-6)

### Technical

- No new exit codes; M-6 maps a new scenario onto existing `USAGE` (2).
- No new runtime dependencies.
- Read-only AA + API 2.0-only meta-tests continue to gate; the new
  CLI-commands meta-test joins them.
- Test count: 670 → ~700. Coverage gate (≥ 90%) preserved.

## [1.2.0] — 2026-04-27

Polish release closing all remaining Tier 1 gaps from the AA-vs-CJA review.

### Diff polish

- `--quiet-diff` suppresses unchanged trailers; show only changed sections (console + markdown).
- `--diff-labels A=… B=…` overrides Source/Target labels in renderer output.
- `--reverse-diff` swaps a and b before compare.
- `--warn-threshold N` exits 3 (`WARN`) when total changes ≥ N. **New exit code.**
- `--changes-only` drops component types with no changes from rendered output.
- `--show-only TYPES` restricts diff output to listed component types (CSV).
- `--max-issues N` caps each component's added/removed/modified list to N items in render.

### CI integration

- When `$GITHUB_STEP_SUMMARY` is set, `--diff` also appends a markdown render to that file. No flag needed; uses the full unfiltered report so CI surfaces are never trimmed.

### Discovery / UX

- `--stats [<RSID>...]` action — per-RSID component counts without full SDR build (table or json).
- `--interactive` action — pick an RSID from a numbered menu; emits chosen RSID(s) to stdout for shell composition.
- `--open` opens generated output in OS default app after writing (cross-platform; best-effort).
- `--yes` / `-y` skips confirmation prompts.

### Operational

- `--dry-run` extended to `<RSID>` and `--batch`: shows would-be output paths without writing. Auth round-trip still runs to validate credentials.
- `--prune-snapshots` (without `--dry-run`) now prompts for confirmation; `--yes` skips. Non-tty stdin (CI) refuses to prompt and aborts safely.

### Generation modifiers

- `--metrics-only` / `--dimensions-only` (mutex) — slim the SDR. Skips the API calls for excluded types (real perf win on large RSes).

### Config introspection

- `--config-status` prints the full credential resolution chain (more verbose than `--show-config`).
- `--validate-config` validates credential shape without calling Adobe (`org_id` must end `@AdobeOrg`, all required fields present).
- `--sample-config` emits a `config.json` template to stdout.

### Breaking changes

- **`--profile-import` no longer silently overwrites an existing profile.** It now exits 10 with a remediation message; pass `--profile-overwrite` to allow replacement. Users with existing scripts that overwrite need to add the flag.

### Technical

- New exit code `3` (`WARN`) for `--warn-threshold` exceeded. `--exit-codes` table now has 11 codes.
- `core/timings.py` — lightweight `Timer` context manager (library; not yet wired to a CLI flag).
- `core/run_summary.py` — `RunSummary` + `PerRsidResult` dataclasses (library; not yet wired to a CLI flag).
- `core/_open.py` and `core/_confirm.py` — small platform-aware helpers.
- `output/diff_renderers/_filters.py` — pure post-compare filter (changes_only, show_only, max_issues). Keeps the canonical `DiffReport` intact for downstream JSON consumers.
- `sdr/builder.py::ComponentFilter` — selects which component types `build_sdr` fetches. Pure dataclass; default = all True.
- No new runtime dependencies.
- Read-only AA + API 2.0-only meta-tests continue to gate.
- Test count: 558 → 670+ (~110 new).

## [1.1.0] — 2026-04-26

The first feature release after v1.0.0. Closes the three highest-ROI gaps from the AA-vs-CJA feature gap review, plus a CLI ergonomics upgrade.

### Generation ergonomics

- **Auto-batch:** passing 2+ identifiers on the command line now routes to batch mode automatically — `aa_auto_sdr rs1 rs2 rs3` works without `--batch`.
- **Mixed RSIDs and names:** RSIDs and case-insensitive names can be combined in one invocation — `aa_auto_sdr dgeo1xxpnwcidadobestore "Adobe Store" demo.prod`.
- `--batch` flag is preserved for backward compatibility; mixing it with positional RSIDs returns exit 2 with a clear error.

### Snapshot lifecycle

- `--auto-snapshot` saves a snapshot per RSID on `<RSID>` and `--batch <RSIDs...>` runs (requires `--profile`). Collapses with `--snapshot` to a single save when both are set.
- `--auto-prune` applies retention policy after auto-save.
- `--keep-last N` and `--keep-since <int><h|d|w>` retention rules (mutually exclusive — pick one).
- `--list-snapshots [<RSID>]` action — table or json output (requires `--profile`).
- `--prune-snapshots [<RSID>]` action — applies policy and deletes; supports `--dry-run`.

### Diff UX

- `--side-by-side` renders modified-component fields with before/after columns (console; markdown's existing layout already provides Before/After columns).
- `--summary` collapses diff output to per-component-type counts.
- `--ignore-fields description,tags` skips listed fields at every nesting level during compare. Filtering happens in the comparator, so the resulting `DiffReport` is clean for piped JSON consumers.
- `--format pr-comment` — new diff renderer optimized for GitHub PR comments, with collapsible `<details>` blocks and a 60K-char length cap.

### Profile parity

- `--profile-list` lists profile names (table or json).
- `--profile-test NAME` performs a real OAuth + `getCompanyId()` round trip and prints PASS/FAIL.
- `--profile-show NAME` prints profile fields with masked client_id (no secret).
- `--profile-import NAME FILE` imports a JSON file as a profile (validates required fields).

### Technical

- No new exit codes — new failure modes map onto existing `CONFIG` (10), `AUTH` (11), `OUTPUT` (15), `SNAPSHOT` (16). `--exit-codes` table unchanged; `--explain-exit-code` text expanded.
- Snapshot filename parsing now accepts both `+HH:MM` offset and `Z` UTC suffix (matching `snapshot/schema.py`); unparseable filenames are kept rather than deleted (fail-closed safer default).
- `captured_at` field in `--list-snapshots --format json` is now canonical ISO-8601 (with colons), not the filesystem-mangled stem.
- No new runtime dependencies.
- Read-only AA enforcement and API 2.0-only meta-tests continue to gate.
- Test count: 546 (up from 446 in v1.0.0).

## [1.0.0] — 2026-04-26

The first production release.

### What's in 1.0.0

- **Generation** of Solution Design Reference (SDR) documentation for one (`aa_auto_sdr <RSID>`) or many (`--batch RSID...`) Adobe Analytics report suites. Five output formats (Excel, CSV, JSON, HTML, Markdown) plus four aliases (`all`, `reports`, `data`, `ci`).
- **Discovery & inspection** commands without generating a full SDR: `--list-reportsuites`, `--list-virtual-reportsuites`, `--describe-reportsuite`, `--list-{metrics,dimensions,segments,calculated-metrics,classification-datasets}`, with `--filter`, `--exclude`, `--sort`, `--limit`.
- **Snapshot save** (`--snapshot`) and **`--diff <a> <b>`** between any two snapshots — the "version control of SDR" capability. Tokens: bare path, `<rsid>@<ts>`, `<rsid>@latest`, `<rsid>@previous`, `git:<ref>:<path>`. Three renderers: console, JSON, Markdown.
- **Authentication** via OAuth Server-to-Server (env vars, named profile, `.env`, or `config.json` — checked in that precedence order).
- **Read-only** against Adobe Analytics, **forever**. CI-enforced via meta-test scanning `src/aa_auto_sdr/api/` for any write-shape SDK call.
- **API 2.0 only.** No legacy 1.4 paths anywhere. CI-enforced via meta-test.
- **Fast-path actions** complete in <100ms: `-V`/`--version`, `-h`/`--help`, `--exit-codes`, `--explain-exit-code <CODE>`, `--completion {bash,zsh,fish}`.
- **Machine-readable error envelope** on stderr for pipe-path failures (`--output -` / `--format json|markdown`).
- **CI** gates on Linux, macOS, and Windows: tests + 90% coverage, ruff lint + format, version-sync, wheel build + smoke-install (`release-gate.yml`).
- **Documentation** covering quickstart, CLI reference, configuration, snapshot/diff, and output formats. README mirrors the `cja_auto_sdr` structure (sister-project parity for users moving between AA and CJA).
- **`sample_outputs/`** in the repo so anyone can browse representative outputs without installing.
- **`pyproject.toml`** classifiers promoted to `Development Status :: 5 - Production/Stable`. Wheel + sdist build cleanly via `uv build`.

### Out of scope (deferred)

- **PyPI publish.** The repo is publish-ready (wheel builds, gates pass, metadata is correct), but the actual upload to pypi.org is not part of v1.0.0. Future v1.1+ may add `publish.yml` with trusted publishing.
- **`core/logging.py` structured logging.** Defer.
- **`--stats` summary command.** Dropped.
- **Quality / validation engine, drift trending, circuit breakers, API auto-tuning.** Out of scope; defer indefinitely.
- **`docs/CONFIGURATION.md` / `docs/SNAPSHOT_DIFF.md` / `docs/OUTPUT_FORMATS.md` further deepening.** First cuts shipped in 1.0.0; expansions on demand.

## [0.9.0] — 2026-04-26

### Added
- `--exit-codes`: list every exit code with a one-line meaning. Fast-path action (no pandas/aanalytics2 import).
- `--explain-exit-code <CODE>`: paragraph-form explanation including likely causes and a "What to try" remediation block. Fast-path action.
- `--completion {bash,zsh,fish}`: emit a static shell-completion script to stdout. Fast-path action; no `argcomplete` runtime dep.
- `core/exit_codes.py`: central `ExitCode` IntEnum + `ROWS` (table) + `EXPLANATIONS` (long-form). Single source of truth; nine files migrated from per-module `_EXIT_*` constants.
- Machine-readable JSON error envelope (`output/error_envelope.py`): when `--output -` or `--format json|markdown` is in effect and an error occurs, a one-line `{"error": {...}}` is written to stderr while stdout stays silent.
- Four meta-tests in `tests/meta/` enforcing CLAUDE.md architectural invariants in CI: SDK isolation, no 1.4 paths, read-only AA, exit-code completeness.
- `scripts/check_version_sync.py` validates version string across `core/version.py`, `pyproject.toml`, `CHANGELOG.md`, `README.md`.
- Three Linux GitHub Actions workflows: `tests.yml` (pytest + coverage gate), `lint.yml` (ruff check + format), `version-sync.yml`.
- User-facing docs: `docs/QUICKSTART.md` (90-second onboarding), `docs/CLI_REFERENCE.md` (full flag table).

### Changed
- **Coverage gate:** 70% → 90% in `pyproject.toml` (per spec §11). Achieved by adding ~20 error-path tests across `cli/commands/{generate,discovery,inspect}.py` and `cli/main.py` slow-path dispatch.
- **Ruff rule set** expanded from 7 to 41 rule families (CJA-equivalent profile) with per-file-ignores for legitimate CLI `print`, intentional Unicode in docstrings, and test-only assertion patterns.
- All `_EXIT_*` integer constants in `cli/`, `pipeline/` migrated to `ExitCode.X.value` references. Wire-level behavior unchanged.

### Fixed
- `generate.py` pipe-path errors (`--output -` with `--format json`) now correctly emit a JSON error envelope to stderr for ConfigError / AuthError / ApiError / ReportSuiteNotFoundError surfaces — previously these printed to stdout, violating master spec §6.2.

### Out of scope (v1.0.0)
- macOS + Windows CI matrix.
- `release-gate.yml` and `publish.yml` (PyPI trusted publishing).
- `docs/CONFIGURATION.md`, `docs/SNAPSHOT_DIFF.md`, `docs/OUTPUT_FORMATS.md`.

## [0.7.0] — 2026-04-26

### Added
- `--snapshot` flag for `aa_auto_sdr <RSID>` and `aa_auto_sdr --batch ...`. Persists the built `SdrDocument` envelope under `~/.aa/orgs/<profile>/snapshots/<RSID>/<ISO-timestamp>.json`. Requires `--profile` (snapshots are profile-scoped). The snapshot path is appended to the `wrote:` trail and contributes to the batch banner's bytes/file totals.
- `--diff <a> <b>` action: compute a structured diff between two snapshots and render it to console (default), JSON, or Markdown.
- Snapshot envelope schema `aa-sdr-snapshot/v1`: `{schema, rsid, captured_at, tool_version, components}`. Sorted keys, atomic write, git-diff-friendly. Loaders reject unknown majors and naive timestamps with `SnapshotSchemaError`.
- Resolver token grammar: bare path | `<rsid>@<timestamp>` | `<rsid>@latest` | `<rsid>@previous` | `git:<ref>:<path>` (explicit `git show` syntax — no bare-ref defaulting).
- Comparator with identity-by-ID and §5.1 value normalization (whitespace strip, `None`/NaN/`""` equivalence, order-insensitive `tags`/`categories`) — adopted from `cja_auto_sdr/diff/comparator.py`.
- Three pure diff renderers: `output/diff_renderers/{console,json,markdown}.py`. Console respects `core/colors._enabled()` (auto-disabled for non-TTY/`NO_COLOR=1`); markdown uses GFM tables and escapes pipe characters; JSON is sorted-key + stable.
- `core/colors.warn()` yellow helper (used by the console diff renderer for `~ modified` rows and RSID-mismatch warnings).
- New exit code `16 SnapshotError` (resolve / schema / git failure).

### Behavior notes
- `--snapshot` + `--output -` works: snapshot save is an out-of-band side effect of generation, independent of the rendered output.
- `--diff --format console --output -` is rejected (exit 15); use `--format json` or `markdown` for pipes.
- The master design spec §6 originally listed exit code 14 for "Snapshot error", but v0.5 took 14 for `PARTIAL_SUCCESS`. v0.7 claims 16 instead.

### Out of scope (planned for later milestones)
- Auto-snapshot (no flag), retention/pruning, bare git refs, `--snapshot-only` — v0.9+.
- `core/exit_codes.py` central enum + `--explain-exit-code` — v0.9.

## [0.5.0] — 2026-04-26

### Added
- `--batch RSID1 RSID2 ...`: sequential SDR generation across multiple report suites with continue-on-error. Each item can be an RSID or a report-suite name (multi-match-by-name fans out within the batch). Identifiers are deduplicated after resolution.
- CJA-style end-of-run summary banner: total/successful/failed counts, success rate, total output size, total + average + throughput durations, per-RSID ✓/✗ lists with friendly names, file counts, and per-RSID duration.
- `core/colors.py`: ANSI helpers (`bold`, `success`, `error`, `status`) auto-disabled for non-TTY stdout or `NO_COLOR=1` (https://no-color.org/). Reusable by v0.7's diff renderer.
- `core/constants.py`: `BANNER_WIDTH = 60` (future home for shared CLI defaults).
- `pipeline/batch.py::run_batch`: pure orchestration — pre-resolved RSIDs in, `BatchResult` out, optional progress/failure callbacks for stdout injection. Trivially testable without `capsys`.
- New exit code: `14 PARTIAL_SUCCESS` — some batch RSIDs succeeded and some failed. All-failed batches surface the *last* failure's exit code so scripts see a real failure mode.
- `RunResult.report_suite_name` and `RunResult.duration_seconds`: friendly name (populated from the built `SdrDocument`) and per-RSID wall-clock — both surfaced in the batch summary banner.

### Behavior notes
- `--batch <RSID...> --output -` is rejected with exit 15 — piping multiple SDRs to a single stream is ambiguous.
- Continue-on-error is always on for `--batch` (no opt-in flag); aborting on first failure is what single-RSID generation already does.

### Out of scope (planned for later milestones)
- Snapshot save and `--diff` — v0.7.
- Parallel batch (`--workers N`) — deferred until real-world runtimes justify it.

## [0.3.0] — 2026-04-26

### Added
- Discovery commands: `--list-reportsuites`, `--list-virtual-reportsuites`. Show all RS / VRS visible to the org.
- Inspect commands: `--list-metrics`, `--list-dimensions`, `--list-segments`, `--list-calculated-metrics`, `--list-classification-datasets`. Each accepts an RSID or a report-suite name (matching v0.2 generate convention; multi-match-by-name produces records across all matching RSIDs with a disambiguating `rsid` column).
- `--describe-reportsuite <RSID-or-name>`: prints RS metadata + per-component counts (no full SDR built).
- `--filter STR`, `--exclude STR`, `--sort FIELD`, `--limit N` for all list/inspect commands. Case-insensitive substring match on `name`, allowlisted sort fields per command.
- `--output -` stdout piping for SDR generation (JSON only — csv/excel/html/markdown/aliases reject) and for list/inspect commands (json or csv).
- New shared CLI modules: `cli/_filters.py` (pure data pipeline) and `cli/list_output.py` (table/json/csv rendering).

### Changed
- **Internal:** `--format` no longer has a hard default at the parser level; generate command applies `excel` when omitted, list/inspect commands apply implicit-table rendering when omitted. Required because the two action types have different format allowlists.

### Out of scope (planned for later milestones)
- Batch generation (`--batch <RSID...>`) — v0.5.
- Snapshot save and `--diff` — v0.7.

## [0.2.0] — 2026-04-25

### Added
- CSV writer — multi-file output (one CSV per component type), UTF-8 with BOM, atomic writes.
- HTML writer — single self-contained file with embedded CSS, one section per component, no JavaScript.
- Markdown writer — GFM-flavored, one H2 per component, escaped pipe characters in cells.
- Format aliases (`all`, `reports`, `data`, `ci`) now resolve to working writers — `aa_auto_sdr <RSID> --format all` produces all five formats.
- Report-suite-name resolution: the positional argument now accepts either an RSID or a friendly name (case-insensitive exact match). When a name matches multiple report suites, an SDR is produced for each match (matches `cja_auto_sdr` convention). Output filenames stay keyed off the canonical RSID.
- New shared helper module `output/_helpers.py` with `stringify_cell`, `escape_pipe`, `escape_html`. Excel writer migrated to use it.

### Changed
- **Internal:** `Writer.write` returns `list[Path]` instead of `Path`. Single-file writers return a one-element list; CSV returns 7. No external behaviour change — the CLI still prints one `wrote: <path>` line per file.

### Out of scope (planned for later milestones)
- Discovery and inspection commands (`--list-reportsuites`, `--list-metrics`, etc.) — v0.3.
- Stdout piping (`--output -`) — v0.3.
- Batch generation (`--batch`) — v0.5.
- Snapshot save and `--diff` — v0.7.

## [0.1.1] — 2026-04-25

### Fixed
- `fetch_metrics` no longer passes `dataGroup=True` to `aanalytics2.getMetrics()`. The wrapper internally slices the response DataFrame to a hardcoded column list that includes `dataGroup`, but the API does not always return that column for every report suite — it raises `KeyError: "['dataGroup'] not in index"` and breaks all SDR generation. Until upstream fixes the slice, `data_group` on `Metric` will be `None` for v0.1.x. Discovered during the v0.1.0 real-API smoke test.

## [0.1.0] — 2026-04-25

### Added
- Project skeleton: `pyproject.toml`, package layout, `uv` toolchain.
- OAuth Server-to-Server authentication; four-source resolution chain (profile / env / `.env` / `config.json`).
- Profile CRUD via `--profile-add`; lookup via `--profile`.
- `--show-config` to print the resolved credential source without exposing secrets.
- Single-RSID SDR generation: dimensions, metrics, segments, calculated metrics, virtual report suites, classifications.
- JSON and Excel writers (multi-sheet, frozen header row, autofilter).
- `--version` / `--help` fast-path entry — no heavy imports.
- Pytest harness with auto-marker classification; coverage reporting.

### Out of scope (planned for later milestones)
- Remaining output formats (`csv`, `html`, `markdown`) — v0.3.
- Discovery and inspection commands — v0.3.
- Batch generation (`--batch`) — v0.5.
- Snapshot save and `--diff` — v0.7.
