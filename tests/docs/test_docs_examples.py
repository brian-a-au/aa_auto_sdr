"""JSON examples, sheets and files in the docs look like the real output.

A ```json block has a comment `<!-- check: json-NAME -->` before it. NAME is a
key of `EXAMPLES`, which makes the real thing with the tool. With `excerpt`
after the name, the example may leave out keys."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import openpyxl
import pytest

from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.cli.commands.diff import _VALID_FORMATS as DIFF_FORMATS
from aa_auto_sdr.core.exceptions import AuthError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output.registry import _CONCRETE
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES
from aa_auto_sdr.sdr.quality_policy import load_policy
from tests.contracts._harness import ACTIONS, RSID, Workspace
from tests.docs._markdown import NUMBERS, ROOT, USER_DOCS, code, marked_blocks, read, rel

_AUDIT = ("--audit-naming", "--flag-stale", "--fail-on-quality", "critical")


def _output(ws: Workspace, *argv: str) -> Any:
    result = ws.run([*argv, "--format", "json", "--output", "-"])
    assert result.out, result
    return json.loads(result.out)


def _watch_events(ws: Workspace) -> list[Any]:
    """The events of one cycle that finds a change, commits it, and cannot push it."""
    for role in ("AUTHOR", "COMMITTER"):
        ws.monkeypatch.setenv(f"GIT_{role}_NAME", "test")
        ws.monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    argv = [RSID, "--watch", "--interval", "1h", "--snapshot-dir", ws.files["store"], "--git-commit", "--git-push"]
    ws.handle.getMetrics.side_effect = lambda *_a, **_k: []
    return [json.loads(line) for line in ws.run(argv).out.splitlines()]


def _error(ws: Workspace) -> Any:
    result = ws.run(["--diff", "gone.json", "gone.json", "--format", "json", "--output", "-"])
    return json.loads(result.err.splitlines()[-1])


def _describe(ws: Workspace) -> Any:
    ws.handle.getVirtualReportSuites.side_effect = KeyError("content")
    [record] = _output(ws, "--describe-reportsuite", RSID)
    return record


def _sdr(ws: Workspace) -> Any:
    document = _output(ws, RSID, *_AUDIT)
    return {"coverage": (document[0] if isinstance(document, list) else document)["coverage"]}


def _manifest(ws: Workspace) -> Any:
    assert ws.run([RSID, "--format", "csv"]).code == 0
    return json.loads(read(next(ws.root.glob("*._manifest.json"))))


def _snapshot(ws: Workspace) -> Any:
    assert ws.run([RSID, "--snapshot", "--snapshot-dir", "audited", *_AUDIT]).code == 0
    return json.loads(read(next((ws.root / "audited").rglob("*.json"))))


def _older(ws: Workspace) -> str:
    """The older snapshot, changed so that a diff has every kind of change."""
    text = read(ROOT / ws.files["snap_old"])
    envelope = json.loads(text.replace("US/Pacific", "US/Mountain").replace('"User ID"', '"Visitor ID"'))
    envelope["components"]["dimensions"].pop()
    path = ws.root / "older.json"
    path.write_text(json.dumps(envelope), encoding="utf-8")
    return str(path)


def _compare(ws: Workspace) -> Any:
    return _output(ws, RSID, "missing", "--compare-with-prev", "--snapshot-dir", ws.files["store"])


@dataclass(frozen=True)
class Example:
    make: Callable[[Workspace], Any] | None  # None: an input file of the tool
    pages: tuple[str, ...]


EXAMPLES = {
    "watch-change": Example(lambda ws: _watch_events(ws)[0], ("AGENTS.md",)),
    "watch-error": Example(lambda ws: _watch_events(ws)[1], ("AGENTS.md",)),
    "error": Example(_error, ("AGENTS.md", "docs/CLI_REFERENCE.md", "docs/OUTPUT_FORMATS.md")),
    "describe": Example(_describe, ("AGENTS.md",)),
    "policy": Example(None, ("docs/CLI_REFERENCE.md",)),
    "config": Example(
        lambda ws: json.loads(ws.run(["--sample-config"]).out), ("docs/CONFIGURATION.md", "docs/QUICKSTART.md")
    ),
    "coverage": Example(_sdr, ("docs/OUTPUT_FORMATS.md",)),
    "manifest": Example(_manifest, ("docs/OUTPUT_FORMATS.md",)),
    "snapshot": Example(_snapshot, ("docs/SNAPSHOT_DIFF.md",)),
    "diff": Example(lambda ws: _output(ws, "--diff", _older(ws), ws.files["snap_new"]), ("docs/SNAPSHOT_DIFF.md",)),
    "compare": Example(_compare, ("docs/SNAPSHOT_DIFF.md",)),
}


# --- JSON -------------------------------------------------------------------

_CUT = "…"  # stands for the parts that an example leaves out


def parse(text: str) -> Any:
    """Read an example. `...` outside a string stands for left-out parts."""

    def replace(match: re.Match[str]) -> str:
        return match[1] or (f'{{"{_CUT}": 0}}' if match[0].startswith("{") else f'"{_CUT}"')

    text = re.sub(r'("(?:[^"\\]|\\.)*")|\{\s*\.\.\.\s*\}|\.\.\.', replace, text.strip())
    return json.loads(text if text.startswith(("{", "[")) else f"{{{text}}}")


def _kind(value: Any) -> str:
    if isinstance(value, str):
        if re.match(r"\d{4}-\d\d-\d\dT", value):
            return "time"
        return "full path" if re.match(r"/|[A-Za-z]:[/\\]", value) else "text"
    if value is None or isinstance(value, bool):
        return json.dumps(None) if value is None else "true or false"
    return "number" if isinstance(value, (int, float)) else type(value).__name__


def differences(doc: Any, real: Any, *, excerpt: bool, at: str = "$") -> list[str]:
    """Where an example has other keys or other kinds of values than the real output."""
    if isinstance(doc, str) and (_CUT in doc or "..." in doc) and isinstance(real, (str, type(None))):
        return []
    if _kind(doc) != _kind(real):
        return [f"{at}: the example has {_kind(doc)}, the tool writes {_kind(real)}"]
    if isinstance(doc, dict) and doc:
        names = set(doc) - {_CUT}
        problems = [f"{at}: the tool writes no key {key!r}" for key in sorted(names - set(real))]
        if not excerpt and _CUT not in doc:
            problems += [f"{at}: the example has no key {key!r}" for key in sorted(set(real) - names)]
        for key in sorted(names & set(real)):
            problems += differences(doc[key], real[key], excerpt=excerpt, at=f"{at}.{key}")
        return problems
    if isinstance(doc, list):
        items = [item for item in doc if item != _CUT]
        if items and not real:
            return [f"{at}: the tool writes an empty list, so the example cannot be checked: change EXAMPLES"]
        # A list of names is a set of values, and a list of objects is compared with its most similar one.
        return [
            problem
            for i, item in enumerate(items)
            for problem in min((differences(item, r, excerpt=excerpt, at=f"{at}[{i}]") for r in real), key=len)
        ]
    return []


@pytest.mark.parametrize("name", EXAMPLES)
def test_json_examples_look_like_the_real_output(name: str, ws: Workspace) -> None:
    blocks = [b for path in USER_DOCS for b in marked_blocks(path) if b.name.split(" ")[0] == f"json-{name}"]
    assert blocks, f"no page has a JSON example with `<!-- check: json-{name} -->`"
    make, problems = EXAMPLES[name].make, []
    if make is None:
        for block in blocks:
            (ws.root / "example.json").write_text(block.text, encoding="utf-8")
            load_policy(ws.root / "example.json")  # raises for a wrong key or value
        return
    real = make(ws)
    for block in blocks:
        found = differences(parse(block.text), real, excerpt=block.name.endswith(" excerpt"))
        problems += [f"{block.where}: {problem}" for problem in found]
    assert not problems, "Correct the JSON example in the docs:\n" + "\n".join(problems)


def test_every_json_block_has_a_marker() -> None:
    blocks = [(path, block) for path in USER_DOCS for block in code(path) if block.lang == "json"]
    assert len(blocks) > 8
    checked = {b.text for path in USER_DOCS for b in marked_blocks(path) if b.name.startswith("json-")}
    missing = [block.where for _, block in blocks if block.text not in checked]
    assert not missing, f"add `<!-- check: json-NAME -->` above these JSON blocks, with a name of EXAMPLES: {missing}"


def test_a_wrong_json_example_is_reported() -> None:
    real = {"path": "/tmp/x.json", "at": "2026-01-01T00:00:00Z", "n": 1, "items": [{"id": "a", "ok": True}]}
    assert differences({"path": "x.json"}, real, excerpt=True)
    assert differences({"at": "yesterday"}, real, excerpt=True)
    assert differences({"n": "1"}, real, excerpt=True)
    assert differences({"items": [{"id": "a", "good": True}]}, real, excerpt=True)
    assert differences({"n": 1}, real, excerpt=False)
    assert not differences(
        parse('{"n": 5, "items": [{"id": "z", ...: 0}]}'.replace("...: 0", '"ok": false')), real, excerpt=True
    )
    assert not differences(parse('"path": "/a/b.json", "items": [ ... ]'), real, excerpt=True)


# --- sheets and files -------------------------------------------------------


def _tables(ws: Workspace, *extra: str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """The header row of each sheet and of each CSV file (by its section) of a real run."""
    assert ws.run([RSID, "--format", "excel", *extra]).code == 0
    assert ws.run([RSID, "--format", "csv", *extra]).code == 0
    book = openpyxl.load_workbook(next(ws.root.glob("*.xlsx")))
    sheets = {s.title: [str(c.value) for c in s[1] if c.value is not None] for s in book.worksheets}
    files = {}
    for path in ws.root.glob("*.csv"):
        with path.open(encoding="utf-8-sig", newline="") as handle:
            files[path.name.split(".")[-2]] = next(csv.reader(handle))
    return sheets, files


def layout_problems(where: str, text: str, sheets: dict[str, list[str]], files: dict[str, list[str]]) -> Iterator[str]:
    """Wrong numbers and lists of sheets, CSV files and their columns."""
    number = rf"\b(\d+|{'|'.join(NUMBERS)})(?:\*\*)?"
    for noun, there in ((r"[- ]sheets?(?: workbook)?\b", sheets), (r" (?:CSV )?files?(?=:| \()", files)):
        for match in re.finditer(number + noun, text, re.IGNORECASE):
            said = NUMBERS.get(match[1].lower()) or int(match[1])
            if said > 2 and said != len(there):
                yield f"{where}: {match[0]!r}: there are {len(there)}"
    for names in re.findall(r"\d+ files: ([\w, ]+)", text):
        if set(names.split(", ")) != set(files):
            yield f"{where}: the CSV files are {', '.join(files)}"
    for names in re.findall(r"sheet order:\*\* (.*)", text):
        if re.findall(r"\d+\. ([A-Z][\w ]+?)(?= ·|\.)", names) != list(sheets):
            yield f"{where}: the sheets are {', '.join(sheets)}"
    written = len(files) + 1  # with the manifest
    for count in re.findall(r"\b(\d+) for csv|format=csv [^\n]*?count=(\d+)", text):
        if int(count[0] or count[1]) != written:
            yield f"{where}: the csv writer logs count={written}"
    headings = re.findall(r"^#+ Sheet (\d+): (.+)$", text, re.MULTILINE)
    if headings and [(int(n), name) for n, name in headings] != list(enumerate(sheets, 1)):
        yield f"{where}: the 'Sheet N' headings must be, in this order: {', '.join(sheets)}"
    known = [set(header) for header in (*sheets.values(), *files.values())]
    for columns in re.findall(r"\(columns ((?:`[^`]+`[,\s]*)+)\)", text):
        if set(re.findall(r"`([^`]+)`", columns)) not in known:
            yield f"{where}: no sheet and no CSV file has the columns {columns}"


def test_sheets_and_csv_files_are_as_documented(ws: Workspace) -> None:
    sheets, files = _tables(ws)
    assert len(sheets) > 5
    assert len(files) > 5
    problems = [p for path in USER_DOCS for p in layout_problems(rel(path), read(path), sheets, files)]
    for path in USER_DOCS:
        for block in marked_blocks(path):
            if block.name.startswith("columns "):
                name = block.name.removeprefix("columns ")
                shown = {column for row in block.rows for column in row[0].split(" / ")}
                if shown != set(sheets.get(name, [])):
                    problems.append(f"{block.where}: the columns of {name} are {sheets.get(name)}")
    audited = set(_tables(ws, *_AUDIT)[1]) - set(COMPONENT_FAMILIES)
    lists = [b for b in marked_blocks(ROOT / "AGENTS.md") if b.name == "csv-files"]
    problems += [f"{b.where}: does not name the CSV file {name}" for b in lists for name in audited - b.words]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    "wrong",
    ["It has 9 sheets.", "A 9-sheet workbook", "(1 files: summary)", "### Sheet 1: Coverage", "(columns `a`, `b`)"],
)
def test_a_wrong_layout_is_reported(wrong: str) -> None:
    assert list(layout_problems("page.md", wrong, {"Summary": ["x"], "Coverage": ["y"]}, {"summary": ["a"], "x": []}))


def test_format_support_table_is_right(ws: Workspace) -> None:
    """Run each format with each kind of command. A format that the command does not have is refused."""
    refused = {ExitCode.USAGE, ExitCode.OUTPUT}
    openpyxl.Workbook().save(ws.root / "x.xlsx")
    commands = {
        "Generate": [RSID, "--dry-run"],
        "Diff": ["--diff", ws.files["snap_old"], ws.files["snap_new"]],
        "List/Inspect": ["--list-metrics", RSID],
        "Inventory": ["--inventory-summary", RSID],
    }
    [block] = [b for b in marked_blocks(ROOT / "docs" / "QUICK_REFERENCE.md") if b.name == "format-support"]
    names = {name for row in block.rows for name in re.findall(r"`([^`]+)`", row[0])}
    assert names >= _CONCRETE | set(DIFF_FORMATS), "the table does not have every format"
    problems = []
    for row in block.rows:
        for (command, argv), cell in zip(commands.items(), row[1:], strict=False):
            for name in re.findall(r"`([^`]+)`", row[0]):
                extra = ["--template", "x.xlsx"] if name == "excel-template" else []
                works = ws.run([*argv, "--format", name, *extra]).code not in refused
                # `console` and `table` name one thing: the default, which some commands do not take as a value.
                if works != ("✅" in cell) and "default" not in cell:
                    problems.append(f"{block.where}: {command} with --format {name}: works={works}")
    assert not problems, "\n".join(problems)


def test_the_json_error_envelope_comes_from_the_documented_commands(ws: Workspace) -> None:
    """With `--format json --output -`, make every command fail, and look at the last line of stderr."""
    [block] = [b for b in marked_blocks(ROOT / "AGENTS.md") if b.name == "error-envelope"]
    documented = {word.split(" ")[0] for word in block.words}

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AuthError("refused")

    ws.monkeypatch.setattr(AaClient, "from_credentials", refuse)
    ws.files = dict.fromkeys(ws.files, "gone.json")
    failed, problems = 0, []
    for name, action in ACTIONS.items():
        result = ws.action(name, "--format", "json", "--output", "-", stdin="")
        if result.code in (ExitCode.OK, ExitCode.USAGE, ExitCode.OUTPUT) or not result.err.strip():
            continue  # did not fail, or does not have this output
        failed += 1
        envelope = result.err.strip().splitlines()[-1].startswith('{"error":')
        option = next((word for word in action.argv if word.startswith("--")), None)
        if envelope != (option in documented if option else True):
            problems.append(f"{name}: envelope={envelope}")
    assert failed > 8
    assert not problems, f"{block.where} names other commands than those that print a JSON error: {problems}"
