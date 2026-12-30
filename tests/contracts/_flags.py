"""Data and tools for the flag contracts: sample values, run modes, and the options an action ignores.

`Stage` runs a command line and records everything it did, so two runs can be
compared. That lets `test_flag_matrix.py` find out by itself whether an action
refuses an option, applies it, or ignores it."""

from __future__ import annotations

import argparse
import functools
import json
import logging
import math
import os
import random
import re
import signal
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core import credentials, notices
from aa_auto_sdr.output.notion_database import PROPERTY_SCHEMA, clear_data_source_cache
from tests.contracts._harness import (
    ACTIONS,
    RSID,
    RSID_2,
    Action,
    Result,
    Workspace,
    fake_handle,
    parser_actions,
    raw_suite,
)

NAME = "Demo Production"
RSIDS = "RSID_OR_NAME"  # stands for the positional argument

LOG_OPTIONS = frozenset({"--agent-mode", "--log-format", "--log-level", "--quiet"})

# A valid value for every option that takes one, chosen so that it changes the
# result. `{x}` names a workspace file, `{new}` a path that does not exist yet.
SAMPLES: dict[str, tuple[str, ...]] = {
    RSIDS: (RSID_2,),
    "--batch": (RSID, RSID_2),
    "--cache-size": ("5",),
    "--cache-ttl": ("5",),
    "--color-theme": ("accessible",),
    "--completion": ("bash",),
    "--config": ("{creds}",),
    "--describe-reportsuite": (RSID,),
    "--diff": ("{snap_old}", "{snap_new}"),
    "--diff-labels": ("A=before", "B=after"),
    "--exclude": ("aaa",),
    "--explain-exit-code": ("0",),
    "--fail-on-quality": ("INFO",),
    "--filter": ("aaa",),
    "--format": ("json",),
    "--git-message": ("a message",),
    "--ignore-fields": ("name,description",),
    "--interval": ("1h",),
    "--keep-last": ("1",),
    "--keep-since": ("1w",),
    "--limit": ("1",),
    "--list-calculated-metrics": (RSID,),
    "--list-classification-datasets": (RSID,),
    "--list-dimensions": (RSID,),
    "--list-metrics": (RSID,),
    "--list-segments": (RSID,),
    "--log-format": ("json",),
    "--log-level": ("ERROR",),
    "--max-issues": ("0",),
    "--max-retries": ("0",),
    "--name-match": ("exact",),
    "--notion-company": ("Acme",),
    "--notion-database-title": ("A title",),
    "--notion-registry-database": ("db2",),
    "--output": ("{new}.json",),
    "--output-dir": ("{new}",),
    "--profile": ("prod",),
    "--profile-add": ("added",),
    "--profile-import": ("imported", "{creds}"),
    "--profile-show": ("prod",),
    "--profile-test": ("prod",),
    "--push-to-notion": ("{sdr}",),
    "--quality-policy": ("{policy}",),
    "--quality-report": ("json",),
    "--render-from": ("{sdr}",),
    "--retry-base-delay": ("2",),
    "--retry-max-delay": ("0.6",),
    "--run-summary-json": ("{new}.summary.json",),
    "--sample": ("1",),
    "--sample-seed": ("3",),
    "--show-only": ("segments,metrics",),
    "--snapshot-dir": ("{new}",),
    "--sort": ("name",),
    "--template": ("{template}",),
    "--template-organization": ("Acme",),
    "--trending-window": ("500w",),
    "--warn-threshold": ("0",),
    "--watch-threshold": ("50",),
    "--workers": ("2",),
}

# Options that only mean something next to another one. Both runs of a
# comparison get these tokens, so the option itself makes the difference.
COMPANIONS: dict[str, tuple[str, ...]] = {
    "--auto-prune": ("--snapshot", "--keep-last", "1"),
    "--git-message": ("--git-commit",),
    "--git-push": ("--git-commit",),
    "--ignore-fields": ("--extended-fields",),
    "--keep-last": ("--snapshot", "--auto-prune"),
    "--keep-since": ("--snapshot", "--auto-prune"),
    "--output": ("--format", "json"),
    "--sample-seed": ("--sample", "1"),
    "--sample-stratified": ("--sample", "1"),
    "--snapshot-dir": ("--snapshot",),
    "--template": ("--format", "excel"),
    "--template-organization": ("--format", "excel", "--template", "{template}"),
}


def _slow(name: str) -> Action:
    """A print-and-exit action by the normal way, not by the short one of `__main__`."""
    return Action((*ACTIONS[name].argv, "--log-level", "INFO"))


# The harness actions, plus the forms of a run which take their own path through the code.
FORMS: dict[str, Action] = {
    **ACTIONS,
    **{name: _slow(name) for name in ("exit_codes", "explain_exit_code", "completion", "notion_print_database_schema")},
    "diff": Action(("--diff", f"{RSID}@previous", f"{RSID}@latest")),
    "render_from": Action(("--render-from", f"{RSID}@latest", "--snapshot-dir", "{store}")),
    "profile_import": Action(("--profile-import", "prod", "{creds}", "--profile-overwrite")),
    "generate_stdout": Action((RSID, "--format", "json", "--output", "-"), client=True, generates=True),
    "generate_notion": Action((RSID, "--format", "notion"), client=True, notion=True),
    "watch_notion": Action((RSID, "--watch", "--interval", "1h", "--format", "notion"), client=True, notion=True),
}


# The options that an action accepts and then ignores, as a record of today's
# behaviour. The groups hold options that have the same users. A new option goes
# into the group of its users; an option in no group must be applied or refused
# by every action. Refusing one of these is an improvement: take it out here.
_GENERATION = frozenset(  # only a run that builds an SDR has a use for them
    [
        "--audit-naming",
        "--auto-prune",
        "--auto-snapshot",
        "--dimensions-only",
        "--dry-run",
        "--flag-stale",
        "--keep-last",
        "--keep-since",
        "--metrics-only",
        "--notion-force-new",
        "--open",
        "--output-dir",
        "--run-summary-json",
        "--show-timings",
        "--snapshot",
    ]
)
_BATCH = frozenset(  # speed and caching of a batch: no difference in the result, or only after a failure
    ["--cache-size", "--cache-ttl", "--clear-cache", "--enable-cache", "--fail-fast", "--workers"]
)
_LISTING = frozenset(["--exclude", "--filter", "--limit", "--sort"])  # only the lists have rows to choose from
_COMPARISON = frozenset(  # only a comparison has changes to show
    [
        "--changes-only",
        "--color-theme",
        "--diff-labels",
        "--extended-fields",
        "--ignore-fields",
        "--max-issues",
        "--quiet-diff",
        "--reverse-diff",
        "--show-only",
        "--side-by-side",
        "--summary",
        "--warn-threshold",
    ]
)
_RETRY = frozenset(["--max-retries", "--retry-base-delay", "--retry-max-delay"])  # no request to Adobe to repeat
_SIGN_IN = frozenset({"--config", "--profile"})  # no credential needed
_CONSENT = frozenset({"--profile-overwrite", "--yes"})  # nothing to agree to
_OUTPUT = frozenset({"--format", "--output"})  # one fixed form of output, on stdout
_NAMES = frozenset({"--name-match"})  # takes no report suite name
_STORE = frozenset({"--snapshot-dir"})  # touches no snapshot

_NO_SDR = _GENERATION | _BATCH | _CONSENT
_ADOBE_LIST = _NO_SDR | _COMPARISON | _STORE
_OFFLINE = _NO_SDR | _LISTING | _RETRY | _SIGN_IN | _NAMES
_LOCAL = _OFFLINE | _COMPARISON | _STORE | _OUTPUT  # prints or changes something on this machine
_NOTION = _LOCAL - {"--dry-run", "--yes"}
_GENERATES = _BATCH | _LISTING | _COMPARISON | _CONSENT
_WATCH = _BATCH | _LISTING | _COMPARISON | _CONSENT | _NAMES | {"--audit-naming", "--auto-snapshot", "--flag-stale"}
_WATCH -= {"--extended-fields", "--ignore-fields"}
_WATCH |= {"--notion-force-new", "--open", "--show-timings", "--snapshot"}

IGNORED: dict[str, frozenset[str]] = {
    "generate": _GENERATES | {"--notion-force-new", "--output"},
    "auto_batch": _GENERATES - {"--color-theme"} | {"--notion-force-new", "--output"},
    "batch": _GENERATES - {"--color-theme"} | {"--notion-force-new", "--output"},
    # A stdout run is always quiet, so the log options change nothing.
    "generate_stdout": _GENERATES | LOG_OPTIONS | {"--notion-force-new", "--open", "--output-dir"},
    "generate_notion": _GENERATES - {"--yes"} | {"--audit-naming", "--flag-stale", "--output"},
    "watch": _WATCH | _OUTPUT | {"--output-dir"},
    "watch_notion": _WATCH - {"--yes"} | {"--output"},
    "list_reportsuites": _ADOBE_LIST | _NAMES | {RSIDS},
    "list_virtual_reportsuites": _ADOBE_LIST | _NAMES | {RSIDS},
    "list_metrics": _ADOBE_LIST,
    "list_dimensions": _ADOBE_LIST,
    "list_segments": _ADOBE_LIST,
    "list_calculated_metrics": _ADOBE_LIST,
    "list_classification_datasets": _ADOBE_LIST,
    "describe_reportsuite": _ADOBE_LIST | _LISTING,
    "stats": _ADOBE_LIST | _LISTING | {"--output"},
    "inventory_summary": _ADOBE_LIST | _LISTING | {"--output"},
    "interactive": _ADOBE_LIST | _LISTING | _NAMES | _OUTPUT | {RSIDS},
    "diff": _OFFLINE - {"--profile"},
    "compare_with_prev": _OFFLINE - {"--profile"},
    # Here and below, --snapshot-dir on the command line wins over --profile.
    "trending_window": _OFFLINE | _COMPARISON - {"--extended-fields", "--ignore-fields"},
    "list_snapshots": _OFFLINE | _COMPARISON | {"--output"},
    "prune_snapshots": _OFFLINE - {"--dry-run", "--keep-last", "--keep-since", "--yes"} | _COMPARISON | _OUTPUT,
    "render_from": frozenset({"--color-theme", "--output", "--profile"}),
    "exit_codes": _LOCAL | {RSIDS},
    "explain_exit_code": _LOCAL | {RSIDS},
    "completion": _LOCAL | {RSIDS},
    "notion_print_database_schema": _LOCAL,
    "sample_config": _LOCAL | {RSIDS},
    "validate_config": _LOCAL - _SIGN_IN | {RSIDS},
    "show_config": _LOCAL - _SIGN_IN - {"--format"} | {RSIDS},
    "config_status": _LOCAL - _SIGN_IN - {"--format"} | {RSIDS},
    "profile_list": _LOCAL - {"--format"} | {RSIDS},
    "profile_show": _LOCAL,
    "profile_add": _LOCAL - {"--dry-run"},
    "profile_import": _LOCAL - {"--dry-run", "--profile-overwrite"},
    "profile_test": _LOCAL - _RETRY - {"--config", "--format"},
    "push_to_notion": _NOTION - {"--notion-force-new", "--output-dir"},
    "notion_prune_orphans": _NOTION - {"--output-dir"},
    "notion_repair_database": _NOTION | {"--notion-company"},
    "notion_create_database": _NOTION | {"--notion-registry-database"},
}

# The `run_mode` of the log and the log file name of each form.
RUN_MODES: dict[str, str] = {
    "generate": "single",
    "generate_stdout": "single",
    "generate_notion": "single",
    "auto_batch": "batch",
    "batch": "batch",
    "watch": "watch",
    "watch_notion": "watch",
    "list_reportsuites": "discovery",
    "list_virtual_reportsuites": "discovery",
    "describe_reportsuite": "inspect",
    "list_metrics": "inspect",
    "list_dimensions": "inspect",
    "list_segments": "inspect",
    "list_calculated_metrics": "inspect",
    "list_classification_datasets": "inspect",
    "stats": "stats",
    "inventory_summary": "inventory",
    "interactive": "interactive",
    "diff": "diff",
    "render_from": "render",
    "trending_window": "trending",
    "compare_with_prev": "compare",
    "list_snapshots": "snapshot",
    "prune_snapshots": "snapshot",
    "exit_codes": "other",
    "explain_exit_code": "other",
    "completion": "other",
    "notion_print_database_schema": "other",
    "profile_add": "profile",
    "profile_list": "profile",
    "profile_test": "profile",
    "profile_show": "profile",
    "profile_import": "profile",
    "show_config": "config",
    "config_status": "config",
    "validate_config": "config",
    "sample_config": "config",
    "push_to_notion": "other",
    "notion_prune_orphans": "other",
    "notion_repair_database": "other",
    "notion_create_database": "other",
}


@functools.cache
def parser() -> argparse.ArgumentParser:
    return build_parser()


@functools.cache
def options() -> dict[str, argparse.Action]:
    """Every option of the parser by its long name, and the positional argument."""
    return {
        (next(o for o in a.option_strings if o.startswith("--")) if a.option_strings else RSIDS): a
        for a in parser()._actions
        if a.dest not in ("help", "version")
    }


@functools.cache
def action_options() -> frozenset[str]:
    """The options that select an action."""
    actions = parser_actions(parser())
    return frozenset(name for name, a in options().items() if a.dest in actions)


def forms_that_apply(option: str) -> list[str]:
    """The forms that may use `option`: for an action option its own, else all that do not ignore it."""
    if option in action_options():
        return [form for form in ACTIONS if option in FORMS[form].argv]
    return [form for form in FORMS if option not in IGNORED[form]]


def takes_value(option: str) -> bool:
    return options()[option].nargs != 0


def exclusive_with(option: str) -> set[str]:
    """Options that argparse rejects next to `option`, apart from the actions."""
    groups = [[a.option_strings[0] for a in g._group_actions] for g in parser()._mutually_exclusive_groups]
    return {o for g in groups if option in g for o in g} - {option} - action_options()


REFUSAL_CODES = (2, 10, 15)  # usage, config, output
_LOG_LINE = re.compile(r'^~ - (INFO|DEBUG) - |^\{.*"level": "(INFO|DEBUG)"')


@dataclass
class Outcome:
    """What one run did."""

    result: Result
    signed_in: bool
    files: dict[str, Any]
    effect: tuple[Any, ...]
    log: tuple[str, ...]  # the INFO lines on stderr
    start: logging.LogRecord | None  # the `run_start` record, when the run got that far

    def same_as(self, other: Outcome, option: str) -> bool:
        """True when `option` made no difference. Its log lines count only for a log option."""
        return self.effect == other.effect and (option not in LOG_OPTIONS or self.log == other.log)

    @property
    def refused(self) -> bool:
        """Ended with the usage, config or output code before anything was asked of Adobe or Notion."""
        return self.result.code in REFUSAL_CODES and self.result.escaped is None and not self.signed_in


_VOLATILE = re.compile(
    r"\d{4}-\d\d-\d\d[T ]\d\d[-:]\d\d([-:]\d\d([.,]\d+)?)?([+-]\d\d[-:]\d\d|Z)?"  # times
    r"|\d{8}_\d{6}"
    r"|(?<=duration_ms=)\d+|(?<=\"duration_ms\": )\d+|(?<=\"duration_seconds\": )[\d.e-]+"
    r"|\b\d+(\.\d+)? ?m?s\b|[\d.]+(?= RSes/second)"
    r"|Log file: \S+"
)


def _stable(text: str) -> str:
    return _VOLATILE.sub("~", text)


def _content(path: Path) -> Any:
    """The content of a written file without its times."""
    if path.suffix == ".xlsx":
        with zipfile.ZipFile(path) as book:
            names = sorted(set(book.namelist()) - {"docProps/core.xml"})
            return [(name, _stable(book.read(name).decode("utf-8", "replace"))) for name in names]
    return _stable(path.read_bytes().decode("utf-8", "replace"))


class _Keep(logging.Handler):
    """Keeps the `run_start` records."""

    def __init__(self, records: list[logging.LogRecord]) -> None:
        super().__init__()
        self.records = records

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage().startswith("run_start"):
            self.records.append(record)


@dataclass
class Stage:
    """A workspace that records what a run did, and that is put back after each run."""

    ws: Workspace
    folder: Path
    trace: list[str] = field(default_factory=list)
    clients: int = 0
    failures: int = 1  # how many SDK calls fail at the start of a run
    _failed: int = 0
    _cycles: int = 0
    _before: dict[str, bytes] = field(default_factory=dict)
    _stamps: dict[str, tuple[int, int]] = field(default_factory=dict)
    _folders: set[str] = field(default_factory=set)

    def command(self, form: str, option: str | None = None, *values: str) -> tuple[list[str], list[str]]:
        """The command line of `form` without `option` and with it."""
        action = FORMS[form]
        base = [*action.argv, *(("--format", "json") if action.generates and "--format" not in action.argv else ())]
        if option is None:
            return base, base
        if option == RSIDS:
            while base and not base[0].startswith("-"):
                del base[0]
        if option == "--name-match":  # only a name can match in more than one way
            base = [NAME.upper() if t == RSID else t for t in base]
        for given in [option, *exclusive_with(option)]:
            if given in base:
                at = base.index(given)
                count = 0 if options()[given].nargs == 0 else 1
                if given == option and not values:
                    values = tuple(base[at + 1 : at + 1 + count])
                del base[at : at + 1 + count]
        # Only a run that signs in can save a snapshot.
        base += [t for t in COMPANIONS.get(option, ()) if t != "--snapshot" or action.client]
        name = () if option == RSIDS else (option,)
        return base, [*base, *name, *(values or (SAMPLES[option] if takes_value(option) else ()))]

    def fill(self, argv: list[str]) -> list[str]:
        files = {**self.ws.files, "new": str(self.folder / "new")}
        return [re.sub(r"^\{(\w+)\}", lambda m: files[m[1]], t) for t in argv]

    def run(self, argv: list[str], *, stdin: str | None = None) -> Outcome:
        self.trace.clear()
        self.clients = self._failed = self._cycles = 0
        self.ws.handle.reset_mock()
        clear_data_source_cache()
        notices.reset()
        if stdin is None:
            answers = {"--interactive": "1\n", "--profile-add": "o@AdobeOrg\nclient\nsecret\nscope\n"}
            stdin = next((text for flag, text in answers.items() if flag in argv), "")
        starts: list[logging.LogRecord] = []
        logger = logging.getLogger("aa_auto_sdr.cli.main")
        keep = _Keep(starts)
        logger.addHandler(keep)
        handlers = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
        result = self.ws.run(self.fill(argv), stdin=stdin)
        logger.removeHandler(keep)
        for number, handler in handlers.items():  # --watch replaces them
            signal.signal(number, handler)
        self.trace.extend(repr(call) for call in self.ws.handle.method_calls)
        files = self._written()
        lines = _stable(result.err).splitlines()
        log = tuple(line for line in lines if _LOG_LINE.match(line))
        shown = [line for line in lines if not _LOG_LINE.match(line)]
        effect = (result.code, repr(result.escaped), _stable(result.out), shown, _stable(repr(self.trace)), files)
        return Outcome(result, self.clients > 0, files, effect, log, starts[0] if starts else None)

    def _tree(self) -> dict[str, tuple[int, int]]:
        """Every file of the workspace with its time and size."""
        found = {}
        for folder, _, names in os.walk(self.folder):
            for name in names:
                path = os.path.join(folder, name)
                info = os.stat(path)
                found[path] = (info.st_mtime_ns, info.st_size)
        return found

    def remember(self) -> None:
        """Make the present files the ones that every run starts with."""
        self._before = {path: Path(path).read_bytes() for path in self._tree()}
        self._stamps = self._tree()
        self._folders = {folder for folder, _, _ in os.walk(self.folder)}

    def _written(self) -> dict[str, Any]:
        """The files that the run changed. Puts every one of them back."""
        now = self._tree()
        changed: dict[str, Any] = dict.fromkeys(self._before.keys() - now.keys())
        for path, stamp in sorted(now.items()):
            if self._stamps.get(path) != stamp:
                name = _stable(path)
                while name in changed:  # two files that differ only in the time of their name
                    name += " and later"
                changed[name] = _content(Path(path))
                if path not in self._before:
                    os.unlink(path)
        if changed:
            for path in self._before:
                if now.get(path) != self._stamps[path]:
                    Path(path).write_bytes(self._before[path])
            for folder, _, _ in os.walk(self.folder, topdown=False):
                if folder not in self._folders and not os.listdir(folder):
                    os.rmdir(folder)
            self._stamps = self._tree()
        return changed


def _with_more_rows(suite: dict[str, Any]) -> dict[str, Any]:
    """Give each component type one more row, so that every filter, sort and limit changes the list."""
    for rows in suite.values():
        if isinstance(rows, list):
            rows.append({**rows[-1], "id": f"{rows[-1]['id']}9", "name": "Aaa"})
    return suite


def _change_older_snapshot(path: Path) -> None:
    """Change a name and a description, so that every option of a comparison has something to act on."""
    envelope = json.loads(path.read_text(encoding="utf-8"))
    first, second = envelope["components"]["metrics"][:2]
    first["name"], second["description"] = "Old name", "Old description"
    path.write_text(json.dumps(envelope), encoding="utf-8")


def _notion_client(stage: Stage) -> Any:
    """A Notion client for an empty workspace, which records its calls."""

    def answer(name: str, value: dict[str, Any]) -> MagicMock:
        def call(**kwargs: Any) -> dict[str, Any]:
            stage.trace.append(f"notion {name} {json.dumps(kwargs, sort_keys=True, default=str)}")
            return value

        return MagicMock(side_effect=call)

    columns = {name: {"type": spec["type"]} for name, spec in PROPERTY_SCHEMA.items() if name != "Timezone"}
    client = MagicMock(name="notion_client.Client")
    client.pages.create = answer("pages.create", {"id": "page1", "url": "u"})
    client.pages.update = answer("pages.update", {"id": "page1"})
    client.blocks.children.append = answer("children.append", {})
    client.blocks.children.list = answer("children.list", {"results": [], "has_more": False})
    client.databases.create = answer("databases.create", {"id": "db9", "url": "u"})
    client.databases.retrieve = answer("databases.retrieve", {"data_sources": [{"id": "ds1"}]})
    client.data_sources.retrieve = answer("data_sources.retrieve", {"properties": columns})
    client.data_sources.update = answer("data_sources.update", {})
    client.data_sources.query = answer("data_sources.query", {"results": []})
    return client


@pytest.fixture
def stage(ws: Workspace, tmp_path: Path) -> Stage:
    """The harness workspace, with every outside effect recorded and no Adobe, Notion, git or wait."""
    import openpyxl
    import requests

    from aa_auto_sdr.api.client import AaClient
    from aa_auto_sdr.core import colors

    self = Stage(ws, tmp_path)
    patch = ws.monkeypatch
    book = openpyxl.Workbook()
    book.create_sheet("Glossary")
    book.save(tmp_path / "template.xlsx")
    (tmp_path / "policy.json").write_text('{"fail_on_quality": "INFO"}', encoding="utf-8")
    pages = json.dumps({RSID: {"current": "page0", "superseded": ["old1"]}})
    for folder in (ws.root, Path(ws.files["sdr"]).parent):
        (folder / ".notion_pages.json").write_text(pages, encoding="utf-8")
    patch.setenv("NOTION_REGISTRY_DATABASE_ID", "db0")
    _change_older_snapshot(Path(ws.files["snap_old"]))
    suites = [_with_more_rows(raw_suite(rsid)) for rsid in (RSID, RSID_2)]
    suites[1]["report_suite"]["name"] = "Aaa Stage"
    for name, method in vars(fake_handle(suites))["_mock_children"].items():
        getattr(ws.handle, name).side_effect = method.side_effect
    ws.files |= {"template": str(tmp_path / "template.xlsx"), "policy": str(tmp_path / "policy.json")}

    sign_in = AaClient.from_credentials

    def from_credentials(creds: Any, **kwargs: Any) -> AaClient:
        self.clients += 1
        self.trace.append(f"sign in {creds.source} {kwargs.get('retry_policy')}")
        return sign_in(creds, **kwargs)

    patch.setattr(AaClient, "from_credentials", from_credentials)
    resolve = credentials.resolve

    def resolved(**kwargs: Any) -> Any:
        """--validate-config does not say which credentials it checked, so note it."""
        creds = resolve(**kwargs)
        self.trace.append(f"credentials from {creds.source}")
        return creds

    patch.setattr(credentials, "resolve", resolved)
    for name in ("getReportSuites", "getVirtualReportSuites"):
        method = getattr(ws.handle, name)

        def flaky(*args: Any, _real: Any = method.side_effect, **kwargs: Any) -> Any:
            if self._failed < self.failures:
                self._failed += 1
                raise requests.exceptions.ConnectionError("made-up outage")
            return _real(*args, **kwargs)

        method.side_effect = flaky

    def notion(**_kwargs: Any) -> Any:
        self.clients += 1
        return _notion_client(self)

    patch.setattr("notion_client.Client", notion)

    def process(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.trace.append(f"process {args}")
        return subprocess.CompletedProcess(args, 1 if "diff" in args else 0, "abc123\n", "")

    patch.setattr(subprocess, "run", process)

    def nap(seconds: float) -> None:
        """Refuses what the real time.sleep refuses. It overflows near 1e10 seconds."""
        if math.isnan(seconds) or seconds < 0:
            raise ValueError(f"sleep length must be a non-negative number, got {seconds}")
        if seconds > 9e9:
            raise OverflowError("timestamp out of range for platform time_t")
        self.trace.append(f"sleep {seconds}")

    patch.setattr("time.sleep", nap)

    metrics = ws.handle.getMetrics.side_effect

    def drifting(*args: Any, **kwargs: Any) -> Any:
        """The second cycle of --watch finds a new name and a new description."""
        rows = metrics(*args, **kwargs)
        if self._cycles:
            rows[0]["name"], rows[1]["description"] = "New name", "New description"
        return rows

    ws.handle.getMetrics.side_effect = drifting

    # --watch runs two cycles: its first wait moves the clock, the second one ends the run.
    def wait(_sleeper: object, _seconds: float) -> None:
        self._cycles += 1
        if self._cycles == 2:
            signal.raise_signal(signal.SIGINT)

    patch.setattr("aa_auto_sdr.cli.commands.watch._RealSleeper.sleep", wait)
    patch.setattr(
        "aa_auto_sdr.cli.commands.watch._WallClock.utcnow",
        lambda _clock: datetime.now(UTC) + timedelta(hours=2 * self._cycles),
    )
    patch.setattr(random, "uniform", lambda _low, high: high)
    patch.setattr("aa_auto_sdr.cli.main.build_parser", parser)
    patch.setattr(colors, "_enabled", lambda: not colors._suppressed)  # as on a terminal
    # Log files are not part of the contract, and writing them would be most of the time of a run.
    patch.setattr("aa_auto_sdr.core.logging.RotatingFileHandler", lambda *_args, **_kwargs: logging.NullHandler())
    patch.setattr("aa_auto_sdr.core.logging._dep_summary", lambda: "")
    self.remember()
    return self
