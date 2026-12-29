"""Every file the tool reads gets the same set of bad files.

`INPUTS` holds one entry per file input. Two tests keep it complete: one reads
the parser, so a new file option fails here until it has an entry, and one
reads the source, so a new function that opens a file does too."""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core import notices
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES
from tests.contracts._harness import CREDENTIALS, RSID, Result, Workspace
from tests.output.writers.conftest import _build_template

SRC = Path(__file__).parents[2] / "src" / "aa_auto_sdr"
CONFIG, USAGE, OUTPUT, SNAPSHOT, GENERIC = (
    ExitCode.CONFIG,
    ExitCode.USAGE,
    ExitCode.OUTPUT,
    ExitCode.SNAPSHOT,
    ExitCode.GENERIC,
)
# Times in the names of saved captures: between the two of the workspace, and after both.
MIDDLE, NEWEST = "2026-05-05T05-05-05+00-00", "2099-01-01T00-00-00+00-00"
SUITE_STORE = f"home/.aa/orgs/default/snapshots/{RSID}"


@dataclass(frozen=True)
class Input:
    """One file input: where the file is, the commands that read it, and what a bad one gives."""

    good: str  # the workspace file with good content
    runs: tuple[tuple[str, ...], ...]  # command lines; {bad} is the file, {sdr} and so on are workspace files
    codes: tuple[ExitCode, ...]  # the documented exit codes for a file that cannot be used
    place: str = "work/given.json"  # relative to the parent of the working folder
    shown: str = ""  # what the message must hold; the file name when empty
    option: str | None = None  # parser destination that names the file; None for a file the tool looks up itself
    kind: str = "json"
    fine: frozenset[str] = frozenset()  # bad files that are valid here, e.g. no .env at all
    skipped: bool = False  # the tool may go on without the file, with a warning that names it
    unset: tuple[str, ...] = ()  # environment variables that would win over the file


_CREDS = tuple(CREDENTIALS)
_NOTION = ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID")
INPUTS: dict[str, Input] = {
    "config": Input(
        "creds",
        ((RSID, "--config", "{bad}"), ("--show-config", "--config", "{bad}"), ("--config-status", "--config", "{bad}")),
        (CONFIG,),
        option="config",
    ),
    "profile": Input(
        "creds",
        ((RSID, "--profile", "given"), ("--profile-test", "given")),
        (CONFIG,),
        place="home/.aa/orgs/given/config.json",
        shown="given",
        option="profile",
    ),
    "profile_show": Input(
        "creds",
        (("--profile-show", "given"),),
        (CONFIG,),
        place="home/.aa/orgs/given/config.json",
        shown="given",
        fine=frozenset({"empty object"}),  # shown as a profile with empty fields
    ),
    "profile_import": Input("creds", (("--profile-import", "new", "{bad}"),), (CONFIG,), option="profile_import"),
    "working_config": Input(
        "creds",
        ((RSID,), ("--show-config",), ("--config-status",)),
        (CONFIG,),
        place="work/config.json",
        fine=frozenset({"missing"}),
        unset=_CREDS,
    ),
    "dotenv": Input(
        "dotenv",
        ((RSID,), ("--show-config",)),
        (CONFIG,),
        place="work/.env",
        kind="dotenv",
        fine=frozenset({"missing", "directory"}),  # a folder named .env is often a virtual environment
        skipped=True,
        unset=_CREDS,
    ),
    "dotenv_notion": Input(
        "dotenv",
        (("--push-to-notion", "{sdr}"),),
        (GENERIC,),
        place="work/.env",
        kind="dotenv",
        fine=frozenset({"missing", "directory"}),
        skipped=True,
        unset=_NOTION,
    ),
    "quality_policy": Input(
        "policy",
        ((RSID, "--quality-policy", "{bad}"),),
        (CONFIG,),
        option="quality_policy",
        fine=frozenset({"empty object"}),
    ),
    "template": Input(
        "template",
        ((RSID, "--template", "{bad}"), ("--render-from", "{sdr}", "--template", "{bad}")),
        (USAGE, OUTPUT),
        place="work/given.xlsx",
        option="template",
        kind="xlsx",
    ),
    "render_from": Input("sdr", (("--render-from", "{bad}"),), (SNAPSHOT, GENERIC), option="render_from"),
    "push_to_notion": Input("sdr", (("--push-to-notion", "{bad}"),), (GENERIC,), option="push_to_notion"),
    "diff": Input(
        "snap_new", (("--diff", "{snap_old}", "{bad}"), ("--diff", "{bad}", "{snap_old}")), (SNAPSHOT,), option="diff"
    ),
    "git": Input(
        "snap_new",
        (("--diff", "{snap_old}", "git:HEAD:{bad}"), ("--render-from", "git:HEAD:{bad}")),
        (SNAPSHOT,),
        kind="git",
    ),
    "newest_capture": Input(
        "snap_new",
        (
            ("--compare-with-prev", RSID),
            ("--diff", "{snap_old}", f"{RSID}@latest", "--snapshot-dir", "{store}"),
            ("--render-from", f"{RSID}@latest", "--snapshot-dir", "{store}"),
        ),
        (SNAPSHOT,),
        place=f"{SUITE_STORE}/{NEWEST}.json",
        fine=frozenset({"missing"}),
    ),
    "capture_in_window": Input(
        "snap_new",
        ((RSID, "--trending-window", "900w", "--snapshot-dir", "{store}"),),
        (SNAPSHOT,),
        place=f"{SUITE_STORE}/{MIDDLE}.json",
        fine=frozenset({"missing"}),
    ),
    "older_capture": Input(
        "snap_new",
        (("--compare-with-prev", RSID),),
        (SNAPSHOT,),
        place=f"{SUITE_STORE}/{MIDDLE}.json",
        shown=MIDDLE,
        fine=frozenset({"missing"}),
        skipped=True,
    ),
    "watch_history": Input(
        "snap_new",
        ((RSID, "--watch", "--interval", "1h", "--snapshot-dir", "{store}"),),
        (),
        place=f"{SUITE_STORE}/{NEWEST}.json",
        fine=frozenset({"missing"}),
        skipped=True,
    ),
    "notion_registry": Input(
        "registry",
        (("--push-to-notion", "{sdr}", "--output-dir", "."), ("--notion-prune-orphans", "--yes")),
        (OUTPUT,),
        place="work/.notion_pages.json",
        # An empty file and an empty object hold no pages, which is a valid registry.
        fine=frozenset({"missing", "empty", "empty object"}),
    ),
}

# Options that take a value and name no file to read. A metavar in this set needs no entry of its own.
NOT_A_FILE_METAVARS = frozenset(
    [
        "RSID_OR_NAME",
        "STR",
        "FIELD",
        "N",
        "FMT",
        "DURATION",
        "TEXT",
        "NAME",
        "CSV",
        "TYPES",
        "SECONDS",
        "ENTRIES",
        "CODE",
        "DATABASE_ID",
    ]
)
NOT_READ = {
    "output_dir": "a folder to write into",
    "output": "a file to write",
    "run_summary_json": "a file to write",
    "snapshot_dir": "a folder; the captures in it are the entries newest_capture and older_capture",
    "diff_labels": "text for the report",
}


def _names_a_file(action: argparse.Action) -> bool:
    takes_value = action.nargs != 0 and action.choices is None
    metavars = action.metavar if isinstance(action.metavar, tuple) else (action.metavar,)
    return takes_value and not set(metavars) <= NOT_A_FILE_METAVARS


def test_every_file_option_is_an_input() -> None:
    options = {a.dest for a in build_parser()._actions if _names_a_file(a)}
    known = {i.option for i in INPUTS.values() if i.option} | set(NOT_READ)
    assert options == known, (
        f"New or removed option that can name a file: {sorted(options ^ known)}. Add an option that the tool reads "
        "to INPUTS, so that it gets the bad files, or add it to NOT_READ with the reason."
    )


# Each function of src/ that reads a file, with the inputs that go through it.
READERS: dict[str, tuple[str, ...]] = {
    "core/profiles.py:read_config_object": ("config", "profile", "profile_show", "working_config"),
    "cli/commands/profiles.py:import_run": ("profile_import",),
    "core/credentials.py:_from_dotenv": ("dotenv",),
    "output/notion_client_guard.py:_dotenv_settings": ("dotenv_notion",),
    "sdr/quality_policy.py:load_policy": ("quality_policy",),
    "cli/main.py:_is_xlsx_package": ("template",),
    "output/writers/excel_template.py:write": ("template",),
    "cli/commands/render_from.py:_load_token": ("render_from",),
    "cli/commands/push_to_notion.py:run_push_to_notion": ("push_to_notion",),
    "snapshot/resolver.py:_resolve_path": ("diff", "newest_capture"),
    "snapshot/resolver.py:_resolve_git": ("git",),
    "snapshot/store.py:load_snapshot": ("capture_in_window", "watch_history"),
    "output/notion_registry.py:load_registry": ("notion_registry",),
    "cli/commands/watch.py:publish": (),  # the snapshot that this same cycle wrote
}
_READ_CALLS = frozenset(
    {"read_text", "read_bytes", "read_json", "dotenv_values", "load_workbook", "ZipFile", "git_show"}
)
_JSON_READER = "core/json_io.py"


def _call_name(node: ast.Call) -> str:
    return getattr(node.func, "attr", None) or getattr(node.func, "id", "")


def _opens_for_reading(node: ast.Call) -> bool:
    if _call_name(node) != "open" or ast.unparse(node.func) == "os.open":
        return False
    mode = [
        *node.args[1 if isinstance(node.func, ast.Name) else 0 :],
        *(k.value for k in node.keywords if k.arg == "mode"),
    ]
    text = mode[0].value if mode and isinstance(mode[0], ast.Constant) else "r"
    return "r" in str(text) or "+" in str(text)


def reading_calls(source: str) -> Iterator[tuple[str, ast.Call]]:
    """Each call that reads a file or parses JSON, with the name of the function it is in."""

    def walk(node: ast.AST, function: str) -> Iterator[tuple[str, ast.Call]]:
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function
            if isinstance(child, ast.Call):
                parses = ast.unparse(child.func) in ("json.load", "json.loads")
                if parses or _call_name(child) in _READ_CALLS or _opens_for_reading(child):
                    yield inner, child
            yield from walk(child, inner)

    yield from walk(ast.parse(source), "<module>")


def _source_reads() -> list[tuple[str, str, ast.Call]]:
    return [
        (path.relative_to(SRC).as_posix(), function, call)
        for path in sorted(SRC.rglob("*.py"))
        for function, call in reading_calls(path.read_text(encoding="utf-8"))
    ]


def test_every_function_that_reads_a_file_is_covered() -> None:
    found = {
        f"{file}:{function}"
        for file, function, call in _source_reads()
        if file != _JSON_READER and not ast.unparse(call.func).startswith("json.")
    }
    assert found == set(READERS), (
        f"Functions that read a file and READERS differ: {sorted(found ^ set(READERS))}. "
        "Add the function to READERS with the entries of INPUTS that go through it."
    )
    assert {name for names in READERS.values() for name in names} <= set(INPUTS)


# json.loads on text that this process made itself.
_OWN_JSON = {"cli/commands/compare_with_prev.py:_run_multiple": "the report that it has just rendered"}


def test_json_is_parsed_in_one_place() -> None:
    found = {
        f"{file}:{function}"
        for file, function, call in _source_reads()
        if file != _JSON_READER and ast.unparse(call.func).startswith("json.")
    }
    assert found == set(_OWN_JSON), (
        f"{sorted(found ^ set(_OWN_JSON))}: read JSON with core.json_io.read_json or parse_json. json.load raises "
        "errors that are not JSONDecodeError for some files, and it refuses a byte-order mark."
    )


def test_home_folders_expand_without_an_error() -> None:
    """`~name/...` is text from the user, and Path.expanduser raises RuntimeError when there is no such user."""
    found = [
        f"{path.relative_to(SRC).as_posix()}:{node.lineno}"
        for path in sorted(SRC.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute) and node.attr == "expanduser" and ast.unparse(node.value) != "os.path"
    ]
    assert not found, f"{found}: use os.path.expanduser, which leaves an unknown name as it is."


def _text_calls_without_encoding(source: str) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and ast.unparse(node.func).startswith("subprocess.")
        and {k.arg for k in node.keywords} & {"text", "universal_newlines"}
        and not any(k.arg == "encoding" for k in node.keywords)
    ]


def test_output_of_another_program_is_decoded_as_utf8() -> None:
    assert _text_calls_without_encoding("subprocess.run(['git'], text=True)") == [1]
    assert not _text_calls_without_encoding("subprocess.run(['git'], text=True, encoding='utf-8')")
    sources = {path: path.read_text(encoding="utf-8") for path in SRC.rglob("*.py")}
    assert any("subprocess.run(" in text for text in sources.values())
    found = [f"{p.name}:{line}" for p, text in sources.items() for line in _text_calls_without_encoding(text)]
    assert not found, f"{found}: pass encoding='utf-8' with text=True. The default is the code page on Windows."


def test_the_source_scan_sees_each_kind_of_read() -> None:
    bad = "def f(p):\n p.open()\n p.open('rb')\n open(p)\n open(p, mode='r+')\n json.loads(x)\n p.read_text()\n read_json(p)\n"
    good = "def f(p):\n p.open('w')\n open(p, 'a')\n os.open(p, 1)\n json.dumps(p)\n p.write_text('')\n"
    assert [name for name, _ in reading_calls(bad)] == ["f"] * 7
    assert not list(reading_calls(good))


# --- the bad files ---------------------------------------------------------

# A function that puts a bad file at the path.
Spoil = Callable[[Path], object]


def _content(data: bytes) -> Spoil:
    return lambda path: path.write_bytes(data)


def _unreadable(good: bytes) -> Spoil:
    def spoil(path: Path) -> None:
        path.write_bytes(good)
        path.chmod(0)

    return spoil


def _package_parts(good: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(good)) as package:
        return {name: package.read(name) for name in package.namelist()}


def _package(parts: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in parts.items():
            package.writestr(name, data)
    return buffer.getvalue()


def bad_files(kind: str, good: bytes) -> dict[str, Spoil]:
    """The bad files for one kind of input, by name."""
    cases: dict[str, Spoil] = {
        "missing": lambda _path: None,
        "directory": lambda path: path.mkdir(),
        "not UTF-8": _content(b"ORG_ID=\xff\xfe\x80\x81{}"),
        "UTF-16": _content(good.decode("utf-8", "replace").encode("utf-16")),
    }
    if os.name != "nt" and os.geteuid() != 0 and kind != "git":  # git stores no unreadable file
        cases["unreadable"] = _unreadable(good)
    if kind == "dotenv":
        return cases
    cases |= {"empty": _content(b""), "truncated": _content(good[: len(good) // 2]), "text": _content(b"hello")}
    if kind == "xlsx":
        middle = len(good) // 3
        cases["damaged member"] = _content(
            good[:middle] + bytes(b ^ 0xFF for b in good[middle : middle + 40]) + good[middle + 40 :]
        )
        cases["another zip"] = _content(_package({"a.txt": b"a"}))
        return cases
    for text in ("[]", "[{}]", '"text"', "7", "null", "true", "NaN"):
        cases[f"top level {text}"] = _content(text.encode())
    cases["empty object"] = _content(b"{}")
    # Not a JSONDecodeError in the json module: RecursionError and a plain ValueError.
    cases["nested too deeply"] = _content(b'{"a":' * 100_000)
    cases["number with too many digits"] = _content(b'{"a": ' + b"9" * 10_000 + b"}")
    return cases


_LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\d [\d:,]+ - (\w+) - ")


def _told(result: Result) -> str:
    """The lines on stderr that a person reads: plain lines and warnings, not the log of the run."""
    levels = ((_LOG_LINE.match(line), line) for line in result.err.splitlines())
    return "\n".join(line for match, line in levels if match is None or match[1] == "WARNING")


@pytest.fixture
def files(ws: Workspace, tmp_path: Path) -> Workspace:
    """The workspace, with a good file for every input and a Notion client that accepts everything."""
    good = {
        "policy": json.dumps({"fail_on_quality": "CRITICAL", "naming": {"metrics": {"pattern": "."}}}),
        "registry": json.dumps({RSID: {"current": "page", "superseded": ["old"]}}),
        "dotenv": "".join(f"{k}={v}\n" for k, v in CREDENTIALS.items()) + "NOTION_TOKEN=t\nNOTION_PARENT_PAGE_ID=p\n",
    }
    for name, text in good.items():
        path = tmp_path / f"good_{name}"
        path.write_text(text, encoding="utf-8")
        ws.files[name] = str(path)
    ws.files["template"] = str(_build_template(tmp_path / "good_template.xlsx"))
    client = MagicMock(name="notion_client.Client()")
    client.pages.create.return_value = {"id": "page"}
    client.blocks.children.list.return_value = {"results": [], "has_more": False}
    ws.monkeypatch.setattr("notion_client.Client", lambda **_kw: client)
    return ws


def _runs(ws: Workspace, entry: Input, bad: str) -> Iterator[Result]:
    for name in entry.unset:
        ws.monkeypatch.delenv(name, raising=False)
    for run in entry.runs:
        # The tool prints some notices once per process, and each run here stands for a process.
        notices.reset()
        yield ws.run([arg.format(bad=bad, **ws.files) for arg in run])


def _clear(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.chmod(0o600)
        path.unlink()


def _state(path: Path) -> object:
    """The content and mode of a file, to see that a run did not touch it."""
    if not path.exists() or path.is_dir():
        return path.exists()
    mode = path.stat().st_mode
    if mode & 0o400:
        return mode, path.read_bytes()
    return mode, path.stat().st_size, path.stat().st_mtime_ns


# Their result is a report on stdout, and a failure is part of it.
_REPORTS_ON_STDOUT = {"--profile-test", "--watch"}


def _problem(entry: Input, name: str, result: Result, shown: str) -> str | None:
    """The rule that the run of one bad file broke, or None."""
    if result.escaped is not None:
        return "a traceback"
    if name in entry.fine:
        return None
    if result.code != 0 and result.code not in entry.codes:
        return f"exit {result.code}, documented {[int(c) for c in entry.codes]}"
    if result.code == 0 and not entry.skipped:
        return "exit 0 for a file that cannot be used"
    report = result.out if _REPORTS_ON_STDOUT & set(result.argv) else ""
    if shown not in _told(result) + report:
        return f"no message on stderr that names {shown}"
    return None


def _git_commit(folder: Path) -> None:
    for args in (["init", "-q"], ["add", "-A", "-f"], ["-c", "commit.gpgsign=false", "commit", "-q", "-m", "x"]):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", *identity, *args], cwd=folder, check=True, capture_output=True)


_FIX = (
    "A file that cannot be used gives a documented exit code and one line on stderr that names it, with no traceback, "
    "and the file stays as it is. Catch OSError and ValueError where the file is read, and check the type of the result."
)


@pytest.mark.parametrize("name", INPUTS)
def test_bad_files(files: Workspace, tmp_path: Path, name: str) -> None:
    entry = INPUTS[name]
    good = Path(files.files[entry.good]).read_bytes()
    cases = bad_files(entry.kind, good)
    path = tmp_path / entry.place
    path.parent.mkdir(parents=True, exist_ok=True)
    problems = []
    if entry.kind == "git":  # one commit that holds every bad file
        numbered = {case: f"case{number}.json" for number, case in enumerate(cases)}
        for case, spoil in cases.items():
            spoil(files.root / numbered[case])
        (files.root / numbered["directory"] / "inside").write_text("x", encoding="utf-8")
        _git_commit(files.root)
    for case, spoil in cases.items():
        if entry.kind != "git":
            spoil(path)
        shown = numbered[case] if entry.kind == "git" else entry.shown or path.name
        before = _state(path)
        for result in _runs(files, entry, shown if entry.kind == "git" else str(path)):
            problem = _problem(entry, case, result, shown)
            if problem is None and case not in entry.fine and _state(path) != before:
                problem = "the file was changed"
            if problem:
                problems.append(
                    f"{case}: {' '.join(result.argv)[-90:]}: {problem}\n    {result.traceback[-400:] or _told(result)[-300:]}"
                )
        _clear(path)
    assert not problems, f"{_FIX}\n" + "\n".join(problems)


@pytest.mark.parametrize("name", [n for n, i in INPUTS.items() if i.kind != "xlsx"])
def test_a_byte_order_mark_changes_nothing(files: Workspace, tmp_path: Path, name: str) -> None:
    entry = INPUTS[name]
    good = Path(files.files[entry.good]).read_bytes()
    codes = []
    for mark in (b"", b"\xef\xbb\xbf"):
        path = tmp_path / entry.place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(mark + good)
        if entry.kind == "git":
            _git_commit(files.root)
        path.chmod(0o600)
        results = list(_runs(files, entry, path.name if entry.kind == "git" else str(path)))
        shutil.rmtree(files.home / ".aa" / "orgs" / "new", ignore_errors=True)  # made by --profile-import
        assert [r.code for r in results] == [0] * len(results), "\n".join(map(str, results))
        codes.append([re.sub(r"\d+", "", _told(r)) for r in results])
        path.unlink()
    assert codes[0] == codes[1], "A UTF-8 byte-order mark changed the result. Read the file as utf-8-sig."


# Text a shell can pass where a path belongs.
_ODD_PATHS = (
    "",
    " ",
    "-",
    ".",
    "~no_such_user_here/a.json",
    "x" * 5000,
    "\udcff.json",
    "git:",
    "git::",
    "git:-x:y",
    "@",
    "a@",
)


@pytest.mark.parametrize("name", [n for n, i in INPUTS.items() if any("{bad}" in arg for run in i.runs for arg in run)])
def test_odd_path_text(files: Workspace, tmp_path: Path, name: str) -> None:
    entry = INPUTS[name]
    problems = []
    locked = tmp_path / "locked"
    locked.mkdir(mode=0)  # Path.exists() of a file in it raises before Python 3.14
    for text in (*_ODD_PATHS, str(locked / "a.json")):
        for result in _runs(files, entry, text):
            if result.escaped is not None:
                problems.append(f"{result.argv} with {text[:40]!r}: a traceback\n    {result.traceback[-400:]}")
            elif result.code == 0 and not _told(result):
                problems.append(f"{result.argv} with {text[:40]!r}: ignored without a word")
    locked.chmod(0o700)
    assert not problems, "Odd path text gives an error line, never a traceback or silence.\n" + "\n".join(problems)


_ODD_DURATIONS = (
    "",
    " ",
    "0h",
    "-1d",
    "1",
    "d",
    "1.5h",
    "1h\n",
    "nan",
    "inf",
    "3000000d",
    "9" * 400 + "h",
    "9" * 5000 + "h",
)


def _duration_options() -> set[str]:
    return {a.option_strings[0] for a in build_parser()._actions if a.metavar == "DURATION"}


_DURATION_RUNS = {
    "--trending-window": (RSID, "--snapshot-dir", "{store}"),
    "--keep-since": ("--prune-snapshots", "--yes", "--snapshot-dir", "{store}"),
    "--interval": (RSID, "--watch"),
}


def test_odd_durations(files: Workspace) -> None:
    assert set(_DURATION_RUNS) == _duration_options(), "Add the new DURATION option to _DURATION_RUNS."
    problems = []
    for option, run in _DURATION_RUNS.items():
        for text in _ODD_DURATIONS:
            # With `=`, so that argparse does not read "-1d" as an option.
            result = files.run([*(arg.format(**files.files) for arg in run), f"{option}={text}"])
            # A window of 0 hours is valid and holds nothing.
            if result.escaped is not None or result.code not in (USAGE, CONFIG, ExitCode.NOT_FOUND):
                problems.append(f"{option}={text[:20]!r}: exit {result.code}\n    {result.traceback[-300:]}")
    assert Path(files.files["snap_old"]).exists()
    assert not problems, "A duration that makes no sense gives exit 2, 10 or 13.\n" + "\n".join(problems)


# --- the workbook given with --template ------------------------------------


def _fill(files: Workspace, template: Path) -> tuple[Result, Path]:
    out = files.root / "filled"
    result = files.run(["--render-from", files.files["sdr"], "--template", str(template), "--output-dir", str(out)])
    return result, out / f"{RSID}.xlsx"


def test_each_damaged_part_of_a_template(files: Workspace, tmp_path: Path) -> None:
    """A workbook that is a good ZIP and has one part that is missing or is not what it should be."""
    parts = _package_parts(Path(files.files["template"]).read_bytes())
    template = tmp_path / "given.xlsx"
    problems = []
    for part in parts:
        for case, data in {"missing": None, "empty": b"", "not XML": b"hello", "other XML": b"<a/>"}.items():
            changed = {name: content for name, content in parts.items() if name != part}
            template.write_bytes(_package(changed if data is None else changed | {part: data}))
            result, _ = _fill(files, template)
            typed = result.code == 0 or (result.code in INPUTS["template"].codes and template.name in _told(result))
            if result.escaped is not None or not typed:
                problems.append(f"{part} {case}: exit {result.code}\n    {result.traceback[-300:] or _told(result)}")
    assert not problems, f"{_FIX}\n" + "\n".join(problems)


def _texts(workbook: Path) -> set[str]:
    import openpyxl

    sheets = openpyxl.load_workbook(workbook, read_only=True)
    try:
        return {str(cell) for ws in sheets for row in ws.iter_rows(values_only=True) for cell in row if cell}
    finally:
        sheets.close()


def _clear_headers(sheet: Any, keep: str | None = None) -> None:
    for cell in sheet[6]:
        cell.value = cell.value if cell.value == keep else None


def test_no_template_shape_loses_a_component(files: Workspace, tmp_path: Path) -> None:
    """A component that the full template takes is also in the workbook made from any other shape of it."""
    import openpyxl

    sdr = json.loads(Path(files.files["sdr"]).read_text(encoding="utf-8"))
    components = {row["id"]: row for family in COMPONENT_FAMILIES for row in sdr[family]}

    def present(workbook: Path) -> set[str]:
        texts = _texts(workbook)
        return {i for i, c in components.items() if {i, i.split("/")[-1], c["name"], c.get("description")} & texts}

    good = Path(files.files["template"])
    shapes: dict[str, Callable[[Any], object]] = {"full": lambda _wb: None}
    for sheet in openpyxl.load_workbook(good).worksheets:
        name = sheet.title
        shapes[f"no sheet {name}"] = lambda wb, n=name: wb.remove(wb[n])
        shapes[f"merged cells in {name}"] = lambda wb, n=name: wb[n].merge_cells("D7:F9")  # not the column with the ID
        shapes[f"merged column in {name}"] = lambda wb, n=name: wb[n].merge_cells("D2:D60")
        shapes[f"no headers in {name}"] = lambda wb, n=name: _clear_headers(wb[n])
        for header in filter(None, (cell.value for cell in sheet[6])):
            shapes[f"only the header {header} in {name}"] = lambda wb, n=name, h=header: _clear_headers(wb[n], h)
    template = tmp_path / "given.xlsx"
    problems = []
    refused = 0
    expected: set[str] = set()
    for case, change in shapes.items():
        wb = openpyxl.load_workbook(good)
        change(wb)
        wb.save(template)
        result, made = _fill(files, template)
        if result.code == OUTPUT and "merged range" in _told(result):
            refused += 1  # documented: nothing is written
            continue
        if result.escaped is not None or result.code != 0:
            problems.append(f"{case}: exit {result.code}\n    {result.traceback[-300:] or _told(result)}")
        elif case == "full":
            expected = present(made)
        elif lost := sorted(expected - present(made)):
            problems.append(f"{case}: not in the workbook: {lost}")
    assert not problems, "Rows that do not fit the template go to the Overflow sheet.\n" + "\n".join(problems)
    assert expected
    assert refused, "No shape has a merged range over a cell that is filled."
    assert len(shapes) > 20
