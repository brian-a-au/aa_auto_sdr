# Contributing to aa_auto_sdr

Thanks for your interest. This project has a narrow scope on purpose. It
generates Solution Design Reference (SDR) documents from an Adobe Analytics
report suite, and it tracks how those documents change over time.

Please open an issue to discuss a new feature before you write code for it.
Small fixes and documentation corrections can go straight to a pull request.

By taking part, you agree to follow the
[Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as
described in [SECURITY.md](SECURITY.md). Do not put a vulnerability, Adobe
credentials, or customer report suite data in a public issue or pull request.

## Set up

The project uses [`uv`](https://github.com/astral-sh/uv) and needs Python 3.11
or newer.

```bash
git clone https://github.com/brian-a-au/aa_auto_sdr.git
cd aa_auto_sdr
uv sync
```

You do not need Adobe credentials to run the test suite. The tests block
network access, so they never call a live Adobe Analytics org.

## Check your change

Run these before you open a pull request. CI runs the same checks.

```bash
uv run pytest tests/ -x -q -n auto
uv run ruff check src/ tests/ scripts/ benchmarks/
uv run ruff format --check src/ tests/ scripts/ benchmarks/
uv run --group typecheck mypy
uv lock --check
```

The tests must cover at least 90% of the code. When you run only some of the
tests, add `--no-cov`, or the run fails because of this limit.

CI runs the tests on Python 3.11 through 3.15 on Linux. It also runs them on
macOS and Windows with the oldest and newest of those versions. Do not use syntax or standard library features newer than Python 3.11.

## Rules every change must follow

Meta tests under `tests/meta/` enforce several of these rules. The suite fails
if a change breaks one of them.

- The tool only reads from Adobe Analytics. It never creates, updates, or
  deletes anything in a customer's Adobe environment.
- The tool uses the Adobe Analytics 2.0 API only. Do not call or fall back to
  the legacy 1.4 API.
- Only `src/aa_auto_sdr/api/client.py` imports the `aanalytics2` SDK. The rest
  of the code uses the project's own data models.
- `sdr/builder.py` takes data in and returns a document. It does no file or
  network I/O.
- Output writers follow the single `Writer` protocol and register themselves.
  See `output/registry.py`.
- Heavy packages, e.g., `pandas`, load only when a command needs them. This
  keeps `--version` and `--help` fast.

### When a check fails

These checks exist because each kind of bug happened here before. The message
says what to change. Most of them read the parser, the writers, the exception
classes or the models, so they include new code with no change to the tests.

| Where | What it checks |
| --- | --- |
| `mypy`, `ruff` | Types of `src/`, a stated file encoding, and calls that have one safe home in this project |
| `tests/meta/_code_rules.py` | Rules for this code base, each with an example of bad and good code |
| `tests/contracts/` | Every command against every error, damaged file, flag value, unusual name and output format, with a stubbed Adobe and Notion |
| `tests/docs/test_docs_*.py` | Commands, flags, exit codes, JSON examples and links in the docs against the code |
| `tests/meta/test_workflow_rules.py`, `test_packaging_rules.py`, `test_test_rules.py` | The workflows, the package and the tests themselves |
| `.github/workflows/scheduled-checks.yml` | Once a week: the newest dependencies, security advisories, and the repository settings |

- A new command needs one line in `ACTIONS` in `tests/contracts/_harness.py`.
  The tests name any other table that needs a line.
- An exemption needs a reason, and it fails when it is no longer needed. Prefer
  a fix to an exemption.
- When you fix a bug, ask which general rule would have found it, and add the
  rule and not only a test for that one case.

The CLI flags, environment variables, profile layout, format names, and exit
codes match the sister project
[`cja_auto_sdr`](https://github.com/brian-a-au/cja_auto_sdr). If you change one
of these, explain why in the pull request. If you add a flag, a command, or an
exit code, also update [AGENTS.md](AGENTS.md) and
[docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md).

## Project structure

This tree shows the main files and not all of them.

```
aa_auto_sdr/
├── .github/
│   └── workflows/             # tests, lint, version-sync, release-gate, release, codeql
├── src/
│   └── aa_auto_sdr/           # main package (src layout)
│       ├── __init__.py
│       ├── __main__.py        # fast-path entry for --version, --help, --exit-codes and --completion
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
│   ├── build_sample_outputs.py  # deterministic sample generator
│   └── make_showcase.py  # README slideshow, docs/showcase.gif (needs Chrome and FFmpeg)
├── docs/                      # user-facing markdown (gitignored docs/superpowers/ excluded)
├── sample_outputs/            # representative outputs, generated from fixture
├── pyproject.toml
├── uv.lock
├── README.md
├── CHANGELOG.md
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── SECURITY.md
├── LICENSE
├── config.json.example
└── .env.example
```

## Documentation

`CHANGELOG.md` records when a change shipped. The other docs describe what the
tool does today. Do not write "added in version X" in user docs.

## Releases

The maintainer handles releases. The full steps are in
[RELEASING.md](RELEASING.md). Changes to docs or CI alone ship without a
version bump.
