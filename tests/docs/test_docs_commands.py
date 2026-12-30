"""Every command, option and jq filter in the docs works with the tool as it is now.

The docs are the pages in `USER_DOCS` (README, AGENTS and every page in docs/).
A new page and a new example are checked at once, with nothing to register."""

from __future__ import annotations

import argparse
import functools
import io
import json
import re
import shutil
import subprocess
import tokenize
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core.exceptions import AuthError
from aa_auto_sdr.core.exit_codes import ExitCode
from tests.contracts._harness import RSID, Workspace
from tests.docs._markdown import CONTRIBUTOR_DOCS, ROOT, USER_DOCS, Command, code, commands, commands_in, read, rel

# Commands that the docs show because they are wrong.
WRONG_ON_PURPOSE = {
    'aa_auto_sdr "--completion bash"': "AGENTS.md shows how a flag and its value are quoted by mistake",
}

# Options of other programs. The program must be named in the same paragraph or in the name of the file.
OTHER_PROGRAMS = {
    "git": {"--initial-branch", "--local", "--check", "--cached", "--show-toplevel"}
    | {"--abbrev-ref", "--symbolic-full-name", "--only", "--allow-empty"},
    "uv": {"--all-extras", "--upgrade", "--reinstall", "--no-sync", "--check", "--offline", "--no-project", "--python"},
    "pip": {"--only-binary"},
    "gh": {"--squash", "--match-head-commit", "--auto", "--ref", "--body-file"},
    "dependabot": {"--trusted", "--required-check", "--repo", "--package", "--pr"},
    "sdr-grader": {"--extra-input"},
}
# Text that looks like an option of this tool and is none.
NOT_OPTIONS = {
    "--opt": "stands for any option",
    "--option": "stands for any option",
    "--list-X": "stands for the list actions",
    "--forma": "an abbreviation that the parser refuses",
    "--git-init": "AGENTS.md says that this flag was dropped",
    "--git-push-on-change": "AGENTS.md says that this flag was dropped",
    "--template-overwrite-reserved": "AGENTS.md says that this flag was dropped",
    "--check-template": "TEMPLATE_WORKFLOW.md says that this flag does not exist",
    "--template-anchors": "TEMPLATE_WORKFLOW.md says that this flag does not exist",
}

_FLAG = re.compile(r"(?<![\w-])--[a-z][\w-]*")


def _all_commands() -> list[Command]:
    return [
        command
        for path in USER_DOCS + CONTRIBUTOR_DOCS
        for command in commands(path)
        if command.text not in WRONG_ON_PURPOSE
    ]


# --- commands ---------------------------------------------------------------


def _runnable(ws: Workspace, argv: tuple[str, ...]) -> list[str]:
    """The same command inside the test folder: a real template, and no path outside the folder."""
    args = [str(ws.root / arg.lstrip("/")) if arg.startswith("/") else arg for arg in argv]
    if "--template" in args[:-1]:
        args[args.index("--template") + 1] = ws.files["template"]
    return args


def rejected_commands(ws: Workspace, found: list[Command]) -> list[str]:
    """The commands that end with a usage error (2) or a wrong output combination (15) before sign-in."""
    problems, codes = [], {}
    for command in found:
        if command.argv not in codes:
            result = ws.run(_runnable(ws, command.argv))
            codes[command.argv] = result.code, result.escaped, result.err.strip()[-300:]
        code, escaped, err = codes[command.argv]
        if code in (ExitCode.USAGE, ExitCode.OUTPUT) or escaped:
            problems.append(f"{command.where}: `{command.text}` ended with {code}: {escaped or err}")
    return problems


@pytest.fixture
def signed_out(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    """Adobe refuses the sign-in, so a run stops right after the checks of its command line."""
    from openpyxl import Workbook

    def refuse(*_args: Any, **_kwargs: Any) -> AaClient:
        raise AuthError("no sign-in in this test")

    monkeypatch.setattr(AaClient, "from_credentials", refuse)
    monkeypatch.delenv("NOTION_TOKEN")
    monkeypatch.setenv("NOTION_REGISTRY_DATABASE_ID", "0" * 32)
    ws.files["template"] = str(ws.root / "template.xlsx")
    Workbook().save(ws.files["template"])
    return ws


def test_every_documented_command_is_accepted(signed_out: Workspace) -> None:
    found = _all_commands()
    assert len(found) > 300, f"only {len(found)} commands found in the docs: the reader in _markdown.py is broken"
    problems = rejected_commands(signed_out, found)
    assert not problems, "The tool rejects these documented commands. Correct the docs:\n" + "\n".join(problems)


@pytest.mark.parametrize(
    "line",
    [
        "uv run aa_auto_sdr <RSID> --auto-snapshot --auto-prune --keep-last 20 --keep-since 30d",
        "aa_auto_sdr demo.prod -p prod",
        "RSIDS=$(aa_auto_sdr --list-reportsuites --no-such-flag) && echo $RSIDS",
        "aa_auto_sdr demo.prod --sample 2  # the checks after the parser count too",
        "aa_auto_sdr --batch rs1 rs2 --format json --output - | jq .",
    ],
)
def test_a_wrong_command_is_reported(signed_out: Workspace, line: str) -> None:
    assert rejected_commands(signed_out, list(commands_in(line, "page.md:1")))


def test_exempt_commands_are_still_in_the_docs() -> None:
    shown = {command.text for path in USER_DOCS for command in commands(path)}
    assert set(WRONG_ON_PURPOSE) <= shown, "remove the unused entry from WRONG_ON_PURPOSE"


# --- cron -------------------------------------------------------------------

# Five time fields or a name such as @daily, and then a command.
_CRON = re.compile(r"\s*(?:@[a-z]+|(?:[\d*][\d*/,-]*\s+){3}[\w*][\w*/,-]*\s+[\w*][\w*/,-]*)\s+\S")


def cron_problems(text: str) -> Iterator[str]:
    """Cron reads one line as one job. A backslash does not continue it, and a bare % ends the command."""
    for line in filter(_CRON.match, text.splitlines()):
        if line.rstrip().endswith("\\"):
            yield f"cron does not continue a line, so write the job on one line: {line.strip()}"
        if re.search(r"(?<!\\)%", line):
            yield f"cron reads % as the end of the command, so write \\%: {line.strip()}"


def test_documented_cron_jobs_work_when_pasted() -> None:
    blocks = [block for path in USER_DOCS + CONTRIBUTOR_DOCS for block in code(path) if block.lang is not None]
    assert any(_CRON.match(line) for block in blocks for line in block.text.splitlines()), "no cron job found"
    found = [f"{block.where}: {problem}" for block in blocks for problem in cron_problems(block.text)]
    assert not found, "Correct these cron jobs:\n" + "\n".join(found)


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("0 9 * * 1 cd /x && uv run aa_auto_sdr demo.prod \\\n  --auto-snapshot", True),
        ("*/15 0-6 * jan mon-fri aa_auto_sdr demo.prod \\\n  --auto-snapshot", True),
        ("@daily aa_auto_sdr demo.prod \\\n  --auto-snapshot", True),
        ("0 2 * * * aa_auto_sdr demo.prod --output-dir /r/$(date +%Y)", True),
        ("0 2 * * * aa_auto_sdr demo.prod --output-dir /r/$(date +\\%Y)", False),
        ("aa_auto_sdr demo.prod \\\n  --output-dir /r/$(date +%Y)", False),
    ],
)
def test_a_wrong_cron_job_is_reported(text: str, wrong: bool) -> None:
    assert bool(list(cron_problems(text))) is wrong


# --- the order of --diff ----------------------------------------------------


def _age(token: str) -> tuple[int, str] | None:
    """A sort key for a snapshot token, larger for a newer capture. None when the token does not tell."""
    if match := re.search(r"@(latest|previous|\d{4}-.*)$", token):
        return {"latest": (0, ""), "previous": (-1, "")}.get(match[1], (-2, match[1]))
    match = re.match(r"git:HEAD(?:~(\d*))?:", token)
    return (-int(match[1] or 1) if match[1] is not None else 0, "") if match else None


def swapped_diffs(found: list[Command]) -> list[str]:
    problems = []
    for command in found:
        if "--diff" not in command.argv or "--reverse-diff" in command.argv:
            continue
        at = command.argv.index("--diff")
        first, second = (_age(token) for token in command.argv[at + 1 : at + 3])
        if first and second and first > second:
            problems.append(f"{command.where}: `{command.text}`")
    return problems


def test_diff_examples_name_the_older_capture_first() -> None:
    problems = swapped_diffs(_all_commands())
    assert not problems, (
        "--diff takes the older capture first. With the newer one first, added and removed change places:\n"
        + "\n".join(problems)
    )


def test_swapped_diff_examples_are_reported() -> None:
    def swapped(line: str) -> int:
        return len(swapped_diffs(list(commands_in(line, "page.md:1"))))

    assert swapped("aa_auto_sdr --diff a@latest a@previous")
    assert swapped("aa_auto_sdr --diff a@latest a@2026-01-02T03-04-05+00-00")
    assert swapped("aa_auto_sdr --diff git:HEAD:x.json git:HEAD~1:x.json")
    assert not swapped("aa_auto_sdr --diff a@previous a@latest")
    assert not swapped("aa_auto_sdr --diff a@2026-01-02T03-04-05+00-00 a@latest")


# --- options ----------------------------------------------------------------


def _expand_braces(text: str) -> str:
    """`--list-{metrics,segments}` names two options."""
    return re.sub(
        r"(--[\w-]*)\{([\w,-]+)\}", lambda m: " ".join(m[1] + part for part in m[2].split(",")), text
    )  # fmt: skip


@functools.cache
def options(*, hidden: bool = True) -> frozenset[str]:
    actions = build_parser()._actions
    return frozenset(o for a in actions if hidden or a.help is not argparse.SUPPRESS for o in a.option_strings)


def unknown_options(chunk: str, context: str, used: set[str] | None = None) -> set[str]:
    """Options in a piece of text that neither this tool nor a program named beside them has."""
    known, unknown = options(), set()
    for flag in _FLAG.findall(_expand_braces(chunk)):
        programs = [name for name, theirs in OTHER_PROGRAMS.items() if flag in theirs and name in context + chunk]
        if used is not None:
            used |= {flag, *(f"{name} {flag}" for name in programs)}
        stem = flag.endswith("-") and any(option.startswith(flag) for option in known)  # `--list-*`
        if not (flag in known or flag in NOT_OPTIONS or programs or stem):
            unknown.add(flag)
    return unknown


def _source_text(path: Path) -> Iterator[tuple[int, str]]:
    """The comments, docstrings and messages of a module."""
    kinds = {tokenize.COMMENT, tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
    for token in tokenize.generate_tokens(io.StringIO(read(path)).readline):
        if token.type in kinds:
            yield token.start[0], token.string


def test_every_option_named_in_docs_and_source_exists() -> None:
    problems, used = [], set[str]()
    for path in USER_DOCS:
        line = 1
        for chunk in re.split(r"(\n\s*\n)", read(path)):
            problems += [f"{rel(path)}:{line}: {f}" for f in unknown_options(chunk, path.name.lower(), used)]
            line += chunk.count("\n")
    for path in sorted((ROOT / "src").rglob("*.py")):
        for line, text in _source_text(path):
            problems += [f"{rel(path)}:{line}: {f}" for f in unknown_options(text, path.name, used)]
    assert not problems, (
        "These options do not exist. Correct the name. For an option of another program, "
        "add it to OTHER_PROGRAMS:\n" + "\n".join(problems)
    )
    listed = set(NOT_OPTIONS) | {f"{name} {flag}" for name, flags in OTHER_PROGRAMS.items() for flag in flags}
    assert not listed - used, f"no longer in the docs, remove from the tables: {sorted(listed - used)}"


def test_an_unknown_option_is_reported() -> None:
    assert unknown_options("See `--reverse` for more", "page.md") == {"--reverse"}
    assert unknown_options("`--list-{metrics,segmets}`", "page.md") == {"--list-segmets"}
    assert unknown_options("run it with --all-extras", "page.md") == {"--all-extras"}
    assert not unknown_options("uv sync --all-extras, and the `--list-*` actions", "page.md")


@pytest.mark.parametrize("page", ["docs/CLI_REFERENCE.md", "AGENTS.md"])
def test_page_names_every_option(page: str) -> None:
    """CLI_REFERENCE.md explains each option, and AGENTS.md is the contract for agents."""
    named = set(_FLAG.findall(_expand_braces(read(ROOT / page))))
    missing = sorted(option for option in options(hidden=False) - named if option.startswith("--"))
    assert not missing, f"{page} does not name these options: {missing}. Say there what each one does."


def explained_options(text: str) -> set[str]:
    """The options in a heading, in the first cell of a table row, or at the start of a list item."""
    places = re.findall(r"^(?:#+ .*|\|(?:\\\||[^|])*|- `[^`]*`)", _expand_braces(text), re.MULTILINE)
    return set(_FLAG.findall("\n".join(places)))


def test_the_reference_explains_every_option() -> None:
    """A mention in the text about another option is not an explanation."""
    missing = sorted(
        o for o in options(hidden=False) - explained_options(read(ROOT / "docs/CLI_REFERENCE.md")) if o[1] == "-"
    )
    assert not missing, f"docs/CLI_REFERENCE.md mentions these options at most. Give each one a table row: {missing}"


def test_only_a_heading_a_first_cell_or_a_list_item_explains_an_option() -> None:
    text = "## `--a`\n| `--b X \\| --c` | not with `--d` |\n- `--list-{e,f}`: see `--g`\nRejected with `--h`."
    assert explained_options(text) == {"--a", "--b", "--c", "--list-e", "--list-f"}


_OPTION = r"`(--[a-z][\w-]*)[^`|]*`"


def requirements() -> list[tuple[str, str, str]]:
    """Each sentence "requires --x": where it stands, the option it is about, and the options it asks for."""
    needs = re.compile(r"(?:requires?|needs) (`?--[a-z][\w-]*`?(?: or `?--[a-z][\w-]*`?)*)", re.IGNORECASE)
    lines = [("cli/parser.py", action.option_strings[0], action.help or "") for action in build_parser()._actions[1:]
             if action.option_strings]  # fmt: skip
    help_text = read(ROOT / "src/aa_auto_sdr/__main__.py")
    lines += [("__main__.py", m[1], m[2]) for m in re.finditer(r"\"  (--[\w-]+)([^\"]*)", help_text)]
    lines += [
        (f"{rel(path)}:{number}", m[1], m[2])
        for path in USER_DOCS
        for number, line in enumerate(read(path).split("\n"), 1)
        if (m := re.match(r"\| `(--[\w-]+)([^|]*\|.*)", line))
    ]
    found = [(where, option, m[1]) for where, option, text in lines if (m := needs.search(text))]
    for path in USER_DOCS:  # and in a sentence: `--a` requires `--b`
        found += [(rel(path), m[1], m[2]) for m in re.finditer(rf"{_OPTION} requires {_OPTION}", read(path))]
    return found


def _sample_value(action: argparse.Action) -> list[str]:
    if action.nargs == 0:
        return []
    if action.choices or "--format" in action.option_strings:
        return [str(next(iter(action.choices or ["json"])))]
    return ["5" if action.type else "x"]


def test_an_option_that_requires_another_is_refused_without_it(signed_out: Workspace) -> None:
    by_name = {o: action for action in build_parser()._actions for o in action.option_strings}
    found = requirements()
    assert len(found) > 6, "the 'requires --x' sentences were not found"
    problems = []
    for where, option, needed in found:
        value = _sample_value(by_name[option])
        codes = {signed_out.run([*rsids, option, *value]).code for rsids in ([], [RSID], [RSID, "other"])}
        if not codes <= {ExitCode.USAGE, ExitCode.CONFIG}:
            problems.append(f"{where}: {option} works without {needed}")
    assert not problems, "These sentences say 'requires', and the tool does not ask for it:\n" + "\n".join(problems)


def conflicts(text: str) -> list[tuple[str, str]]:
    """Each statement that two options do not go together: `--a` and `--b` are rejected with `--c`."""
    found = []
    for sentence in re.split(r"(?<=[.;)])\s|\n(?=\s*[-|])", text):
        if after := re.search(rf"[Rr]ejected when paired with {_OPTION}[^:]*: (.*)", sentence, re.DOTALL):
            found += [(option, after[1]) for option in re.findall(_OPTION, re.sub(r"\([^)]*\)", "", after[2]))]
        elif after := re.search(rf"^(.*?) (?:is|are) (?:also )?rejected with {_OPTION}", sentence, re.DOTALL):
            found += [(option, after[2]) for option in re.findall(_OPTION, after[1])]
    return found


def test_options_that_the_docs_call_incompatible_are_refused(signed_out: Workspace) -> None:
    by_name = {o: action for action in build_parser()._actions for o in action.option_strings}
    found = [(rel(path), *pair) for path in USER_DOCS for pair in conflicts(read(path))]
    assert len(found) > 5, "no sentences about options that are rejected together were found"
    problems = []
    for where, option, other in found:
        argv = [RSID, other, *_sample_value(by_name[other]), option, *_sample_value(by_name[option])]
        if other == "--watch":
            argv += ["--interval", "1h"]
        if signed_out.run(argv).code in {ExitCode.OK, ExitCode.AUTH}:  # the run went on to sign in
            problems.append(f"{where}: {option} with {other} is accepted")
    assert not problems, "The docs say that these are rejected:\n" + "\n".join(problems)


# --- jq filters -------------------------------------------------------------


def _real_output(ws: Workspace, command: Command) -> str:
    """Run a documented command on the stubbed report suite and return its stdout."""
    args = [re.sub(r"^rs[\w-]*(?=@|$)", RSID, arg, flags=re.IGNORECASE) for arg in command.argv]
    if "--diff" in args:
        at = args.index("--diff")
        args[at + 1 : at + 3] = [ws.files["snap_old"], ws.files["snap_new"]]
    if "--trending-window" in args:
        args[args.index("--trending-window") + 1] = "5000w"
    if "--snapshot-dir" in args:
        args[args.index("--snapshot-dir") + 1] = ws.files["store"]
    if "--watch" in args:
        shutil.rmtree(ws.root / "empty", ignore_errors=True)
        args += ["--snapshot-dir", "empty"]  # with no history, the first cycle prints a baseline event
    result = ws.run(args)
    assert result.code == 0, f"{command.where}: {result}"
    return result.out


def _documents(text: str) -> list[Any]:
    try:
        return [json.loads(text)]
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines()]


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _keys(item)}
    return {key for item in value for key in _keys(item)} if isinstance(value, list) else set()


def jq_problem(jq: str, output: str) -> str | None:
    """Why a filter gives nothing for this output, or None. The keys are checked without jq too."""
    try:
        documents = _documents(output)
    except json.JSONDecodeError:
        return "the command does not print JSON"
    bare = re.sub(r'"[^"]*"', "", jq)
    first_key = re.match(r"\.(\w+)", bare)
    if first_key and not all(isinstance(d, dict) and first_key[1] in d for d in documents):
        return f"the output has no top-level key {first_key[1]!r}"
    unknown = set(re.findall(r"\.([A-Za-z_]\w*)", bare)) - _keys(documents)
    if unknown:
        return f"the output has no key {sorted(unknown)}"
    if shutil.which("jq") is None:
        return None
    done = subprocess.run(["jq", "-c", jq], input=output, capture_output=True, encoding="utf-8", check=False)
    if done.returncode:
        return done.stderr.strip()
    return None if set(done.stdout.split()) - {"null"} else "the filter gives no value"


def test_every_documented_jq_filter_reads_the_output_of_its_command(ws: Workspace) -> None:
    piped = [command for command in _all_commands() if command.jq]
    assert len(piped) > 8, "the jq filters were not found: the reader in _markdown.py is broken"
    shutil.copytree(ws.files["store"], ws.home / ".aa" / "orgs" / "prod" / "snapshots")
    outputs: dict[tuple[str, ...], str] = {}
    problems = []
    for command in piped:
        if command.argv not in outputs:
            outputs[command.argv] = _real_output(ws, command)
        problem = jq_problem(command.jq or "", outputs[command.argv])
        if problem:
            problems.append(f"{command.where}: jq {command.jq!r}: {problem}")
    assert not problems, "These jq filters do not work on the real output:\n" + "\n".join(problems)


def test_a_wrong_jq_filter_is_reported() -> None:
    output = json.dumps({"drift": {"total": 1}, "components": [{"added": [], "removed": [1]}]})
    assert jq_problem(".summary", output)
    assert jq_problem(".total", output)
    assert jq_problem(".components[] | select(.changed)", output)
    assert jq_problem(".drift", "name  id\n----  --")
    assert jq_problem(".drift.total", output) is None
    if shutil.which("jq"):
        assert jq_problem(".components[] | select(.added or .removed | length > 0)", output)
