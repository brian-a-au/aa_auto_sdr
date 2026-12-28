"""Every command against every failure: the right exit code, a message on stderr, no traceback.

Faults are injected where the outside world is: the sign-in, the SDK handle, the file system and
the keyboard. The commands come from `ACTIONS`, the error types from their base class, the formats
from the writer registry, and the file operations from src/. A new one is covered at once, or a
completeness test here fails until somebody classifies it."""

from __future__ import annotations

import ast
import builtins
import errno
import inspect
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock
from urllib.parse import quote

import pytest
import requests

from aa_auto_sdr.api import fetch
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.core import exceptions
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output import registry
from tests.contracts._harness import (
    ACTIONS,
    CLIENT_ACTIONS,
    CREDENTIALS,
    RSID,
    RSID_2,
    Result,
    Workspace,
    fake_handle,
    raw_suite,
)

SRC = Path(exceptions.__file__).parents[1]
REAL_SIGN_IN = AaClient.__dict__["from_credentials"]  # the fixture replaces it
MARKER = "marker-4711"  # stands for the text of an injected error
INTERRUPTED = 130  # the shell's code for Ctrl+C
OFFLINE = [name for name, action in ACTIONS.items() if not action.notion]
STDIN = {"interactive": "1\n", "profile_add": "o@AdobeOrg\nclient\nsecret\nscope\n"}

# The exit code of each error type. A new type needs a line here, also when it keeps the code of its parent.
EXIT_CODES: dict[type[exceptions.AaAutoSdrError], ExitCode] = {
    exceptions.AaAutoSdrError: ExitCode.GENERIC,
    exceptions.ConfigError: ExitCode.CONFIG,
    exceptions.AuthError: ExitCode.AUTH,
    exceptions.NoCompanyAccessError: ExitCode.AUTH,
    exceptions.NoAccessTokenError: ExitCode.AUTH,
    exceptions.ApiError: ExitCode.API,
    exceptions.ProductCheckFailedError: ExitCode.API,
    exceptions.UnsupportedByApi20: ExitCode.API,
    exceptions.TransientApiError: ExitCode.API,
    exceptions.VrsEndpointShapeError: ExitCode.API,
    exceptions.ReportSuiteNotFoundError: ExitCode.NOT_FOUND,
    exceptions.AmbiguousMatchError: ExitCode.NOT_FOUND,
    exceptions.SnapshotError: ExitCode.SNAPSHOT,
    exceptions.SnapshotResolveError: ExitCode.SNAPSHOT,
    exceptions.SnapshotSchemaError: ExitCode.SNAPSHOT,
    exceptions.SnapshotCorruptError: ExitCode.SNAPSHOT,
    exceptions.OutputError: ExitCode.OUTPUT,
    exceptions.SdrPayloadError: ExitCode.GENERIC,
}
# Exit codes that tell a result and belong to no error type.
RESULT_CODES = {ExitCode.OK, ExitCode.USAGE, ExitCode.WARN, ExitCode.PARTIAL_SUCCESS, ExitCode.QUALITY}

# --profile-test splits this case from a refused sign-in: its first token request already worked.
PROFILE_TEST_CODES = {exceptions.NoAccessTokenError: ExitCode.API}

# Commands whose stdout is a report or progress for a person, so a failed run may leave text on it.
TALKS_ON_STDOUT = {
    "auto_batch": "progress lines and the summary banner, which lists each failure",
    "batch": "progress lines and the summary banner, which lists each failure",
    "generate": "the file list of a report that was written before a later step failed",
    "profile_add": "the prompts",
    "profile_test": "the test report is the result of the command",
    "config_status": "the list of the sources that were looked at",
    "trending_window": "the report, which is empty when exit 13 says that no snapshot was found",
    "prune_snapshots": "the list of the files that were deleted",
}

# Under `--output -` these commands promise one JSON error envelope as the last line on stderr.
ENVELOPE = ("generate", "diff", "compare_with_prev", "render_from")
TO_STDOUT = ("--format", "json", "--output", "-")

# How an error starts on stderr. Log records do not count: a person must see the error itself.
ERROR_LINE = re.compile(
    r"^(\[\d+/\d+\] \S+: FAILED|((auth|api|output|snapshot) )?error\b|warning: |aa_auto_sdr: error:|Error \[|\(no |\{\"error\":|cancelled|aborted)",
    re.MULTILINE,
)

# Text that belongs on stderr, whatever else a command prints on stdout.
NOT_A_PAYLOAD = re.compile(
    r"^\s*(\[\d+/\d+\] \S+: FAILED|(\w+ )?error\b|warning\b|notice\b|traceback\b|usage:|cancelled|aborted)",
    re.IGNORECASE | re.MULTILINE,
)

# What the staging names of the atomic writers look like. No message may show one.
STAGING = re.compile(r"\.[0-9a-f]{16}\.\w+|\.\w{8}\.tmp|\.csv-\w{8}")


def error_types() -> list[type[exceptions.AaAutoSdrError]]:
    """Every public error type. A private one is a detail of its module and has the code of its parent."""
    found: list[type[exceptions.AaAutoSdrError]] = [exceptions.AaAutoSdrError]
    for cls in found:  # grows while it runs
        found.extend(sub for sub in cls.__subclasses__() if sub not in found)
    return [c for c in found if c.__module__.startswith("aa_auto_sdr.") and not c.__name__.startswith("_")]


def make(cls: type[exceptions.AaAutoSdrError], message: str = MARKER) -> exceptions.AaAutoSdrError:
    return cls(message, []) if cls is exceptions.AmbiguousMatchError else cls(message)


def raiser(error: BaseException) -> Callable[..., Any]:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    return fail


def is_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def broken_rules(name: str, result: Result, codes: Iterable[int], *, mentions: Iterable[str] = ()) -> list[str]:
    """The rules of a failed run that `result` breaks."""
    codes = {int(code) for code in codes}
    err = result.err.replace("\\\\", "\\")  # repr() of a Windows path
    bad = []
    if result.escaped is not None:
        bad.append(f"{type(result.escaped).__name__} escaped from main() as a traceback")
    elif result.code not in codes:
        bad.append(f"exit code {result.code}, not {sorted(codes)}")
    if result.code not in (0, INTERRUPTED) and name != "profile_test" and not ERROR_LINE.search(err):
        bad.append("no error line on stderr")
    told = err + result.out if name == "profile_test" else err
    bad += [f"stderr does not mention {text!r}" for text in mentions if text not in told]
    if STAGING.search(result.out + err):
        bad.append("the message names a staging file and not the path of the user")
    if result.code != 0 and name not in TALKS_ON_STDOUT and result.out and not is_json(result.out):
        bad.append(f"text on stdout: {result.out[:80]!r}")
    elif name != "profile_test" and (found := NOT_A_PAYLOAD.search(result.out)):
        bad.append(f"a message on stdout: {result.out[found.start() :][:80]!r}")
    if name in ENVELOPE and result.argv[-2:] == ["--output", "-"]:
        last = (result.err.splitlines() or [""])[-1]
        envelope = json.loads(last)["error"] if last.startswith('{"error":') and is_json(last) else {}
        if envelope.get("code") != result.code:
            bad.append(f"the last line on stderr is not a JSON error envelope with code {result.code}: {last[:80]!r}")
        if result.err.count('{"error":') > 1:
            bad.append("more than one JSON error envelope")
    elif '{"error":{' in result.err:
        bad.append("a JSON error envelope in a run that does not promise one")
    return bad


class Report:
    """Collects the broken rules of many runs, so that one test shows all of them."""

    def __init__(self) -> None:
        self.runs = 0
        self.lines: list[str] = []

    def check(self, what: str, name: str, result: Result, codes: Iterable[int], mentions: Iterable[str] = ()) -> None:
        self.runs += 1
        self.lines += [f"{what}: {rule}" for rule in broken_rules(name, result, codes, mentions=mentions)]

    def finish(self, *, at_least: int) -> None:
        assert self.runs >= at_least, f"only {self.runs} runs: the surface of this test has gone missing"
        assert not self.lines, (
            "A failed command must exit with the code of its error type, print the message on stderr only, name the "
            "path of the user, and never end in a traceback. Catch the error in the command, or raise it as a "
            "typed error from core/exceptions.py.\n" + "\n".join(self.lines)
        )


# --- the tables are complete ---------------------------------------------


def test_every_error_type_has_an_exit_code() -> None:
    assert set(EXIT_CODES) == set(error_types()), "give each error type its exit code in EXIT_CODES"
    assert {cls: cls.exit_code for cls in EXIT_CODES} == EXIT_CODES
    assert set(EXIT_CODES.values()) | RESULT_CODES == set(ExitCode), "classify the new exit code"
    assert not set(EXIT_CODES.values()) & RESULT_CODES


def test_talkative_commands_are_still_talkative(ws: Workspace) -> None:
    """TALKS_ON_STDOUT is a list of exceptions. An entry that is not needed any more hides a new bug."""
    failing: dict[str, Callable[[], Result]] = {
        "auto_batch": lambda: run_with_sdk(ws, "auto_batch", (), SDK_ERRORS[0], ["getMetrics"]),
        "batch": lambda: run_with_sdk(ws, "batch", (), SDK_ERRORS[0], ["getMetrics"]),
        "generate": lambda: ws.action("generate", "--run-summary-json", str(ws.root / "none" / "summary.json")),
        "profile_add": lambda: ws.action("profile_add", stdin="one line"),
        "profile_test": lambda: ws.run(["--profile-test", "missing"]),
        "config_status": lambda: ws.action("config_status", "--config", "none.json"),
        "trending_window": lambda: ws.run(["none", "--trending-window", "1w", "--snapshot-dir", ws.files["store"]]),
        "prune_snapshots": lambda: ws.action("prune_snapshots"),
    }
    assert set(failing) == set(TALKS_ON_STDOUT)
    ws.monkeypatch.setattr(Path, "unlink", raiser(PermissionError(errno.EACCES, "Permission denied")))
    quiet = [name for name, run in failing.items() if (result := run()).code == 0 or not result.out]
    assert not quiet, f"these fail with nothing on stdout now, so take them out of TALKS_ON_STDOUT: {quiet}"


def test_agents_md_names_the_commands_with_an_error_envelope() -> None:
    text = (SRC.parents[1] / "AGENTS.md").read_text(encoding="utf-8")
    line = next(line for line in text.splitlines() if "write one JSON error envelope on one line to **stderr**" in line)
    named = {flag.replace("-", "_") for flag in re.findall(r"`--([\w-]+)`", line)}
    assert named | {"generate"} == set(ENVELOPE)
    assert "single SDR generation" in line


# --- sign-in ---------------------------------------------------------------


def test_every_error_type_at_sign_in(ws: Workspace) -> None:
    report = Report()
    for name in CLIENT_ACTIONS:
        for cls, code in EXIT_CODES.items():
            ws.monkeypatch.setattr(AaClient, "from_credentials", raiser(make(cls)))
            expected = PROFILE_TEST_CODES.get(cls, code) if name == "profile_test" else code
            for extra in ((), TO_STDOUT) if name in ENVELOPE else ((),):
                result = ws.action(name, *extra, stdin=STDIN.get(name, ""))
                report.check(f"{name} {extra} {cls.__name__}", name, result, [expected], [MARKER])
    report.finish(at_least=200)


# --- the fetch functions ------------------------------------------------------


def test_every_fetch_error(ws: Workspace) -> None:
    """An error from any function of api/fetch.py that a command calls."""
    public = [n for n, f in vars(fetch).items() if inspect.isfunction(f) and f.__module__ == fetch.__name__]
    public = [n for n in public if not n.startswith("_")]
    called: set[str] = set()
    for name in public:
        real = getattr(fetch, name)

        def spy(*args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            called.add(_name)
            return _real(*args, **kwargs)

        ws.monkeypatch.setattr(fetch, name, spy)
    report, reached = Report(), set()
    for action in CLIENT_ACTIONS:
        base = TO_STDOUT if action in ENVELOPE else ("--quiet",)
        called.clear()
        assert ws.action(action, *base, stdin=STDIN.get(action, "")).code == 0
        reached |= called
        for function in sorted(called):
            for cls in (exceptions.ApiError, exceptions.ReportSuiteNotFoundError, exceptions.AmbiguousMatchError):
                with ws.monkeypatch.context() as patch:
                    patch.setattr(fetch, function, raiser(make(cls)))
                    result = ws.action(action, *base, stdin=STDIN.get(action, ""))
                what = f"{action} fetch.{function} {cls.__name__}"
                if action == "watch":
                    report.check(
                        what, action, result, [0], [] if '"event":"error"' in result.out else ["an error event"]
                    )
                elif not (
                    result.code == 0 and function == "fetch_report_suites_raw"
                ):  # stats and batch look up one by one then
                    report.check(what, action, result, [EXIT_CODES[cls], ExitCode.API])
    assert reached == set(public)
    report.finish(at_least=150)


# --- the SDK while it signs in ------------------------------------------------


def test_every_sdk_failure_while_signing_in(ws: Workspace) -> None:
    """The three SDK calls of a sign-in, and an error text that repeats the credential."""
    text = f"{MARKER} client_id={CREDENTIALS['CLIENT_ID']} ({CREDENTIALS['SECRET']})"
    errors = [requests.ConnectionError(text), KeyError(text), TypeError("string indices must be integers, not 'str'")]
    ws.monkeypatch.setattr(AaClient, "from_credentials", REAL_SIGN_IN)
    ws.monkeypatch.setattr("aa_auto_sdr.api.client._discover_companies", lambda _login: [{"globalCompanyId": "testco"}])
    report = Report()
    for name in CLIENT_ACTIONS:
        for call in ("configure", "Login", "Analytics"):
            for error in errors:
                with ws.monkeypatch.context() as patch:
                    for other in ("configure", "Login", "Analytics"):
                        patch.setattr(f"aanalytics2.{other}", raiser(error) if other == call else MagicMock())
                    result = ws.action(name, stdin=STDIN.get(name, ""))
                what = f"{name} {call} {type(error).__name__}"
                report.check(what, name, result, [ExitCode.API, ExitCode.AUTH])
                shown = result.out + result.err
                if any(CREDENTIALS[field] in shown for field in ("CLIENT_ID", "SECRET")):
                    report.lines.append(f"{what}: the message shows the credential")
    report.finish(at_least=100)


# --- the SDK handle ----------------------------------------------------------

# A family that may fail while the run goes on: the report marks it as degraded and stderr says so.
DEGRADES = {"getVirtualReportSuites", "getClassificationDatasets"}
SDK_ERRORS = (requests.ConnectionError(MARKER), KeyError(MARKER), TypeError(MARKER))


def run_with_sdk(ws: Workspace, name: str, extra: Iterable[str], effect: Any, methods: Iterable[str]) -> Result:
    """Run the action `name` while each SDK method of `methods` raises or returns `effect`."""
    with ws.monkeypatch.context() as patch:
        for method in methods:
            patch.setattr(getattr(ws.handle, method), "side_effect", effect)
        return ws.action(name, *extra, stdin=STDIN.get(name, ""))


def test_every_sdk_failure(ws: Workspace) -> None:
    """The SDK raises plain exceptions. Each one is an API error, and Ctrl+C is 130."""
    report = Report()
    for name in CLIENT_ACTIONS:
        extra = ("--format", "json") if ACTIONS[name].generates else ()
        ws.handle.reset_mock()
        assert ws.action(name, *extra, stdin=STDIN.get(name, "")).code == 0
        methods = sorted({call[0] for call in ws.handle.method_calls})
        for method in methods:
            for error in SDK_ERRORS:
                result = run_with_sdk(ws, name, extra, error, [method])
                what = f"{name} {method} {type(error).__name__}"
                if name == "watch":  # it reports each failed cycle as an event, and goes on
                    failed = method in DEGRADES or '"event":"error"' in result.out
                    report.check(what, name, result, [0], [] if failed else ["an error event"])
                elif result.code == 0 and method in DEGRADES and name != "list_virtual_reportsuites":
                    report.check(what, name, Result(0, "", result.err), [0], ["fetch failed"])
                else:
                    report.check(what, name, result, [ExitCode.API], [MARKER])
            for parallel in ((), ("--workers", "2")) if name == "batch" else ((),):
                result = run_with_sdk(ws, name, (*extra, *parallel), KeyboardInterrupt(), [method])
                report.check(f"{name} {method} Ctrl+C {parallel}", name, result, [INTERRUPTED], ["cancelled"])
                result = run_with_sdk(ws, name, (*extra, *parallel), SystemExit(7), [method])
                if (result.code, result.escaped) != (7, None):
                    report.lines.append(f"{name} {method} SystemExit(7) {parallel}: exit code {result.code}")
        if methods and name != "watch":  # an org with nothing in it
            result = run_with_sdk(ws, name, extra, lambda *_a, **_k: [], methods)
            report.check(f"{name} with no report suites", name, result, [0, ExitCode.NOT_FOUND])
        if name in ENVELOPE:
            for error, code in ((SDK_ERRORS[0], ExitCode.API), (KeyboardInterrupt(), INTERRUPTED)):
                result = run_with_sdk(ws, name, TO_STDOUT, error, ["getMetrics"])
                report.check(f"{name} --output - {type(error).__name__}", name, result, [code])
        if methods and name != "watch":
            result = run_with_sdk(ws, name, extra, SDK_ERRORS[0], methods)
            report.check(f"{name} with every call failing", name, result, [ExitCode.API], [MARKER])
    report.finish(at_least=200)


@pytest.mark.parametrize(
    ("stop", "flags"),
    [(SystemExit(7), []), (KeyboardInterrupt(), []), (exceptions.ApiError(MARKER), ["--fail-fast"])],
)
def test_a_parallel_batch_stops_at_once(ws: Workspace, stop: BaseException, flags: list[str]) -> None:
    """After an exit, Ctrl+C or a failure under --fail-fast, the suites that wait in the queue do not run."""
    suites = [f"suite{number}" for number in range(8)]
    ws.handle.getReportSuites.side_effect = fake_handle(
        [raw_suite(rsid) for rsid in suites]
    ).getReportSuites.side_effect
    cancelled, started = threading.Event(), []
    real_cancel = Future.cancel

    def cancel(future: Future[Any]) -> bool:
        done = real_cancel(future)
        cancelled.set()
        return done

    def fetch_suite(_client: Any, rsid: str, **_kwargs: Any) -> Any:
        started.append(rsid)
        if rsid == suites[0]:
            raise stop
        cancelled.wait(timeout=2)  # the others are slow, so the queue is still long when the first one fails
        raise exceptions.ApiError(MARKER)

    ws.monkeypatch.setattr(Future, "cancel", cancel)
    ws.monkeypatch.setattr("aa_auto_sdr.pipeline.single.build_sdr", fetch_suite)
    result = ws.run(["--batch", *suites, "--workers", "2", *flags])
    assert result.code != 0
    assert suites[0] in started
    assert len(started) <= 4, f"{len(started)} of 8 suites ran. Cancel the futures that wait: {result}"


# --- the file system ----------------------------------------------------------

# Calls that open, replace or delete a file, and the helpers of this repository that do. Each function in
# src/ with one of them must be reached by a case of test_every_file_failure.
FILE_CALLS = {"open", "read_text", "read_bytes", "write_text", "write_bytes", "unlink", "mkstemp", "mkdtemp"}
FILE_CALLS |= {"listdir", "scandir", "iterdir", "glob", "rglob", "read_json", "write_json", "atomic_write_text"}
FILE_CALLS |= {"atomic_write_path", "atomic_write_built", "load_workbook", "dotenv_values", "ZipFile"}

UNREACHED = {
    "output/notion_registry.py:load_registry": "Notion commands have their own contract test",
    "output/notion_registry.py:save_registry": "Notion commands have their own contract test",
    "output/notion_client_guard.py:_dotenv_settings": "Notion commands have their own contract test",
    "cli/commands/push_to_notion.py:run_push_to_notion": "Notion commands have their own contract test",
    "cli/commands/watch.py:publish": "Notion commands have their own contract test",
    "snapshot/git.py:git_init_snapshot_repo": "test_git_that_does_not_work runs without a git",
    "cli/commands/diff.py:_maybe_append_step_summary": "best effort: the diff goes on without it",
}

# Failures that a run survives, because the file is only a hint for it.
SURVIVES = {
    ("prune_snapshots", "read"): "a damaged snapshot is not the newest full one",
    ("watch", "any"): "each failed cycle is an error event on stdout",
}


def file_functions(root: Path = SRC) -> set[str]:
    """`file.py:function` for each function under `root` with a call from FILE_CALLS."""
    found = set()
    for path in sorted(root.rglob("*.py")):
        module = path.relative_to(root).as_posix()
        stack: list[tuple[ast.AST, str]] = [(ast.parse(path.read_text(encoding="utf-8")), "<module>")]
        while stack:
            node, function = stack.pop()
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                function = node.name
            if isinstance(node, ast.Call):
                called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if called in FILE_CALLS:
                    found.add(f"{module}:{function}")
            stack += [(child, function) for child in ast.iter_child_nodes(node)]
    return found


def not_utf8(content: bytes) -> bytes:
    return b"\xff\xfe" + content


def not_an_object(_content: bytes) -> bytes:
    return b"[1]"


def cut_in_half(content: bytes) -> bytes:
    return content[: len(content) // 2]


def scratched(content: bytes) -> bytes:
    """A few wrong bytes near the start of a text, or inside the last packed part of a workbook."""
    at = content.rfind(b"PK\x03\x04") + 60
    return content[:at] + bytes(255 - byte for byte in content[at : at + 8]) + content[at + 8 :]


DAMAGE = (not_utf8, not_an_object, cut_in_half, scratched)


class Disk:
    """Records each file operation of a run, and makes the one named in `broken` fail like a real disk does."""

    _OS: ClassVar[dict[str, str]] = {
        "open": "write",
        "replace": "write",
        "mkdir": "write",
        "scandir": "list",
        "listdir": "list",
        "unlink": "delete",
    }

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        self.folder = os.path.realpath(folder)
        self.damaged = os.path.join(self.folder, "damaged")
        self.seen: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {}  # (operation, key) -> path, callers
        self.no_encoding: set[str] = set()
        self.damage: Callable[[bytes], bytes] | None = None  # makes a broken read return this content
        self.functions: set[str] = set()
        self.broken: tuple[str, str] | None = None
        real_open = builtins.open

        def fake_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            if not isinstance(file, int):
                encoding = kwargs.get("encoding", args[1] if len(args) > 1 else None)
                if "b" not in mode and encoding in (None, "locale") and (callers := self.callers(ours=True)):
                    self.no_encoding.add(callers[0])
                if self._touch("write" if set(mode) & set("wax+") else "read", "open", file) and self.damage:
                    with real_open(file, "rb") as source, real_open(self.damaged, "wb") as copy:
                        copy.write(self.damage(source.read()))
                    file = self.damaged
            return real_open(file, mode, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", fake_open)
        monkeypatch.setattr(io, "open", fake_open)
        for name, operation in self._OS.items():
            monkeypatch.setattr(os, name, self._watched(name, operation, getattr(os, name)))

    def _watched(self, name: str, operation: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            creates = name != "open" or args[0] & os.O_CREAT
            # shutil.rmtree lists a staging folder by number, and on Windows by name. That clean-up may fail.
            if isinstance(path, int) or (name == "scandir" and STAGING.search(os.path.basename(os.fspath(path)))):
                return real(path, *args, **kwargs)
            if creates and not (name == "mkdir" and os.path.isdir(path)):
                self._touch(operation, "create" if name == "open" else name, path)
            return real(path, *args, **kwargs)

        return call

    @staticmethod
    def key(path: str) -> str:
        """`path` without the parts that differ between two runs."""
        return re.sub(r"\d{4}-\d\d-\d\dT[\d.+:-]+|\d{8}T\d{6}|(?<=out)\d+|" + STAGING.pattern, "*", path)

    @staticmethod
    def callers(*, ours: bool = False) -> tuple[str, ...]:
        """`file.py:function` of each frame of src/ on the stack, the innermost first.

        With `ours`, nothing for a file that a dependency opens, e.g. openpyxl."""
        found, frame = [], sys._getframe(2)
        while frame is not None:
            if frame.f_code.co_filename.startswith(str(SRC)):
                found.append(f"{Path(frame.f_code.co_filename).relative_to(SRC).as_posix()}:{frame.f_code.co_name}")
            elif ours and not found and "site-packages" in frame.f_code.co_filename:
                return ()
            frame = frame.f_back  # type: ignore[assignment]
        return tuple(found)

    def _touch(self, operation: str, call: str, path: Any) -> bool:
        """Record the operation. True, or an OSError, when it is the one in `broken`."""
        path = os.path.abspath(os.fspath(path))
        if not os.path.realpath(path).startswith(self.folder) or f"{os.sep}logs" in path:
            return False
        callers = self.callers()
        self.functions.update(callers)
        where = (f"{operation} {call}", self.key(path))
        self.seen.setdefault(where, (path, callers))
        if self.broken != where:
            return False
        if not self.damage:
            number = errno.ENOSPC if operation == "write" else errno.EACCES
            raise OSError(number, os.strerror(number), path)
        return True


def files_in(folder: Path) -> list[str]:
    return sorted(os.path.join(at, name) for at, _folders, names in os.walk(folder) for name in names)


def shown_name(path: str) -> str:
    """The name in `path` that the user knows: not a staging name, and not a time of capture."""
    parts = Path(path).parts
    last = next((part for part in parts if STAGING.search(part)), parts[-1])
    name = STAGING.sub("", last).lstrip(".")
    return Disk.key(name).split("*")[0] or Path(path).parent.name


def file_cases(ws: Workspace, folder: Path) -> list[tuple[str, tuple[str, ...]]]:
    """An action with the flags that make it read or write one more kind of file. `{out}` is a new folder."""
    from tests.output.writers.conftest import _build_template

    template, policy = _build_template(folder / "template.xlsx"), folder / "policy.json"
    policy.write_text('{"fail_on_quality": "HIGH"}', encoding="utf-8")
    ws.files["template"], ws.files["policy"] = str(template), str(policy)
    formats = sorted(registry._CONCRETE - {"notion", "excel-template"})
    dated = ("--snapshot", "--snapshot-dir", "{out}/snapshots", "--run-summary-json", "{out}/summary.json")
    return [
        *((name, ()) for name in OFFLINE if not ACTIONS[name].generates),
        *(("generate", ("--format", fmt, "--output-dir", "{out}")) for fmt in formats),
        *(("render_from", ("--format", fmt, "--output-dir", "{out}")) for fmt in ("json", "excel")),
        ("generate", ("--template", str(template), "--output-dir", "{out}")),
        ("generate", ("--quality-policy", str(policy), "--format", "json", "--output-dir", "{out}")),
        *(
            (name, (*dated, "--format", "json", "--quality-report", kind, "--output-dir", "{out}"))
            for name, kind in (("generate", "json"), ("generate", "csv"), ("batch", "json"))
        ),
        ("generate", (*dated, *TO_STDOUT)),
        ("validate_config", ("--config", ws.files["creds"])),
        *((name, TO_STDOUT) for name in ("diff", "render_from", "compare_with_prev")),
        *(
            (name, ("--format", fmt, "--output", "{out}/list"))
            for name in OFFLINE
            if not ACTIONS[name].generates
            for fmt in ("json", "csv")
        ),
    ]


def expected_code(operation: str, path: str, ws: Workspace) -> set[ExitCode]:
    """The exit code for a file that fails, from what the file is."""
    if operation == "write":
        return {ExitCode.OUTPUT}
    if path == ws.files["template"]:
        return {ExitCode.USAGE, ExitCode.OUTPUT}
    if f"{os.sep}snapshots" in path or path == ws.files["sdr"]:
        return {ExitCode.SNAPSHOT}
    return {ExitCode.OUTPUT} if operation == "delete" else {ExitCode.CONFIG}


def test_every_file_failure(ws: Workspace, tmp_path: Path) -> None:
    """Each file that a command touches is made unreadable, undeletable, or lands on a full disk."""
    shutil.copytree(ws.home, tmp_path / "saved_home")
    saved_home = files_in(ws.home)
    report, disk, count = Report(), Disk(ws.monkeypatch, tmp_path), 0
    survived, done = set(), set()

    def run(name: str, extra: tuple[str, ...]) -> Result:
        nonlocal count
        count += 1
        broken, disk.broken = disk.broken, None
        if files_in(ws.home) != saved_home:  # the last command deleted a snapshot or added a file
            shutil.rmtree(ws.home)
            shutil.copytree(tmp_path / "saved_home", ws.home)
        disk.seen, disk.broken = {}, broken
        return ws.action(
            name, *(t.replace("{out}", str(ws.root / f"out{count}")) for t in extra), stdin=STDIN.get(name, "")
        )

    def sweep(name: str, extra: tuple[str, ...]) -> None:
        first = run(name, extra)
        if first.code != 0:
            assert extra[-1].endswith("/list"), first  # the action has no --output, or not this format
            return
        for where, (path, callers) in list(disk.seen.items()):
            operation = where[0].split()[0]
            if (name, extra[-1:] == ("-",), where[0], callers) in done:
                continue  # one file of several that the same loop writes
            done.add((name, extra[-1:] == ("-",), where[0], callers))
            disk.broken = where
            result = run(name, extra)
            survivor = next((key for key in ((name, operation), (name, "any")) if key in SURVIVES), None)
            if survivor:
                survived.add(survivor)
                told = name != "watch" or '"event":"error"' in result.out
                report.check(
                    f"{name} {where}", name, Result(result.code, "", "", result.escaped), [0], [] if told else ["it"]
                )
                continue
            codes = expected_code(operation, path, ws) | ({ExitCode.PARTIAL_SUCCESS} if "batch" in name else set())
            report.check(f"{name} {' '.join(extra[:4])} {where}", name, result, codes, [shown_name(path)])
            for damage in DAMAGE if operation == "read" else ():
                disk.damage = damage
                disk.broken = where
                result = run(name, extra)
                disk.damage = None
                if result.code != 0 or result.escaped:  # a run may not need the damaged part
                    known = codes | {ExitCode.GENERIC if path == ws.files["sdr"] else ExitCode.CONFIG}
                    report.check(f"{name} {' '.join(extra[:4])} {where} {damage.__name__}", name, result, known)
        disk.broken = None

    for name, extra in file_cases(ws, tmp_path):
        sweep(name, extra)
    for variable in CREDENTIALS:
        ws.monkeypatch.delenv(variable)
    fields = "".join(f"{name}={value}\n" for name, value in CREDENTIALS.items())
    for file, text in (("config.json", Path(ws.files["creds"]).read_text(encoding="utf-8")), (".env", fields)):
        (ws.root / file).write_text(text, encoding="utf-8")
        sweep("validate_config", ())
        (ws.root / file).unlink()
    report.finish(at_least=80)
    assert not disk.no_encoding, (
        f"Open text files with encoding='utf-8'. Without it Windows uses an old code page: {sorted(disk.no_encoding)}"
    )
    assert survived == set(SURVIVES)
    missing = file_functions() - disk.functions
    assert missing == set(UNREACHED), (
        "A function in src/ works with a file and no case of file_cases() reaches it. Add a case with the flag that "
        f"reaches it: {sorted(missing - set(UNREACHED))}. No longer needed in UNREACHED: {sorted(set(UNREACHED) - missing)}"
    )


def test_no_log_file(ws: Workspace) -> None:
    """The log is a help. A run goes on without it when the folder cannot be made, or the file cannot be opened."""
    real_open, bad = open, []

    def locked(file: Any, *args: Any, **kwargs: Any) -> Any:
        if f"{os.sep}logs{os.sep}" in str(file):
            raise PermissionError(errno.EACCES, "Permission denied", file)
        return real_open(file, *args, **kwargs)

    logging.shutdown()  # Windows does not delete an open file
    shutil.rmtree(ws.root / "logs", ignore_errors=True)
    (ws.root / "logs").write_text("a file with the name of the folder", encoding="utf-8")
    bad += [str(result) for result in (ws.action(n, stdin=STDIN.get(n, "")) for n in OFFLINE) if result.code != 0]
    (ws.root / "logs").unlink()
    ws.monkeypatch.setattr(builtins, "open", locked)
    result = ws.action("generate")
    assert "Cannot open log file" in result.err, result
    bad += [str(result)] if result.code != 0 else []
    assert not bad, "A command must do its work when its log file cannot be opened.\n" + "\n".join(bad)


def test_odd_names_in_the_snapshot_folder(ws: Workspace) -> None:
    """A stray file is not a snapshot. It never stops a command that lists the folder."""
    for name in ("notes.json", "2026-13-45T99-99-99+00-00.json", "2026-01-02T03-04-05+99-99.json", "._2026.json"):
        (Path(ws.files["store"]) / RSID / name).write_text("{}", encoding="utf-8")
    commands = [ws.argv(n) for n in OFFLINE if "{store}" in ACTIONS[n].argv or n in ("watch", "compare_with_prev")]
    commands += [["--diff", f"{RSID}@previous", f"{RSID}@latest", "--snapshot-dir", ws.files["store"]]]
    commands += [["--prune-snapshots", "--keep-since", "1d", "--yes", "--snapshot-dir", ws.files["store"]]]
    results = [ws.run(argv) for argv in commands]
    assert len(results) >= 6
    for result in results:
        assert not broken_rules("", result, {0, ExitCode.SNAPSHOT}), result


def test_git_that_does_not_work(ws: Workspace) -> None:
    """No git on this machine, and a git that returns a damaged file."""
    report = Report()
    commit = ("--snapshot", "--git-commit", "--snapshot-dir", "repo", "--format", "json")
    token = f"git:HEAD:{RSID}.json"
    with ws.monkeypatch.context() as patch:
        patch.setattr("subprocess.run", raiser(FileNotFoundError(errno.ENOENT, "No such file", "git")))
        for name, extra in (("generate", ()), ("generate", TO_STDOUT[2:]), ("batch", ())):
            result = ws.action(name, *commit, *extra)
            report.check(f"{name} {extra}", name, result, [ExitCode.SNAPSHOT, ExitCode.PARTIAL_SUCCESS])
        for argv in (["--diff", token, token], ["--render-from", token]):
            report.check(argv[0], "", ws.run(argv), [ExitCode.SNAPSHOT])
    for damage in DAMAGE:
        shown = subprocess.CompletedProcess([], 0, damage(Path(ws.files["snap_new"]).read_bytes()), b"")
        with ws.monkeypatch.context() as patch:
            patch.setattr("subprocess.run", lambda *_a, _shown=shown, **_k: _shown)
            result = ws.run(["--diff", token, token])
        report.check(f"--diff {damage.__name__}", "", result, [ExitCode.SNAPSHOT])
    report.finish(at_least=9)


def test_a_name_that_is_not_valid_text(ws: Workspace) -> None:
    """Half of a surrogate pair in a name cannot be written as UTF-8. That suite fails, not the program."""
    suite = raw_suite()
    suite["report_suite"]["name"] = "broken \ud800 name"
    for row in suite["metrics"]:
        row["description"] = "broken \ud800 text"
    broken = fake_handle([suite, raw_suite(RSID_2)])
    for method in ("getReportSuites", "getMetrics"):
        getattr(ws.handle, method).side_effect = getattr(broken, method).side_effect
    report = Report()
    codes = [0, ExitCode.OUTPUT, ExitCode.PARTIAL_SUCCESS]
    for name in CLIENT_ACTIONS:
        for fmt in (
            sorted(registry._CONCRETE - {"notion", "excel-template"}) if ACTIONS[name].generates else ("json", "csv")
        ):
            result = ws.action(name, "--format", fmt, "--snapshot-dir", "store", stdin=STDIN.get(name, ""))
            if result.code != 2:
                report.check(f"{name} --format {fmt}", name, result, codes)
    report.finish(at_least=30)


# --- the keyboard ----------------------------------------------------------------


class Terminal(io.StringIO):
    """A standard stream that says it is a terminal."""

    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("key", "codes"),
    [
        (KeyboardInterrupt, {INTERRUPTED}),
        (EOFError, {ExitCode.CONFIG, ExitCode.USAGE, INTERRUPTED}),
        ("n", {ExitCode.OK, ExitCode.USAGE}),
    ],
)
def test_ctrl_c_ctrl_d_and_no_at_every_prompt(ws: Workspace, key: Any, codes: set[int]) -> None:
    report, prompts = Report(), []

    def ask(prompt: str = "") -> str:
        prompts.append(prompt)
        if key == "n":
            print(file=sys.stderr)  # the terminal shows the Enter key
            return "n"
        raise key

    ws.monkeypatch.setattr(builtins, "input", ask)
    ws.monkeypatch.setattr("getpass.getpass", ask)
    for name in OFFLINE:
        prompts.clear()
        result = ws.run([token for token in ws.argv(name) if token != "--yes"], stdin=Terminal())
        if prompts:
            report.check(f"{name} {key}", name, result, codes)
            if prompts != [""] and name != "profile_add":  # it prints nothing but prompts
                report.lines.append(f"{name}: input() writes its prompt {prompts[0]!r} to stdout; print it to stderr")
    report.finish(at_least=3)


# --- wrong values ------------------------------------------------------------------


def test_a_wrong_value_for_every_action(ws: Workspace) -> None:
    """The value of each action replaced by one that cannot be right."""
    report = Report()
    for name in OFFLINE:
        argv = ws.argv(name)
        for index, token in enumerate(argv):
            if token.startswith("--"):
                continue
            result = ws.run([*argv[:index], "no such/value", *argv[index + 1 :]], stdin=STDIN.get(name, ""))
            if result.code != 0:
                report.check(f"{name} {token}", name, result, set(ExitCode) - {ExitCode.GENERIC})
    report.finish(at_least=20)


# --- secrets -----------------------------------------------------------------------


def test_no_error_shows_the_credential(ws: Workspace) -> None:
    """An error text of the SDK can repeat the request, with the credential in it."""
    secret, client_id = CREDENTIALS["SECRET"], CREDENTIALS["CLIENT_ID"]
    token = "eyJhbGciOi.made-up/token+value"
    text = (
        f"{MARKER} POST client_id={client_id}&client_secret={quote(secret, safe='')} {{'client_secret': '{secret}'}} "
        f"({secret}, {client_id}) Bearer {token} access_token={token}"
    )
    runs = {secret[i : i + 6] for i in range(len(secret) - 5)} | {
        quote(secret, safe=""),
        client_id,
        token[:10],
        token[-10:],
    }
    methods = [name for name, method in vars(ws.handle).get("_mock_children", {}).items() if method.side_effect]
    leaks, checked = [], 0
    for name in CLIENT_ACTIONS:
        generates = ("--run-summary-json", "summary.json") if ACTIONS[name].generates else ()
        for style in ("text", "json"):
            for error in (exceptions.AuthError(text), exceptions.ApiError(text), requests.ConnectionError(text)):
                with ws.monkeypatch.context() as patch:
                    if isinstance(error, exceptions.AaAutoSdrError):
                        patch.setattr(AaClient, "from_credentials", raiser(error))
                    for method in methods:
                        patch.setattr(getattr(ws.handle, method), "side_effect", error)
                    result = ws.action(
                        name, "--log-level", "DEBUG", "--log-format", style, *generates, stdin=STDIN.get(name, "")
                    )
                logging.shutdown()
                files = {p.name: p.read_text(encoding="utf-8") for p in ws.root.rglob("*") if p.is_file()}
                assert any(file.endswith(".log") for file in files)
                assert MARKER in result.out + result.err + "".join(files.values()), result
                checked += 1
                for where, shown in {"stdout": result.out, "stderr": result.err + result.traceback, **files}.items():
                    leaks += [f"{name} {type(error).__name__}: {run!r} in {where}" for run in runs if run in shown]
                shutil.rmtree(ws.root / "logs")
    assert checked >= 60
    assert not leaks, (
        "A credential is shown. Print an error with str() of a typed error or through redact_text().\n"
        + "\n".join(sorted(set(leaks))[:40])
    )


def test_no_command_shows_the_credential(ws: Workspace) -> None:
    """A client ID is masked at every length, and the secret is never shown."""
    leaks = []
    for client_id in ("cid-51", "cid-5123", "cid-51234567890"):
        ws.monkeypatch.setenv("CLIENT_ID", client_id)
        for path in (Path(ws.files["creds"]), ws.home / ".aa" / "orgs" / "prod" / "config.json"):
            saved = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps(saved | {"client_id": client_id}), encoding="utf-8")
        for name in OFFLINE:
            result = ws.action(name, "--log-level", "DEBUG", stdin=STDIN.get(name, ""))
            logging.shutdown()
            logs = "".join(p.read_text(encoding="utf-8") for p in (ws.root / "logs").glob("*"))
            shown = result.out + result.err + logs
            leaks += [f"{name}: the client ID {client_id}"] if client_id in shown else []
            leaks += [f"{name}: the secret"] if CREDENTIALS["SECRET"][:6] in shown else []
            shutil.rmtree(ws.root / "logs")
    assert not leaks, "Show a client ID with mask_client_id() and never show a secret.\n" + "\n".join(leaks)


# --- the checks themselves ----------------------------------------------------------


@pytest.mark.parametrize(
    "result",
    [
        Result(1, "", "error: bad", escaped=OSError("bad")),
        Result(1, "", "error: bad"),
        Result(15, "", ""),
        Result(15, "", "2026-01-01 - ERROR - only a log record"),
        Result(15, "half a report", "error: bad"),
        Result(15, "", "error: no space left: 'out/.demo.0123456789abcdef.json'"),
        Result(15, "", '{"error":{"code":15}}'),
    ],
)
def test_the_rules_find_a_planted_violation(result: Result) -> None:
    assert broken_rules("", result, [15])
    assert not broken_rules("", Result(15, "", "error: no space left: 'out/demo.json'"), [15])


def test_the_envelope_rule_finds_a_planted_violation() -> None:
    argv = ["--diff", "a", "b", *TO_STDOUT]
    good = '{"error":{"code":16,"type":"SnapshotError","message":"m"}}\n'
    assert not broken_rules("diff", Result(16, "", good, argv=argv), [16])
    for err in ("error: m\n", good + "one more line\n", good.replace("16", "15"), good + good):
        assert broken_rules("diff", Result(16, "", err, argv=argv), [16]), err


def test_a_new_file_function_is_found(tmp_path: Path) -> None:
    (tmp_path / "new.py").write_text(
        "def save(p):\n    p.write_text('x')\n\ndef no(p):\n    p.name\n", encoding="utf-8"
    )
    assert file_functions(tmp_path) == {"new.py:save"}
