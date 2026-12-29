"""Lists, tables and JSON examples in the docs say what the code says.

A list that mirrors a constant, and every JSON example, has a comment
`<!-- check: name -->` before it. GitHub does not show the comment. The name
is a key of `LISTS` or `EXAMPLES` below. The tests fail for an unknown name,
for a page that lost its comment, and for a JSON example or a copy of a known
list that has none."""

from __future__ import annotations

import ast
import functools
import re
import tomllib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

import pytest

from aa_auto_sdr.cli.commands.diff import _VALID_FORMATS as DIFF_FORMATS
from aa_auto_sdr.core.credentials import _ENV_NAMES
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output._template_anchors import ANCHORS
from aa_auto_sdr.output._template_report import REASON_CLIPPED, SKIP_REASONS
from aa_auto_sdr.output.coverage import CoverageState
from aa_auto_sdr.output.registry import _ALIASES, _CONCRETE
from aa_auto_sdr.sdr import ossie
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES
from aa_auto_sdr.sdr.quality import KNOWN_RULE_IDS, SeverityLevel
from aa_auto_sdr.sdr.quality_policy import _REPORT_CSV_HEADERS
from aa_auto_sdr.snapshot import diff_coverage
from aa_auto_sdr.snapshot.models import Comparability
from aa_auto_sdr.snapshot.schema import FILTERED_SCHEMA_VERSION, SCHEMA_VERSION
from tests.contracts._harness import ACTIONS
from tests.docs._markdown import (
    CONTRIBUTOR_DOCS,
    NUMBERS,
    ROOT,
    USER_DOCS,
    Marked,
    marked_blocks,
    read,
    rel,
    table_rows,
    tokens,
)
from tests.docs.test_docs_examples import EXAMPLES

AGENTS, CLI, CONFIG, FORMATS, QUICK, SNAPSHOT, TEMPLATE, INSTALL, LOG_STYLE = (
    "AGENTS.md",
    "docs/CLI_REFERENCE.md",
    "docs/CONFIGURATION.md",
    "docs/OUTPUT_FORMATS.md",
    "docs/QUICK_REFERENCE.md",
    "docs/SNAPSHOT_DIFF.md",
    "docs/TEMPLATE_WORKFLOW.md",
    "docs/INSTALLATION.md",
    "docs/LOGGING_STYLE.md",
)


# --- facts read from the code -----------------------------------------------


@functools.cache
def _modules() -> dict[str, ast.Module]:
    return {rel(p): ast.parse(read(p)) for p in sorted((ROOT / "src").rglob("*.py"))}


def _calls(*names: str) -> Iterator[ast.Call]:
    """Calls of a function or method with one of these names (`environ.get` or `_setting`)."""
    for tree in _modules().values():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith(names):
                yield node


def _strings(nodes: Iterable[ast.AST]) -> set[str]:
    return {
        n.value for node in nodes for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }


def dotenv_names() -> set[str]:
    """The names that the tool reads from a `.env` file."""
    return set(_ENV_NAMES) | _strings(call.args[0] for call in _calls("_setting"))


def env_names() -> set[str]:
    """Every environment variable that the tool reads. HOME belongs to the system."""
    return dotenv_names() | _strings(call.args[0] for call in _calls("environ.get", "getenv") if call.args) - {"HOME"}


def fast_flags() -> set[str]:
    """The flags that `__main__.py` answers with no heavy import."""
    main = _modules()["src/aa_auto_sdr/__main__.py"]
    compared = [n for n in ast.walk(main) if isinstance(n, ast.Compare)]
    sets = [n for n in main.body if isinstance(n, ast.Assign) and "FASTPATH" in ast.unparse(n.targets[0])]
    return {s for s in _strings([*compared, *sets]) if s.startswith("--")}


def _dict_keys(path: str, key: str) -> list[str]:
    """The keys of the dict in a module that has this key."""
    dicts = [n for n in ast.walk(_modules()[f"src/aa_auto_sdr/{path}"]) if isinstance(n, ast.Dict)]
    [keys] = [k for d in dicts if key in (k := [k.value for k in d.keys if isinstance(k, ast.Constant)])]
    return [str(k) for k in keys]


def live_test_codes() -> set[str]:
    return {s for s in _strings(_calls("StepResult", "_failed")) if re.fullmatch(r"[a-z]+(_[a-z]+)*", s)}


def _requirement_names(key: str) -> set[str]:
    project = tomllib.loads(read(ROOT / "pyproject.toml"))["project"]
    return {re.split(r"[<>=!~\[ ]", item)[0] for item in project[key]}


def notion_modes() -> set[str]:
    """The Notion modes that run alone: they change something, so they ask for --yes."""
    return {f"--{name.replace('_', '-')}" for name, a in ACTIONS.items() if a.notion and "--yes" in a.argv}


# --- lists ------------------------------------------------------------------


def _first_word(cell: str) -> str:
    match = re.search(r"`(?:aa_auto_sdr )?([^`]+)`", cell)
    return (match[1] if match else cell).split(" ")[0]


@dataclass(frozen=True)
class List:
    """A list in the docs: what the code has, the pages that hold a copy, and how to read the copy."""

    expected: Callable[[], Iterable[str]]
    pages: tuple[str, ...]
    column: int | None = 0  # of a table. None: all words in backticks, where others may stand too
    also: frozenset[str] = frozenset()  # allowed in the docs in addition


LISTS = {
    "exit-codes": List(lambda: map(str, map(int, ExitCode)), (AGENTS, CLI, QUICK), also=frozenset({"130"})),
    "formats": List(lambda: _CONCRETE, (FORMATS,)),
    "formats-and-aliases": List(lambda: _CONCRETE | set(_ALIASES), (AGENTS,)),
    "aliases": List(lambda: _ALIASES, (FORMATS, QUICK)),
    "diff-formats": List(lambda: DIFF_FORMATS, (FORMATS,)),
    "env-vars": List(env_names, (CONFIG,)),
    "credential-variables": List(lambda: _ENV_NAMES, (AGENTS,)),
    "fast-path-flags": List(fast_flags, (AGENTS, CLI, LOG_STYLE), column=None),
    "notion-modes": List(notion_modes, (AGENTS, CLI), column=None),
    "rule-ids": List(lambda: KNOWN_RULE_IDS, (CLI,)),
    "severities": List(lambda: SeverityLevel, (AGENTS,)),
    "coverage-states": List(lambda: CoverageState, (FORMATS,), column=1),
    "comparability": List(lambda: get_args(Comparability), (SNAPSHOT,), column=1),
    "overflow-reasons": List(lambda: {REASON_CLIPPED, *SKIP_REASONS.values()}, (AGENTS, TEMPLATE), column=None),
    "template-sheets": List(
        lambda: [a.sheet_name for a in ANCHORS.values()], (TEMPLATE,), also=frozenset({"Glossary"})
    ),
    "live-test-codes": List(live_test_codes, (CONFIG,)),
    "ossie-reasons": List(lambda: [v for k, v in vars(ossie).items() if k.startswith("REASON_")], (FORMATS,)),
    "ossie-report-keys": List(lambda: _dict_keys("sdr/ossie.py", "protocol_version"), (FORMATS,)),
    "diff-coverage-keys": List(lambda: _dict_keys("snapshot/diff_coverage.py", "limitations"), (SNAPSHOT,)),
    "diff-limitations": List(
        lambda: [v for k, v in vars(diff_coverage).items() if k.startswith("LIMITATION_")], (SNAPSHOT,), column=None
    ),
    "dependencies": List(lambda: _requirement_names("dependencies"), (INSTALL,)),
    "extras": List(lambda: _requirement_names("optional-dependencies"), (INSTALL,)),
}


@functools.cache
def _expected(rule: List) -> frozenset[str]:
    return frozenset(str(item) for item in rule.expected())


def list_problems(block: Marked, rule: List) -> list[str]:
    expected = _expected(rule)
    if rule.column is None:
        found = {part for word in block.words for part in (word, *word.split(" "))}
        extra = set[str]()
    else:
        found = {
            _first_word(row[rule.column]) if rule.column == 0 else row[rule.column].strip("`") for row in block.rows
        }
        if any(" " in item for item in expected):
            found = {row[rule.column].strip("`") for row in block.rows}
        extra = found - expected - rule.also
    problems = [f"{block.where}: `{item}` is missing" for item in sorted(expected - found)]
    return problems + [f"{block.where}: `{item}` is not in the code" for item in sorted(extra)]


def _blocks() -> dict[tuple[str, str], list[Marked]]:
    blocks: dict[tuple[str, str], list[Marked]] = {}
    for path in USER_DOCS:
        for block in marked_blocks(path):
            blocks.setdefault((block.name.split(" ")[0], rel(path)), []).append(block)
    return blocks


def test_marked_lists_equal_the_code() -> None:
    problems = []
    for (name, _page), found in _blocks().items():
        blocks = found
        if name == "env-vars":  # two tables that make one list
            blocks = [Marked(blocks[0].path, blocks[0].line, name, "", [row for b in blocks for row in b.rows])]
        if name in LISTS:
            problems += [problem for block in blocks for problem in list_problems(block, LISTS[name])]
    assert not problems, "These lists in the docs differ from the code. Correct the docs:\n" + "\n".join(problems)


def test_every_marker_is_known_and_no_page_lost_one() -> None:
    known = {(name, page) for name, rule in LISTS.items() for page in rule.pages}
    known |= {(f"json-{name}", page) for name, example in EXAMPLES.items() for page in example.pages}
    known |= {("error-envelope", AGENTS), ("csv-files", AGENTS)}
    known |= {("columns", "docs/QUICKSTART.md"), ("format-support", QUICK)}
    found = set(_blocks())
    assert found == known, (
        f"unknown `<!-- check: ... -->` comments: {sorted(found - known)}; "
        f"comments that are gone: {sorted(known - found)}. LISTS and EXAMPLES say which page has which."
    )


def unmarked_copies(path: Path) -> list[str]:
    """Tables that repeat a known list with no marker, so that nothing would keep them right."""
    marked = {block.line for block in marked_blocks(path)}
    problems, source, page = [], read(path).split("\n"), tokens(path)
    for before, token in zip([None, *page], page, strict=False):
        if token.type != "table_open" or not token.map:
            continue
        if before and before.type == "html_block" and before.map and before.map[0] + 1 in marked:
            continue
        cells = {_first_word(row[0]) for row in table_rows(source[slice(*token.map)])}
        for name, rule in LISTS.items():
            expected = _expected(rule)
            if rule.column == 0 and len(cells & expected) >= max(3, len(expected) * 0.7):
                problems.append(f"{rel(path)}:{token.map[0] + 1}: add `<!-- check: {name} -->` above this table")
    return problems


def test_a_table_that_repeats_a_known_list_has_a_marker() -> None:
    problems = [problem for path in USER_DOCS for problem in unmarked_copies(path)]
    assert not problems, "\n".join(problems)


def test_a_wrong_list_is_reported(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    rows = [f"| `{int(code)}` | text |" for code in ExitCode]
    page.write_text("\n".join(["| Code | Meaning |", "|---|---|", *rows]), encoding="utf-8")
    assert unmarked_copies(page)
    page = tmp_path / "marked.md"
    table = ["<!-- check: exit-codes -->", "", "| Code | Meaning |", "|---|---|", *rows[:-1], "| `99` | text |"]
    page.write_text("\n".join(table), encoding="utf-8")
    [block] = marked_blocks(page)
    assert len(list_problems(block, LISTS["exit-codes"])) == 2


# --- facts that need no marker ----------------------------------------------


CANONICAL_SCOPES = "openid,AdobeID,additional_info.projectedProductContext"


@functools.cache
def _schemas() -> set[str]:
    pattern = re.compile(r"(?:aa-[a-z-]+|adobe-credentials)/v\d+(?:/[a-z-]+)?")
    names = {s for s in _strings(_modules().values()) if pattern.fullmatch(s)}
    # The code also has the names of the older snapshots that it reads. It writes these two.
    return {s for s in names if not s.startswith("aa-sdr-snapshot/")} | {SCHEMA_VERSION, FILTERED_SCHEMA_VERSION}


@functools.cache
def _counts() -> list[tuple[str, int]]:
    """A thing that the docs count, and how many of it there are."""
    return [
        (r"(?:maintenance|standalone) modes", len(notion_modes())),
        (r"(?:format )?aliases", len(_ALIASES)),
        (r"(?:core |output |file |generation )*formats", len(_ALIASES["all"])),
        (r"(?:pure |diff )renderers|diff-output formats", len(DIFF_FORMATS)),
        (r"(?:component |per-component )?(?:families|component types|component files)", len(COMPONENT_FAMILIES)),
        (r"(?:credential|required) fields", len(_ENV_NAMES)),
        (r"template events", len(_template_events())),
        (r"(?:required|minimum) scopes", CANONICAL_SCOPES.count(",") + 1),
    ]


def _template_events() -> set[str]:
    return {m[0] for s in _strings(_calls("logger.info", "logger.warning")) if (m := re.match(r"template_\w+", s))}


def fact_problems(where: str, text: str) -> Iterator[str]:
    """Wrong counts, exit codes, schema names, scopes and rule IDs in a page or a docstring."""
    for noun, expected in _counts():
        for match in re.finditer(rf"\b({'|'.join(NUMBERS)}|\d+) (?:{noun})\b", text, re.IGNORECASE):
            word = match[1].lower()
            if NUMBERS.get(word, int(word) if word.isdigit() else -1) != expected:
                yield f"{where}: {match[0]!r}: there are {expected}"
    for name, number in re.findall(r"`(?:ExitCode\.)?([A-Z_]+)`(?: is| =)? ?\(`?(\d+)`?\)", text):
        if name not in ExitCode.__members__ or ExitCode[name] != int(number):
            yield f"{where}: `{name}` ({number}) is not an exit code"
    for number in re.findall(r"\bexit(?:s|ed)?(?: with)?(?: code)? \(?`?(\d+)\b", text, re.IGNORECASE):
        if int(number) not in {*ExitCode, 130}:
            yield f"{where}: exit {number}: there is no such exit code"
    # A range such as `aa-sdr-snapshot/v1` through `v5` must end with the newest version.
    newest = max(SCHEMA_VERSION, FILTERED_SCHEMA_VERSION)
    ranges = re.compile(r"aa-sdr-snapshot/v1[`']*(?: through |\.\.)[`']*(?:aa-sdr-snapshot/)?(v\d+)")
    for last in ranges.findall(text):
        if not newest.endswith(last):
            yield f"{where}: the range of snapshot versions ends with {last}, the newest is {newest}"
    for line in re.split(r"\n|(?<=\.) (?=[A-Z])", ranges.sub("", text)):
        for schema in re.findall(r"\baa-[a-z-]+/v\d+|adobe-credentials/v\d+/[a-z-]+", line):
            if schema not in _schemas() and not re.search(r"reject|older|refuse", line, re.IGNORECASE):
                yield f"{where}: {schema} is not a schema that the tool writes"
    for version in re.findall(r"[Cc]urrent \(?`(v\d+)`", text):
        if not (SCHEMA_VERSION.endswith(version) or FILTERED_SCHEMA_VERSION.endswith(version)):
            yield f"{where}: current {version}: the tool writes {SCHEMA_VERSION} and {FILTERED_SCHEMA_VERSION}"
    for scopes in re.findall(r"openid(?:[, ]+(?:AdobeID|[a-z]+_[\w.]+))+", text):
        if scopes != CANONICAL_SCOPES:
            yield f"{where}: scopes {scopes!r}: use the canonical form"
    for rule_id in re.findall(r"\bdq\.\w+\.v\d+", text):
        if rule_id not in KNOWN_RULE_IDS:
            yield f"{where}: {rule_id} is not a rule ID"
    for columns in re.findall(r"`(severity,category,[\w,]+)`", text):
        if columns != ",".join(_REPORT_CSV_HEADERS):
            yield f"{where}: the columns of the quality report are {','.join(_REPORT_CSV_HEADERS)}"


def test_counts_codes_and_ids_are_right() -> None:
    problems = [
        p
        for path in [*USER_DOCS, *CONTRIBUTOR_DOCS, ROOT / ".env.example"]
        for p in fact_problems(rel(path), read(path))
    ]
    for name, tree in _modules().items():
        problems += fact_problems(name, "\n".join(s for s in sorted(_strings([tree])) if " " in s or "," in s))
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    "wrong",
    [
        "Two maintenance modes operate alone.",
        "Ends with `QUALITY` (16).",
        "It exits 18.",
        "Schema: `aa-sdr-snapshot/v1`.",
        "Current (`v3`) snapshots",
        "It reads `aa-sdr-snapshot/v1` through `v4`.",
        "SCOPES=openid, AdobeID, additional_info.projectedProductContext",
        "Use `openid AdobeID read_organizations`.",
        "`dq.old_name.v1`",
        "`severity,category,type`",
    ],
)
def test_a_wrong_fact_is_reported(wrong: str) -> None:
    assert list(fact_problems("page.md", wrong))


def test_env_example_names_only_what_the_tool_reads_from_the_file() -> None:
    named = set(re.findall(r"^(?:# ?)?([A-Z][A-Z_]+)=", read(ROOT / ".env.example"), re.MULTILINE))
    assert set(_ENV_NAMES) <= named
    assert not named - dotenv_names(), f"the tool does not read these from .env: {sorted(named - dotenv_names())}"


def test_variables_set_in_examples_are_read_by_the_tool() -> None:
    pattern = re.compile(r"(?:^|\s)(?:export |setx |\$Env:)([A-Z][A-Z_]+)")
    found = {name: rel(path) for path in USER_DOCS for name in pattern.findall(read(path))}
    assert len(found) > 4
    unknown = {name: page for name, page in found.items() if name not in env_names()}
    assert not unknown, f"the tool does not read these environment variables: {unknown}"


def test_alias_tables_give_the_formats_of_each_alias() -> None:
    for (name, _), blocks in _blocks().items():
        for block in blocks if name == "aliases" else ():
            shown = {_first_word(row[0]): re.split(r" \+ ", row[1].replace("`", "")) for row in block.rows}
            assert shown == _ALIASES, f"{block.where}: the alias table differs from output/registry.py"


def test_an_extra_that_the_tool_does_not_use_says_so() -> None:
    """An extra whose package no module imports gives the user nothing."""
    project = tomllib.loads(read(ROOT / "pyproject.toml"))["project"]
    imports = {
        name.split(".")[0].replace("_", "-")
        for tree in _modules().values()
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for name in [getattr(node, "module", None) or "", *(alias.name for alias in node.names)]
    }
    [block] = _blocks()["extras", INSTALL]
    promises = {_first_word(row[0]): row[2] for row in block.rows}
    for extra, packages in project["optional-dependencies"].items():
        if not {re.split(r"[<>=!~\[ ]", package)[0] for package in packages} & imports:
            assert promises[extra].startswith("Nothing"), f"{INSTALL}: src/ imports no package of the extra {extra!r}"


def test_a_badge_with_a_number_is_kept_by_a_workflow() -> None:
    """A static badge does not change with the code. The Python version has its own test in tests/meta."""
    workflow = read(ROOT / ".github" / "workflows" / "update-badges.yml")
    badges = re.findall(r"img\.shields\.io/badge/(\w+)-([^)\s]+)", read(ROOT / "README.md"))
    assert badges
    typed = [label for label, value in badges if re.search(r"\d", value) and f"badge/{label}-" not in workflow]
    assert set(typed) <= {"python"}, f"update these badges in update-badges.yml, or leave them out: {typed}"
