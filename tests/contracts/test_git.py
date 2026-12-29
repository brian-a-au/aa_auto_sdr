"""What the tool does with git: a call that fails changes nothing more, and only files of the tool are committed.

The first law runs on a stand-in for git, and breaks each call of each run in turn. The second
one runs the real git on folders that also hold work of the user."""

from __future__ import annotations

import errno
import itertools
import json
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aa_auto_sdr.core.exit_codes import ExitCode
from tests.contracts._harness import (
    ACTIONS,
    RSID,
    RSID_2,
    Action,
    Result,
    Workspace,
    fake_handle,
    raw_suite,
    watch_cycles,
)

_REAL_RUN = subprocess.run
_STORE = ("--snapshot-dir", "{repo}", "--git-commit")
# Every command that writes with git.
WRITERS: dict[str, Action] = {
    **{n: Action((*a.argv, *_STORE)) for n, a in ACTIONS.items() if a.generates or n == "watch"},
    "generate --output -": Action((RSID, "--format", "json", "--output", "-", *_STORE)),
}
ONE_SUITE = {name: action for name, action in WRITERS.items() if name != "auto_batch"} | {
    "batch": Action(("--batch", RSID, *_STORE)),
}
_TOKEN = f"git:HEAD:{RSID}.json"
READERS = {
    "diff": Action(("--diff", _TOKEN, _TOKEN)),
    "render_from": Action(("--render-from", _TOKEN)),
}


def change_suites(ws: Workspace, without: int = 1) -> None:
    """Adobe now gives fewer metrics, so the next capture differs."""
    suites = [raw_suite(RSID), raw_suite(RSID_2)]
    for suite in suites:
        del suite["metrics"][:without]
    ws.handle.getMetrics.side_effect = fake_handle(suites).getMetrics.side_effect


# --- A git call that fails -------------------------------------------------------

READS = {"rev-parse", "diff", "ls-files", "remote", "show"}  # every other command changes the repository
Answer = tuple[int, str, str]


class StandInGit:
    """Answers as git does. `broken` is the number of the call that fails, in the way of `fault`."""

    def __init__(self, folder: Path, *, exists: bool, upstream: bool, shown: bytes = b"") -> None:
        self.folder, self.upstream, self.shown = folder, upstream, shown
        self.pushes = not upstream  # with an upstream, the server refuses the push
        self.calls: list[list[str]] = []
        self.broken: int | None = None
        self.fault: Callable[..., Answer | None] = lambda *_a: None
        self.happened = False
        self.first: list[list[str]] = []
        self.later: list[list[str]] = []
        folder.mkdir(parents=True)
        if exists:
            (folder / ".git").mkdir()

    def __call__(self, argv: list[str], *, timeout: float | None = None, text: bool = False, **_kw: Any) -> Any:
        args = argv[1:]
        self.calls.append(args)
        answer = None
        if len(self.calls) - 1 == self.broken:
            self.happened = True
            answer = self.fault(self, args, timeout)
            self.happened = answer is not None
        code, out, err = answer or self.answer(args)
        if text:
            return subprocess.CompletedProcess(argv, code, out, err)
        return subprocess.CompletedProcess(argv, code, out.encode() or self.shown, err.encode())

    def is_repository(self) -> bool:
        return (self.folder / ".git").is_dir()

    def answer(self, args: list[str]) -> Answer:
        match args:
            case ["rev-parse", "--show-toplevel"]:
                if self.is_repository():
                    return 0, f"{self.folder}\n", ""
                return 128, "", "fatal: not a git repository (or any of the parent directories): .git"
            case ["rev-parse", *_, "@{upstream}"]:
                return (0, "origin/main\n", "") if self.upstream else (128, "", "fatal: no upstream configured for ...")
            case ["rev-parse", "HEAD"]:
                return 0, "abc123\n", ""
            case ["init", *_]:
                (self.folder / ".git").mkdir()
            case ["diff", *_]:
                return 1, "", ""
            case ["push"] if not (self.upstream and self.pushes):
                return 1, "", "error: failed to push some refs"
            case ["push", "-u", *_]:
                self.upstream = True
            case [("config" | "add" | "commit" | "push" | "remote" | "ls-files" | "show"), *_]:
                pass
            case _:
                raise AssertionError(f"StandInGit has no answer for {args}: add a case")
        return 0, "", ""


def _timeout(_git: StandInGit, args: list[str], timeout: float | None) -> None:
    if timeout is not None:
        raise subprocess.TimeoutExpired(["git", *args], timeout)


def _os_error(_git: StandInGit, _args: list[str], _timeout: float | None) -> None:
    raise PermissionError(errno.EACCES, "Permission denied", "git")


def _killed(_git: StandInGit, _args: list[str], _timeout: float | None) -> Answer:
    return -9, "", ""


def _damaged(git: StandInGit, _args: list[str], _timeout: float | None) -> Answer | None:
    """What git says when HEAD is damaged. In a folder without a `.git` it is the normal answer."""
    return (
        (128, "", "fatal: not a git repository (or any of the parent directories): .git")
        if git.is_repository()
        else None
    )


FAULTS = [_timeout, _os_error, _killed, _damaged]
# The state of the snapshot folder, and the options of the run.
STATES: dict[str, tuple[dict[str, bool], tuple[str, ...]]] = {
    "a new folder": ({"exists": False, "upstream": False}, ()),
    "a first push": ({"exists": True, "upstream": False}, ("--git-push",)),
    "a refused push": ({"exists": True, "upstream": True}, ("--git-push",)),
}


def later_writes(calls: list[list[str]], broken: int) -> list[str]:
    """The calls after the broken one that change the repository."""
    if calls[broken] == ["push"]:  # the first push of a branch fails, and is repeated with its name
        calls = [c for c in calls if c != ["push", "-u", "origin", "HEAD"]]
    return [" ".join(c) for c in calls[broken + 1 :] if c[0] not in READS]


def untyped(result: Result) -> list[str]:
    found = [f"{type(result.escaped).__name__} escapes"] if result.escaped is not None else []
    if "Traceback" in result.err:
        found.append("a traceback on stderr")
    return found if result.code in set(ExitCode) else [*found, f"exit code {result.code}"]


class GitRuns:
    """Runs one command on a new stand-in each time."""

    def __init__(self, ws: Workspace) -> None:
        self.ws, self.count = ws, 0

    def __call__(
        self, name: str, state: str, broken: int | None = None, fault: Any = None
    ) -> tuple[Result, StandInGit]:
        """For watch, `git.calls` holds the calls of the first cycle, and `git.later` those of the second."""
        self.count += 1
        known, options = STATES[state]
        git = StandInGit(self.ws.root / f"repo{self.count}", **known)
        git.broken, git.fault = broken, fault
        self.ws.files["repo"] = str(git.folder)

        def next_cycle() -> None:
            git.calls, git.first, git.broken = [], git.calls, None
            change_suites(self.ws)

        change_suites(self.ws, 0)
        watch_cycles(self.ws, next_cycle)
        with self.ws.monkeypatch.context() as patch:
            patch.setattr(subprocess, "run", git)
            result = self.ws.run(self.ws.argv(ONE_SUITE[name], *options))
        if git.first:
            git.calls, git.later = git.first, git.calls
        return result, git


def after_the_fault(name: str, result: Result, git: StandInGit, broken: int) -> list[str]:
    """What the run does wrong after its call number `broken` failed."""
    found = [f"then runs git {write}" for write in later_writes(git.calls, broken)]
    if name == "watch":
        events = [json.loads(line) for line in result.out.splitlines()]
        if not any(call[0] == "commit" for call in git.later) or {e["cycle"] for e in events} != {0, 1}:
            found.append("the next cycle does not commit")
        told = "".join(e["error_type"] for e in events if e["event"] == "error" and e["cycle"] == 0)
    else:
        told = result.err if result.code else ""
    if "git" not in told.lower() and git.calls[broken] != ["push"]:
        found.append(f"exit code {result.code}, and no error names git")
    return found


def test_after_a_failed_call_git_changes_nothing_more(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each command, with each of its git calls broken in turn. Over the commands, each call breaks in each way."""
    monkeypatch.setattr("aa_auto_sdr.core.logging.RotatingFileHandler", lambda *_a, **_k: logging.NullHandler())
    run, problems, broken = GitRuns(ws), [], set()
    assert len(ONE_SUITE) >= len(FAULTS)
    for state in STATES:
        for shift, name in enumerate(ONE_SUITE):
            result, git = run(name, state)
            assert not untyped(result), result
            for number, call in enumerate(git.calls):
                fault = FAULTS[(number + shift) % len(FAULTS)]
                result, git = run(name, state, number, fault)
                found = untyped(result)
                if git.happened:
                    broken.add((state, number, fault))
                    found += after_the_fault(name, result, git, number)
                problems += [f"{name}, {state}, {fault.__name__} at git {' '.join(call)}: {f}" for f in found]
    assert len(broken) > 80
    assert not problems, "\n".join(
        ["A git call can time out, fail to start or say nothing. Return a GitOpResult, and stop there:", *problems[:30]]
    )


def test_a_snapshot_that_git_cannot_show_is_a_typed_exit(ws: Workspace) -> None:
    problems = []
    for name, action in READERS.items():
        shown = Path(ws.files["snap_new"]).read_bytes()
        for number, fault in [(n, f) for n in range(name.count("diff") + 1) for f in FAULTS]:
            git = StandInGit(ws.root / f"{name}{number}{fault.__name__}", exists=True, upstream=False, shown=shown)
            git.broken, git.fault = number, fault
            with ws.monkeypatch.context() as patch:
                patch.setattr(subprocess, "run", git)
                result = ws.run([*action.argv])
            assert result.code != 2, result
            code = ExitCode.SNAPSHOT if git.happened else 0
            found = [*untyped(result), *later_writes(git.calls, number)]
            if result.code != code or (code and "error: git" not in result.err):
                found.append(f"exit code {result.code}, and stderr {result.err!r}")
            problems += [f"{name}, {fault.__name__} at call {number}: {f}" for f in found]
    assert not problems, "\n".join(["Catch the errors of git in git_show():", *problems])


def test_git_reads_no_text_of_the_user_as_an_option(ws: Workspace) -> None:
    """`git:--output=x:a.json` would make git write a file."""
    problems, texts = [], ("--output=x", "-p")
    for name, text, part in itertools.product(READERS, texts, ("ref", "path")):
        token = f"git:{text}:a.json" if part == "ref" else f"git:HEAD:{text}"
        git = StandInGit(ws.root / f"{name}{text}{part}", exists=True, upstream=False, shown=b"{}")
        argv = [token if t == _TOKEN else t for t in READERS[name].argv]
        with ws.monkeypatch.context() as patch:
            patch.setattr(subprocess, "run", git)
            result = ws.run(argv)
        assert result.code == ExitCode.SNAPSHOT, result
        for call in git.calls:
            options = call[: call.index("--")] if "--" in call else call
            problems += [f"{token}: git {' '.join(call)}" for a in options if a.startswith(text)]
    assert not problems, "\n".join(["Refuse the text, or put it behind `--`:", *problems])


def test_the_check_reports_a_planted_write() -> None:
    probe, add, push, first = ["rev-parse", "HEAD"], ["add", "."], ["push"], ["push", "-u", "origin", "HEAD"]
    assert later_writes([probe, probe, ["diff"]], 0) == []
    assert later_writes([probe, ["init"], add, probe], 0) == ["init", "add ."]
    assert later_writes([probe, ["init"], probe], 1) == []
    assert later_writes([push, probe, first], 0) == []
    assert later_writes([push, probe, first], 1) == ["push -u origin HEAD"]


# --- The files of the user --------------------------------------------------------


@pytest.fixture
def git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., str]:
    """The real git, without the configuration and the repositories of this machine."""
    for variable in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(variable)
    config = tmp_path / "gitconfig"
    config.write_text(
        "[user]\nname = Test\nemail = test@example.invalid\n[core]\nautocrlf = false\n[gc]\nauto = 0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

    def run(folder: Path, *args: str) -> str:
        done = _REAL_RUN(["git", *args], cwd=folder, check=True, capture_output=True, encoding="utf-8")
        return done.stdout

    return run


def write(folder: Path, **files: str) -> None:
    for name, text in files.items():
        path = folder / name.replace("__", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def work_of_the_user(git: Callable[..., str], folder: Path) -> None:
    """A repository with a change of every kind that `git status` knows."""
    git(folder, "init", "-q", "--initial-branch=main")
    committed = ("staged", "unstaged", "both", "staged_delete", "unstaged_delete", "old_name", "README.md")
    write(folder, **dict.fromkeys(committed, "first\n" * 9))
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "work of the user")
    write(folder, staged="second", both="second", new="new", **{f"{RSID}.old__new": "new", "other__new": "new"})
    git(folder, "rm", "-q", "staged_delete")
    git(folder, "mv", "old_name", "new_name")
    git(folder, "add", "-A")
    write(folder, unstaged="second", both="third", untracked="new", other__untracked="new")
    (folder / "unstaged_delete").unlink()


def in_a_repository(git: Callable[..., str], folder: Path) -> Path:
    work_of_the_user(git, folder)
    return folder


def in_a_folder_of_a_repository(git: Callable[..., str], folder: Path) -> Path:
    work_of_the_user(git, folder)
    write(folder / "store", notes="mine")
    return folder / "store"


def in_a_folder_with_files(_git: Callable[..., str], folder: Path) -> Path:
    write(folder, **{"README.md": "the notes of the user", "notes.txt": "mine", "other__notes": "mine"})
    return folder


def in_a_new_folder(_git: Callable[..., str], folder: Path) -> Path:
    return folder / "store"


PLACES = [in_a_repository, in_a_folder_of_a_repository, in_a_folder_with_files, in_a_new_folder]


def files_of_the_user(git: Callable[..., str], folder: Path, store: Path) -> dict[str, Any]:
    """Every file outside the folders of the two suites, and what git says about it."""
    seen: dict[str, Any] = {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and ".git" not in path.parts and path.parent.name not in (RSID, RSID_2)
    }
    if (folder / ".git").is_dir():
        inside = "" if store == folder else f"{store.name}/"
        outside = [f":(exclude){inside}{suite}" for suite in (RSID, RSID_2)] + ([":(exclude)store"] if inside else [])
        seen["git status"] = git(folder, "status", "--porcelain", "-uall", "--", ".", *outside)
        if inside:  # the tool has a repository of its own there
            seen["commits"] = git(folder, "rev-list", "--all")
    return seen


def commits(git: Callable[..., str], store: Path) -> dict[str, tuple[str, list[str]]]:
    """The subject and the files of each commit."""
    if not (store / ".git").is_dir():
        return {}
    text = git(store, "log", "--all", "--root", "--no-renames", "--name-only", "--format=%x00%H %s")
    lines = [entry.strip().splitlines() for entry in text.split("\0")[1:]]
    return {first.partition(" ")[0]: (first.partition(" ")[2], [f for f in files if f]) for first, *files in lines}


def commit_problems(new: list[tuple[str, list[str]]], known: set[str]) -> list[str]:
    """A commit holds files of the suite in its subject, or files that the tool made for the repository itself."""
    problems = []
    for subject, files in new:
        suite = next((s for s in (RSID, RSID_2) if f" {s} " in subject), None)
        wrong = [f for f in files if (not f.startswith(f"{suite}/") if suite else f in known or "/" in f)]
        if wrong:
            problems.append(f"the commit {subject!r} names {wrong}")
    return problems


def test_only_files_of_the_suite_are_committed(
    ws: Workspace, git: Callable[..., str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Whatever else the folder holds, and also when the commit of an earlier suite failed. One command
    runs in every place, and every command in a repository of the user."""
    problems = []
    runs = [("generate", place, False) for place in PLACES[1:]] + [(name, PLACES[0], False) for name in WRITERS]
    runs += [("batch", PLACES[0], True), ("batch", PLACES[-1], True)]
    for number, (name, place, first_fails) in enumerate(runs):
        folder = tmp_path / f"place{number}"
        folder.mkdir()
        store = place(git, folder)
        ws.files["repo"] = str(store)
        theirs = {path.name for path in store.iterdir()} if store.is_dir() else set()
        before, old = files_of_the_user(git, folder, store), commits(git, store)
        failed: list[Any] = []

        def run(argv: list[str], _case: Any = (failed, first_fails), **kwargs: Any) -> Any:
            failed, first_fails = _case
            if first_fails and not failed and argv[1] == "commit" and any(a.startswith(RSID) for a in argv):
                failed.append(argv)
                raise subprocess.TimeoutExpired(argv, 1)
            return _REAL_RUN(argv, **kwargs)

        change_suites(ws, 0)
        watch_cycles(ws, lambda: change_suites(ws))
        monkeypatch.setattr(subprocess, "run", run)
        result = ws.run(ws.argv(WRITERS[name]))
        monkeypatch.setattr(subprocess, "run", _REAL_RUN)
        after = files_of_the_user(git, folder, store)
        new = [entry for sha, entry in commits(git, store).items() if sha not in old]
        found = commit_problems(new, theirs)
        if len([1 for subject, _ in new if "SDR snapshot" in subject]) != (1 if name.startswith("generate") else 2):
            found += [] if first_fails and failed else [f"the commits are {new}: {result}"]
        found += [
            f"{key} was {value!r}, and is {after.get(key)!r}"
            for key, value in before.items()
            if after.get(key) != value
        ]
        problems += [f"{name} {place.__name__}{', one commit fails' * first_fails}: {f}" for f in found]
    assert not problems, "\n".join(["Give git the paths of the suite after `--`, for every command:", *problems[:20]])


def test_the_check_reports_a_planted_file_of_the_user() -> None:
    good = [("Initial commit", ["README.md"]), (f"SDR snapshot: {RSID} @ now", [f"{RSID}/a.json"])]
    assert commit_problems(good, {"notes"}) == []
    assert len(commit_problems(good, {"README.md"})) == 1
    assert len(commit_problems([(f"SDR snapshot: {RSID} @ now", [f"{RSID_2}/a.json"])], set())) == 1
    assert len(commit_problems([("Initial commit", [f"{RSID}/a.json"])], set())) == 1
