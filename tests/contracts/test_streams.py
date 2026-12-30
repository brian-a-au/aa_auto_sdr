"""stdout carries the payload and nothing else, in every mode and on every kind of terminal.

The flags come from the parser and the commands from `ACTIONS`. A new flag that takes a value fails
`test_every_flag_has_a_value` until VALUES holds one for it."""

from __future__ import annotations

import argparse
import csv
import errno
import io
import json
import logging
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest
import requests

from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core.exceptions import ApiError
from aa_auto_sdr.output import registry
from tests.contracts._flags import IGNORED
from tests.contracts._harness import (
    ACTIONS,
    CLIENT_ACTIONS,
    RSID,
    RSID_2,
    Result,
    Workspace,
    fake_handle,
    parser_actions,
    raw_suite,
)
from tests.contracts.test_command_errors import ENVELOPE, NOT_A_PAYLOAD, OFFLINE, STDIN, TO_STDOUT, Terminal, is_json

JSON_MODES = (TO_STDOUT, ("--agent-mode",))
# One command of each kind that prints a payload: the flags are tried with these.
FLAG_COMMANDS = ("generate", "batch", "diff", "list_metrics", "stats")

# One value for each flag that takes one and has no fixed choices. `{store}` is a file of the workspace.
VALUES: dict[str, tuple[str, ...]] = {
    "filter": ("a",),
    "exclude": ("zzz",),
    "sort": ("name",),
    "limit": ("1",),
    "output_dir": ("other",),
    "profile": ("prod",),
    "config": ("{creds}",),
    "run_summary_json": ("summary.json",),
    "keep_last": ("5",),
    "keep_since": ("30d",),
    "snapshot_dir": ("{store}",),
    "interval": ("1h",),
    "watch_threshold": ("1",),
    "git_message": ("text",),
    "template": ("{creds}",),
    "template_organization": ("Org",),
    "ignore_fields": ("description",),
    "diff_labels": ("A=old", "B=new"),
    "warn_threshold": ("0",),
    "show_only": ("added",),
    "max_issues": ("1",),
    "max_retries": ("1",),
    "retry_base_delay": ("0.1",),
    "retry_max_delay": ("0.2",),
    "workers": ("2",),
    "sample_size": ("1",),
    "sample_seed": ("1",),
    "cache_ttl": ("60",),
    "cache_size": ("10",),
    "quality_policy": ("{creds}",),
    "notion_registry_database": ("db1",),
    "notion_company": ("Org",),
    "notion_database_title": ("Title",),
}
# These choose where the output goes, so the tests below set them on purpose.
STREAM_FLAGS = {"format", "output", "agent_mode"}

# Commands that print text on purpose, also in a JSON mode.
TEXT_COMMANDS = {
    "auto_batch": "progress lines and a banner, because --agent-mode writes the files of a batch",
    "batch": "progress lines and a banner, because --agent-mode writes the files of a batch",
    "generate": "the file list, because --agent-mode writes the file of a single SDR",
    "exit_codes": "a help text",
    "explain_exit_code": "a help text",
    "completion": "a shell script",
    "profile_add": "the prompts",
    "profile_import": "the path of the new profile",
    "interactive": "the menu of a person at a terminal",
    "show_config": "prints JSON only when --format json is on the command line",
    "config_status": "prints JSON only when --format json is on the command line",
    "profile_test": "prints JSON only when --format json is on the command line",
    "profile_show": "a text for a person",
    "validate_config": "a text for a person",
    "notion_print_database_schema": "a help text",
    "prune_snapshots": "a text for a person",
}

FIX = "stdout is for the payload only. Print messages with file=sys.stderr, and render text for a file with colors.disabled()."


def flags(parser: argparse.ArgumentParser | None = None) -> dict[str, argparse.Action]:
    """Each optional flag of the parser that is not an action of its own."""
    parser = parser or build_parser()
    skipped = parser_actions(parser) | STREAM_FLAGS | {"help", "version"}
    return {a.dest: a for a in parser._actions if a.option_strings and a.dest not in skipped}


def tokens(ws: Workspace, action: argparse.Action) -> list[str]:
    """`action` as it is typed, with a value that is allowed."""
    if action.nargs == 0:
        values: tuple[str, ...] = ()
    else:
        values = (str(next(iter(action.choices))),) if action.choices else VALUES[action.dest]
    return [action.option_strings[0], *(ws.files[v[1:-1]] if v.startswith("{") else v for v in values)]


def forget_new_profiles(ws: Workspace) -> None:
    """--profile-add and --profile-import refuse a name that is taken."""
    for folder in (ws.home / ".aa" / "orgs").iterdir():
        if folder.name not in ("prod", "default"):
            shutil.rmtree(folder)


def broken_rules(result: Result, *, payload: str) -> list[str]:
    """What is wrong with the streams of a run. `payload` is json, csv, last-line or text."""
    out = result.out
    bad = []
    if result.escaped is not None:
        bad.append(f"{type(result.escaped).__name__} escaped as a traceback")
    if result.code != 0 and not result.err.strip() and not out:
        bad.append(f"exit code {result.code} with nothing on stderr")
    if payload == "json" and out and not is_json(out):
        bad.append(f"stdout is not JSON: {out[:100]!r}")
    if payload == "last-line" and out and result.code == 0 and not is_json(out.splitlines()[-1]):
        bad.append(f"the last line on stdout is not JSON: {out.splitlines()[-1][:100]!r}")
    if payload == "csv" and out and not is_json(out):
        if "\r\r" in out or "\n\n" in out:
            bad.append(f"stdout has doubled line ends: {out[:100]!r}")
        if len({len(row) for row in csv.reader(io.StringIO(out, newline=""))}) != 1:
            bad.append("the CSV rows on stdout have different lengths")
    if payload != "json" and (found := NOT_A_PAYLOAD.search(out)):
        bad.append(f"a message on stdout: {out[found.start() : found.start() + 100]!r}")
    if "\x1b" in out and payload != "terminal":
        bad.append("color codes on a stdout that is not a terminal")
    return bad


def fail_with(lines: list[str]) -> None:
    assert not lines, f"{FIX}\n" + "\n".join(lines)


# --- the flags -----------------------------------------------------------------


def test_every_flag_has_a_value() -> None:
    needed = {dest for dest, action in flags().items() if action.nargs != 0 and not action.choices}
    assert needed == set(VALUES), "give each flag that takes a value one entry in VALUES"


def test_json_on_stdout_with_every_command_and_flag(ws: Workspace) -> None:
    bad, parsed, spoke = [], 0, set()

    def check(name: str, mode: tuple[str, ...], extra: list[str]) -> None:
        nonlocal parsed
        forget_new_profiles(ws)
        result = ws.action(name, *mode, *extra, stdin=STDIN.get(name, ""))
        promised = name in ENVELOPE and mode == TO_STDOUT  # a single SDR prints text under --agent-mode only
        if result.out and not is_json(result.out) and name in TEXT_COMMANDS and not promised:
            spoke.add(name)
            rules = broken_rules(result, payload="text")
        else:
            parsed += bool(result.out)
            rules = broken_rules(result, payload="json")
        bad.extend(f"{name} {' '.join([*mode, *extra])}: {rule}" for rule in rules)

    for name in OFFLINE:
        for mode in JSON_MODES:
            check(name, mode, [])
    for name in FLAG_COMMANDS:
        for action in flags().values():
            check(name, TO_STDOUT if name != "batch" else ("--agent-mode",), tokens(ws, action))
    fail_with(bad)
    assert parsed >= 150, f"only {parsed} runs printed JSON"
    assert spoke == set(TEXT_COMMANDS), f"no longer needed in TEXT_COMMANDS: {set(TEXT_COMMANDS) - spoke}"


def test_a_check_that_fails_still_prints_its_json(ws: Workspace) -> None:
    """The JSON of a check holds its problems, so a script reads one document whether it passes or not."""
    both = ["--profile", "prod", "--config", ws.files["creds"]]
    for name in ("show_config", "config_status"):
        for wrong in (both, ["--profile", "missing"], ["--config", "missing.json"], ["--config", "bad/\0name"]):
            result = ws.action(name, "--format", "json", *wrong)
            assert result.code != 0, result
            assert is_json(result.out), f"print the problems as JSON on stdout: {result}"


def test_run_summary_on_stdout_with_every_flag(ws: Workspace) -> None:
    """`--run-summary-json -` prints the summary as the last line."""
    runs: list[tuple[str, list[str]]] = [("generate", []), ("batch", []), ("batch", ["--workers", "2"])]
    runs += [("generate", tokens(ws, action)) for dest, action in flags().items() if dest != "run_summary_json"]
    bad, printed = [], 0
    for name, extra in runs:
        result = ws.action(name, "--format", "json", "--run-summary-json", "-", *extra)
        printed += result.code == 0
        bad += [f"{name} {' '.join(extra)}: {rule}" for rule in broken_rules(result, payload="last-line")]
    fail_with(bad)
    assert printed >= 30


def test_only_a_hyphen_means_stdout(ws: Workspace) -> None:
    """`--output stdout` is a file with that name, so the run speaks as it does for every other file."""
    spoken = []
    for name in ("stdout", "report"):
        result = ws.action("list_metrics", "--format", "json", "--output", name)
        assert (result.code, result.out) == (0, "")
        assert (ws.root / f"{name}.json").is_file()
        spoken.append(len(result.err.splitlines()))
    assert spoken[0] == spoken[1], "compare the path with is_stdout_path() everywhere, and with nothing else"


def test_the_log_names_the_flags_and_not_their_values(ws: Workspace) -> None:
    texts = [
        a.option_strings[0] for a in flags().values() if a.nargs is None and not a.choices and a.type in (None, str)
    ]
    assert len(texts) >= 8
    named = []
    for flag in texts:
        ws.run(
            [f"{flag}=private-text", "--list-snapshots", "--snapshot-dir", ws.files["store"], "--log-format", "json"]
        )
        logging.shutdown()
        for path in ws.root.rglob("*.log"):
            lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line[0] == "{"]
            named += [line["argv_summary"] for line in lines if "argv_summary" in line]
    assert {flag for summary in named for flag in summary} >= {"--list-snapshots", "--filter"}
    leaks = [flag for summary in named for flag in summary if "private-text" in flag]
    assert not leaks, f"Log the name of a flag and never its value, which can be private: {leaks}"


# --- the formats ---------------------------------------------------------------


def test_every_format_on_stdout(ws: Workspace) -> None:
    formats = sorted(registry._CONCRETE | {"console"})
    bad, printed = [], set()
    for name in OFFLINE:
        for fmt in formats:
            forget_new_profiles(ws)
            result = ws.action(name, "--format", fmt, "--output", "-", stdin=STDIN.get(name, ""))
            payload = fmt if fmt in ("json", "csv") and result.code == 0 and name not in TEXT_COMMANDS else "text"
            if result.out and result.code == 0:
                printed.add(payload)
            bad += [f"{name} --format {fmt}: {rule}" for rule in broken_rules(result, payload=payload)]
    fail_with(bad)
    assert printed == {"json", "csv", "text"}


# --- the kinds of terminal -----------------------------------------------------


class LegacyConsole(io.TextIOWrapper):
    """The stdout of a Windows console with an old code page: cp1252, and \\r\\n for each \\n."""

    def __init__(self) -> None:
        super().__init__(io.BytesIO(), encoding="cp1252", newline="\r\n", write_through=True)

    def getvalue(self) -> str:
        self.flush()
        buffer: Any = self.buffer
        return str(buffer.getvalue(), self.encoding)


def file_texts(folder: Path) -> dict[str, bytes]:
    """The content of each file under `folder`, with the parts of a workbook unpacked."""
    found = {}
    for path in folder.rglob("*"):
        if path.is_file() and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as book:
                found |= {f"{path.name}/{part}": book.read(part) for part in book.namelist()}
        elif path.is_file():
            found[path.name] = path.read_bytes()
    return found


def test_no_color_codes_in_files_when_stdout_is_a_terminal(ws: Workspace) -> None:
    ws.monkeypatch.delenv("NO_COLOR", raising=False)
    bad, colored, written = [], set(), 0
    formats = [*sorted(registry._CONCRETE - {"notion", "excel-template"}), "console"]
    for name in OFFLINE:
        for fmt in formats:
            argv = ws.argv(name, "--format", fmt, "--output", f"{name}.{fmt}", "--output-dir", "out")
            if ACTIONS[name].generates:
                argv += ["--run-summary-json", "summary.json", "--quality-report", "json"]
            result = ws.run(argv, stdin=STDIN.get(name, ""), stdout=Terminal())
            if "\x1b" in result.out:
                colored.add(name)
            texts = file_texts(ws.root)
            written += len(texts)
            bad += [f"{name} --format {fmt}: color codes in {file}" for file, text in texts.items() if b"\x1b" in text]
            logging.shutdown()  # Windows does not delete an open file
            for path in [p for p in ws.root.rglob("*") if p.is_file()]:
                path.unlink()
    fail_with(bad)
    assert colored, "no command prints color on a terminal, so this test proves nothing"
    assert written >= 200


def test_every_command_on_a_console_with_an_old_code_page(ws: Workspace) -> None:
    """A name outside the code page never makes a command fail, and JSON and CSV stay valid."""
    suites = []
    for rsid in (RSID, RSID_2):
        suite = raw_suite(rsid)
        suite["report_suite"]["name"] = "東京 → Привет ✓"
        for family in ("dimensions", "metrics", "segments", "calculated_metrics"):
            for row in suite[family]:
                row["name"], row["description"] = f"{row['name']} 東京", "Привет — ✓"
        suites.append(suite)
    named = fake_handle(suites)
    for method in ("getReportSuites", "getDimensions", "getMetrics", "getSegments", "getCalculatedMetrics"):
        getattr(ws.handle, method).side_effect = getattr(named, method).side_effect
    saved = ws.run([RSID, "--format", "json", "--snapshot", "--output-dir", "named"])
    assert saved.code == 0, saved
    ws.files["sdr"] = str(ws.root / "named" / f"{RSID}.json")
    ws.files["snap_new"] = str(max(Path(ws.files["store"], RSID).glob("*.json")))

    bad, printed = [], 0
    for name in OFFLINE:
        for mode in ((), TO_STDOUT, ("--format", "csv", "--output", "-"), ("--format", "markdown", "--output", "-")):
            forget_new_profiles(ws)
            expected = ws.action(name, *mode, stdin=STDIN.get(name, ""))
            forget_new_profiles(ws)
            result = ws.run(ws.argv(name, *mode), stdin=STDIN.get(name, ""), stdout=LegacyConsole())
            kind = mode[1] if mode and expected.code == 0 and name not in TEXT_COMMANDS else "text"
            rules = broken_rules(result, payload=kind if kind in ("json", "csv") else "text")
            if result.code != expected.code:
                rules.append(f"exit code {result.code}, but {expected.code} on a UTF-8 console: {result.err[-200:]}")
            printed += bool(result.out)
            bad += [f"{name} {' '.join(mode)}: {rule}" for rule in rules]
    fail_with(bad)
    assert printed >= 60


# --- one report suite and several ----------------------------------------------


def kind_of(result: Result) -> tuple[int, str, bool]:
    """How a failed run speaks: its exit code, envelope or text, and whether stdout has text."""
    return result.code, "envelope" if '{"error":{' in result.err else "text", bool(result.out)


def test_one_and_several_report_suites_fail_alike(ws: Workspace) -> None:
    """A second report suite on the command line does not change how an error is reported."""
    alike, bad = set(), []
    for name, action in ACTIONS.items():
        if action.argv[-1:] != (RSID,) and action.argv[:1] != (RSID,):
            continue
        at = action.argv.index(RSID) + 1
        several = (*action.argv[:at], RSID_2, *action.argv[at:])
        for mode in ((), TO_STDOUT):
            if name == "generate":
                continue  # several report suites are a batch, which has its own summary
            one_ok = ws.run([*ws.argv(name), *mode])
            both_ok = ws.run([*ws.argv(type(action)(several)), *mode])
            if both_ok.code == 2 or one_ok.code != 0:
                continue
            for fault in ("sign-in", "api", "no snapshots", "disk"):
                extra = [*mode] if mode or fault != "disk" else ["--output", "report.txt"]
                with ws.monkeypatch.context() as patch:
                    if fault == "sign-in":
                        patch.setattr(AaClient, "from_credentials", _refuse)
                    elif fault == "api":
                        for method in ("getReportSuites", "getMetrics", "getDimensions"):
                            patch.setattr(getattr(ws.handle, method), "side_effect", requests.ConnectionError("down"))
                    elif fault == "disk":
                        patch.setattr(os, "replace", _refuse_write)
                    else:
                        patch.setenv("HOME", str(ws.root / "nobody"))
                        patch.setenv("USERPROFILE", str(ws.root / "nobody"))
                    one = ws.run([*ws.argv(name), *extra])
                    both = ws.run([*ws.argv(type(action)(several)), *extra])
                if one.code != 0 and both.code != 0:
                    alike.add(name)
                    if kind_of(one) != kind_of(both):
                        bad.append(f"{name} {mode} {fault}: {kind_of(one)} with one, {kind_of(both)} with two")
    assert not bad, "A command must report an error the same way for one and for several report suites.\n" + "\n".join(
        bad
    )
    assert len(alike) >= 3, alike


def test_several_report_suites_give_one_json_document(ws: Workspace) -> None:
    """On stdout and in the file of --output. The document names each suite."""
    checked, bad = set(), []
    for name, action in ACTIONS.items():
        if RSID not in action.argv or action.notion or name in {"watch", *TEXT_COMMANDS}:
            continue  # watch prints one document for each event
        at = action.argv.index(RSID) + 1
        rest = [t for t in action.argv[at:] if t != RSID_2]
        argv = [*ws.argv(type(action)((*action.argv[:at], RSID_2, *rest))), "--format", "json", "--output"]
        printed = ws.run([*argv, "-"])
        if printed.code == 2:
            continue  # the command takes one suite
        checked.add(name)
        places, target = {"stdout": printed.out}, ws.root / f"{name}.json"
        if "--output" not in IGNORED[name]:
            ws.run([*argv, str(target)])
            places["the file"] = target.read_text("utf-8") if target.is_file() else ""
        for place, text in places.items():
            if not is_json(text) or not all(f'"{rsid}"' in text for rsid in (RSID, RSID_2)):
                bad.append(f"{name}: {place} is not one JSON document with both suites: {text[:120]!r}")
    assert {"compare_with_prev", "trending_window"} <= checked, checked
    assert not bad, "Collect the results of all suites and print them once:\n" + "\n".join(bad)


def _refuse(*_args: Any, **_kwargs: Any) -> Any:
    raise ApiError("refused")


def _refuse_write(*_args: Any, **_kwargs: Any) -> Any:
    raise PermissionError(errno.EACCES, "Permission denied")


# --- the checks themselves -----------------------------------------------------


@pytest.mark.parametrize(
    ("out", "payload"),
    [
        ("error: no such suite\n", "text"),
        ('done\n{"a": 1}\n', "json"),
        ('{"a": 1}\ndone\n', "last-line"),
        ("a,b\r\r\n1,2\r\r\n", "csv"),
        ("a,b\n1\n", "csv"),
        ("\x1b[1mTotal\x1b[0m\n", "text"),
    ],
)
def test_the_rules_find_a_planted_violation(out: str, payload: str) -> None:
    assert broken_rules(Result(0, out, ""), payload=payload)
    assert not broken_rules(Result(0, '{"a": 1}\n', ""), payload="json")
    assert broken_rules(Result(1, "", ""), payload="text")
    assert CLIENT_ACTIONS
