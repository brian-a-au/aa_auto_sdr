"""One suite gives the same result in every mode, and every suite is counted once.

The surfaces come from the code: the options are the parameters of
`generate.run` and `batch.run`, the errors are the subclasses of
`AaAutoSdrError`, the result fields are the fields of the result dataclasses,
and the commands are the actions of the parser."""

from __future__ import annotations

import copy
import dataclasses
import errno
import functools
import importlib
import inspect
import itertools
import json
import logging
import os
import pkgutil
import re
import string
import threading
import typing
from collections import deque
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

import aa_auto_sdr
from aa_auto_sdr.api.cache import ValidationCache
from aa_auto_sdr.cli import main as cli_main
from aa_auto_sdr.cli.commands import batch, generate
from aa_auto_sdr.core import exceptions, run_summary
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output import registry
from aa_auto_sdr.pipeline import batch as batch_runner
from aa_auto_sdr.pipeline import models, single, workers
from aa_auto_sdr.pipeline.models import RunResult
from aa_auto_sdr.sdr import quality
from aa_auto_sdr.sdr.document import SdrDocument
from aa_auto_sdr.snapshot.git import GitOpResult
from tests.contracts._harness import ACTIONS, CLIENT_ACTIONS, RSID, RSID_2, Result, Workspace, fake_handle, raw_suite
from tests.contracts._notion import NotionServer, connect

RSID_3 = "demo.test"
NAME = "Demo Production"  # the name of RSID in the fixture

# One command line for each option of `generate.run` and `batch.run`.
OPTIONS: dict[str, tuple[str, ...]] = {
    "profile": ("--profile", "prod"),
    "snapshot": ("--snapshot",),
    "auto_snapshot": ("--auto-snapshot",),
    "auto_prune": ("--snapshot", "--auto-prune", "--keep-last", "1"),
    "keep_last": ("--snapshot", "--auto-prune", "--keep-last", "2"),
    "keep_since": ("--snapshot", "--auto-prune", "--keep-since", "1d"),
    "metrics_only": ("--metrics-only", "--snapshot"),
    "dimensions_only": ("--dimensions-only", "--snapshot"),
    "open_after": ("--open",),
    "assume_yes": ("--yes",),
    "show_timings": ("--show-timings",),
    "retry_policy": ("--max-retries", "1"),
    "audit_naming": ("--audit-naming", "--snapshot"),
    "flag_stale": ("--flag-stale", "--snapshot"),
    "name_match": ("--name-match", "exact"),
    "fail_on_quality": ("--fail-on-quality", "low", "--snapshot"),
    "quality_report": ("--quality-report", "json"),
    "quality_rules": ("--quality-policy", "{policy}", "--fail-on-quality", "low"),
    "git_commit": ("--git-commit",),
    "git_push": ("--git-commit", "--git-push"),
    "git_message": ("--git-commit", "--git-message", "text"),
    "template_path": ("--format", "all", "--template", "{template}"),
    "template_organization": ("--format", "all", "--template", "{template}", "--template-organization", "Org"),
    "snapshot_dir": ("--snapshot",),
}
BATCH_OPTIONS: dict[str, tuple[str, ...]] = {
    "workers": ("--workers", "2"),
    "fail_fast": ("--fail-fast",),
    "enable_cache": ("--enable-cache", "--audit-naming"),
    "clear_cache": ("--enable-cache", "--clear-cache"),
    "cache_ttl": ("--enable-cache", "--cache-ttl", "5"),
    "cache_size": ("--enable-cache", "--cache-size", "5"),
    "sample_size": ("--sample", "1", "--sample-seed", "7"),
    "sample_seed": ("--sample", "2", "--sample-seed", "3"),
    "sample_stratified": ("--sample", "1", "--sample-seed", "7", "--sample-stratified"),
}
NOT_SWEPT = {
    "rsid": "the identifier; every run gives one",
    "rsids": "the identifiers; every run gives them",
    "output_dir": "every run sets it",
    "format_name": "the formats have their own loop",
    "run_summary_json": "every run sets it",
    "dry_run": "the preview has its own test",
    "notion_force_new": "needs a Notion account",
    "notion_registry_database": "needs a Notion account",
    "no_notion_registry": "needs a Notion account",
    "notion_company": "needs a Notion account",
}
# A stdout run has no place for these.
STDOUT_REFUSES = {
    "quality_report": "the report is a file",
    "template_path": "a workbook cannot go to stdout",
    "template_organization": "a workbook cannot go to stdout",
}

_TIME = re.compile(r"\d{4}-?\d\d-?\d\dT\d\d[-:]?\d\d[-:]?\d\d(\.\d+)?([+-]\d\d[-:]\d\d|Z)?")
_MADE_AT_RENDER = ("captured_at", "rendered_at", "rendered_by_tool_version")


def _suite(rsid: str) -> dict[str, Any]:
    raw = raw_suite(rsid)
    raw["report_suite"]["name"] = NAME if rsid == RSID else f"Suite {rsid}"
    return raw


@pytest.fixture
def three(ws: Workspace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Workspace:
    """The workspace with three suites, a policy, a template, and no real git or file opener."""
    from openpyxl import Workbook

    for name, child in fake_handle([_suite(r) for r in (RSID, RSID_2, RSID_3)])._mock_children.items():
        getattr(ws.handle, name).side_effect = child.side_effect
    policy, template = tmp_path / "policy.json", tmp_path / "template.xlsx"
    policy.write_text(json.dumps({"naming": {"metrics": {"case": "snake_case"}}}), encoding="utf-8")
    Workbook().save(template)
    ws.files.update(policy=str(policy), template=str(template))
    monkeypatch.setattr("aa_auto_sdr.core._open.os_open", lambda _path: None)
    monkeypatch.setattr(
        "aa_auto_sdr.snapshot.git.git_commit_snapshot",
        lambda *_a, push, **_k: GitOpResult(ok=True, committed=True, pushed=push, commit_sha="abc"),
    )
    return ws


@dataclasses.dataclass
class Outcome:
    """What one generating run left behind, with the times and the folder names taken out."""

    result: Result
    summary: dict[str, Any]
    docs: dict[str, Any]
    snapshots: dict[str, Any]
    files: set[str]

    @property
    def rows(self) -> dict[str, Any]:
        rows = {row["rsid"]: row for row in self.summary["rsids"]}
        assert len(rows) == len(self.summary["rsids"]), f"a suite has two rows in the run summary: {self.result}"
        return rows


def _plain(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if key not in _MADE_AT_RENDER}


class Runs:
    """Runs the CLI, each time in new output and snapshot folders."""

    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.number = itertools.count()
        self.last = Path()

    def __call__(self, identifiers: list[str], *options: str, stdout: bool = False) -> Outcome:
        self.last = root = self.ws.root / f"run{next(self.number)}"
        out, store, summary = root / "out", root / "store", root / "summary.json"
        root.mkdir()
        given = [self.ws.files[o[1:-1]] if o.startswith("{") else o for o in options]
        formats = [] if "--format" in given else ["--format", "json"]
        target = ["--output", "-"] if stdout else ["--output-dir", str(out)]
        end = ["--snapshot-dir", str(store), "--run-summary-json", str(summary)]
        result = self.ws.run([*identifiers, *formats, *given, *target, *end])

        def tidy(value: Any) -> Any:
            if isinstance(value, dict):
                return {key: tidy(item) for key, item in value.items()}
            if isinstance(value, list):
                return [tidy(item) for item in value]
            if not isinstance(value, str):
                return value
            for folder, name in ((out, "out"), (store, "store")):
                value = value.replace(str(folder), name)
            return _TIME.sub("<time>", value).replace("\\", "/")

        docs: dict[str, Any] = {}
        if stdout and result.out:
            doc = json.loads(result.out)
            docs[doc["report_suite"]["rsid"]] = _plain(doc)
        for path in sorted(out.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            if "report_suite" in doc and "components" not in doc:
                docs[path.stem] = _plain(doc)
        written = [p for folder in (out, store) if folder.is_dir() for p in folder.rglob("*") if p.is_file()]
        return Outcome(
            result=result,
            summary=tidy(json.loads(summary.read_text(encoding="utf-8"))) if summary.is_file() else {"rsids": []},
            docs=docs,
            snapshots={p.parent.name: _plain(json.loads(p.read_text(encoding="utf-8"))) for p in store.rglob("*.json")},
            files={tidy(str(p)) for p in written},
        )


def _of(outcome: Outcome, rsid: str) -> dict[str, Any]:
    """All that a run says about one suite."""
    return {
        "exit code": outcome.result.code,
        "document": outcome.docs.get(rsid),
        "snapshot": outcome.snapshots.get(rsid),
        "summary row": outcome.rows.get(rsid),
        "files": {f for f in outcome.files if rsid in f},
    }


def _differences(label: str, expected: Any, got: Any) -> list[str]:
    """One line for each value that differs, with the path to it."""
    if isinstance(expected, dict) and isinstance(got, dict):
        keys = sorted(expected.keys() | got.keys())
        return [line for k in keys for line in _differences(f"{label} > {k}", expected.get(k), got.get(k))]
    return [] if expected == got else [f"{label}: {str(got)[:200]} instead of {str(expected)[:200]}"]


def test_every_option_has_a_command_line() -> None:
    """A new option of a single run or a batch joins the tests below, or gets a reason not to."""
    shared = set(inspect.signature(generate.run).parameters)
    batch_only = set(inspect.signature(batch.run).parameters) - shared
    assert (set(OPTIONS) | set(BATCH_OPTIONS)) & set(NOT_SWEPT) == set()
    assert shared - set(NOT_SWEPT) == set(OPTIONS), "add the new option to OPTIONS, or to NOT_SWEPT with a reason"
    assert batch_only - set(NOT_SWEPT) == set(BATCH_OPTIONS), "add the new option to BATCH_OPTIONS or NOT_SWEPT"


def test_every_mode_gives_the_same_result_for_a_suite(three: Workspace) -> None:
    """A single run, a batch, a parallel batch, stdout and --render-from agree, for every option."""
    run, problems, seen_stdout = Runs(three), [], 0
    for option, argv in {"no option": (), **OPTIONS}.items():
        expected = run([RSID], *argv)
        saved = run.last
        one = _of(expected, RSID)
        assert one["document"], expected.result
        assert one["summary row"], expected.result
        # Not one["exit code"] == 0: a quality gate may close, and then it must close in every mode.
        for mode, identifiers, more in (
            ("batch of one", ["--batch", RSID], ()),
            ("batch of two", ["--batch", RSID, RSID_2], ()),
            ("parallel batch", ["--batch", RSID_2, RSID], ("--workers", "2")),
        ):
            problems += _differences(f"{option}, {mode}", one, _of(run(identifiers, *argv, *more), RSID))

        piped = run([RSID], *argv, stdout=True)
        if option in STDOUT_REFUSES:
            assert piped.result.code != 0, f"{option} works with --output - now: remove it from STDOUT_REFUSES"
        else:
            seen_stdout += 1
            got = _of(piped, RSID)
            # The document is on stdout, so no output path is listed.
            got["summary row"] = {**got["summary row"], "output_paths": one["summary row"]["output_paths"]}
            got["files"] = one["files"]
            problems += _differences(f"{option}, stdout", one, got)

        sources = [saved / "out" / f"{RSID}.json", *(saved / "store").rglob("*.json")]
        for source in sources:
            again = three.run(["--render-from", str(source), "--format", "json", "--output", "-"])
            got = _plain(json.loads(again.out)) if again.code == 0 else {"error": again.err}
            problems += _differences(f"{option}, --render-from {source.parent.name}", one["document"], got)
    assert seen_stdout > len(OPTIONS) / 2
    assert not problems, "the modes differ for the same suite:\n" + "\n".join(problems)


def _planned(result: Result, root: Path) -> set[str]:
    """The paths that a --dry-run preview lists, with the same names as `Outcome.files`."""
    lines = [m[1] for m in re.finditer(r"^  (.+?)(?: \(.*\))?$", result.out, re.MULTILINE)]
    return {_TIME.sub("<time>", Path(line).relative_to(root).as_posix()) for line in lines}


def test_the_dry_run_lists_what_the_real_run_writes(three: Workspace) -> None:
    """For every option and every format, --dry-run writes nothing and names the files of the real run."""
    run, problems = Runs(three), []
    formats = sorted((registry._CONCRETE | set(registry._ALIASES)) - {"notion", "excel-template"})
    cases = {**OPTIONS, **BATCH_OPTIONS, **{f"--format {f}": ("--format", f) for f in formats}}
    for (label, argv), identifiers in itertools.product(cases.items(), ([RSID], ["--batch", RSID, RSID_2, RSID_3])):
        if label in BATCH_OPTIONS and "--batch" not in identifiers:
            continue
        real = run(identifiers, *argv)
        preview = run(identifiers, *argv, "--dry-run")
        if preview.files:
            problems.append(f"{label}: --dry-run wrote {sorted(preview.files)}")
        patterns = {re.escape(p).replace("<component>", r"\w+") for p in _planned(preview.result, run.last)}
        unplanned = {f for f in real.files if not any(re.fullmatch(p, f) for p in patterns)}
        missing = {p for p in patterns if not any(re.fullmatch(p, f) for f in real.files)}
        if unplanned or missing or not real.files:
            problems.append(f"{label}: not in the preview: {sorted(unplanned)}; never written: {sorted(missing)}")
        problems += _differences(f"{label}, suites in the run summary", sorted(real.rows), sorted(preview.rows))
        for key in ("sampled", "sample_size", "sample_seed", "sample_strategy", "total_available"):
            problems += _differences(f"{label}, {key}", real.summary[key], preview.summary[key])
    assert not problems, "the preview does not match the real run:\n" + "\n".join(problems)


def _errors() -> list[Exception]:
    """One of each error class of the tool, and the plain errors that a file write can raise."""
    classes = [c for c in vars(exceptions).values() if isinstance(c, type) and issubclass(c, exceptions.AaAutoSdrError)]
    assert len(classes) > 10
    return [c("no", []) if c is exceptions.AmbiguousMatchError else c("no") for c in classes]


def test_one_failure_gives_the_same_exit_code_in_every_mode(three: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every error, in the fetch and in the snapshot save, ends each mode with one code and one failed row."""
    from aa_auto_sdr.snapshot import store

    places: dict[str, tuple[Any, str, list[Exception]]] = {
        "fetch": (batch.fetch, "fetch_metrics", _errors()),
        "snapshot save": (store, "write_json", [OSError("full"), ValueError("bad text"), exceptions.OutputError("no")]),
    }
    run, problems = Runs(three), []
    for place, (module, name, errors) in places.items():
        for error in errors:

            def fail(*_a: Any, _error: Exception = error, **_k: Any) -> None:
                raise _error

            with monkeypatch.context() as patch:
                patch.setattr(module, name, fail)
                outcomes = {
                    "single run": run([RSID], "--snapshot"),
                    "batch of one": run(["--batch", RSID], "--snapshot"),
                    "parallel batch": run(["--batch", RSID, RSID_2], "--snapshot", "--workers", "2"),
                    "stdout": run([RSID], "--snapshot", stdout=True),
                }
            code = outcomes["single run"].result.code
            for mode, outcome in outcomes.items():
                label = f"{type(error).__name__} in the {place}, {mode}"
                if outcome.result.escaped:
                    problems.append(f"{label}: ends with a traceback: {outcome.result.escaped!r}")
                elif outcome.result.code != code or code == 0:
                    problems.append(f"{label}: exit code {outcome.result.code}, single run {code}")
                elif outcome.rows.get(RSID, {}).get("succeeded") is not False:
                    problems.append(f"{label}: no failed row in the run summary")
    assert not problems, "one failure, different results:\n" + "\n".join(problems)


def _codes(outcome: Outcome) -> Any:
    """Exit code, and for each suite whether it succeeded."""
    return outcome.result.code, {rsid: row["succeeded"] for rsid, row in outcome.rows.items()}


def test_a_dry_run_ends_as_the_real_run_when_a_name_is_not_found(
    three: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every error of the lookup gives --dry-run the exit code and the rows of the real run.

    When no suite is left to generate, the code is the one that a single run gives for that error."""
    lookup = batch.fetch.resolve_rsid
    problems, codes = [], set()
    run = Runs(three)
    for error in _errors():

        def resolve(client: Any, identifier: str, _error: Exception = error, **kwargs: Any) -> Any:
            if identifier.startswith("bad"):
                raise _error
            return lookup(client, identifier, **kwargs)

        monkeypatch.setattr(batch.fetch, "resolve_rsid", resolve)
        single_code = run(["bad"]).result.code
        codes.add(single_code)
        for only_bad, argv in (
            (True, ["bad"]),
            (True, ["--batch", "bad", "bad2"]),
            (True, ["--batch", "bad", RSID, RSID_2, "--fail-fast"]),
            (False, ["--batch", RSID, "bad"]),
        ):
            real, preview = _codes(run(argv)), _codes(run(argv, "--dry-run"))
            label = f"{type(error).__name__}: {' '.join(argv)}"
            if real != preview:
                problems.append(f"{label}: --dry-run gives {preview}, the real run {real}")
            if real[0] == 0 or (only_bad and real[0] != single_code):
                problems.append(f"{label}: exit code {real[0]}, a single run gives {single_code}")
    assert len(codes) > 4, codes
    assert not problems, "the preview and the real run must share the exit code:\n" + "\n".join(problems)


# How the suite at each place of a batch fails. Each code is a different one.
FAILS_WITH = [exceptions.ApiError("no"), exceptions.OutputError("no"), exceptions.ConfigError("no")]


def test_the_rows_and_the_exit_code_of_a_batch_match_what_ran(
    three: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For every mix of suites that work, fail, or are not found: one row for each, a suite with files succeeded,
    only a suite that never ran is cancelled, and the exit code is the one of a real failure.

    In a parallel batch the first failure comes while the other workers are still busy."""
    suites = (RSID, RSID_2, RSID_3)
    run, problems = Runs(three), []
    seen = {"cases": 0, "finished after a failure": 0, "cancelled": 0, "all failed": 0}
    fetch_metrics, tell = batch.fetch.fetch_metrics, batch._on_failure
    for mix, workers_count, fail_fast in itertools.product(
        itertools.product(("works", "fails", "not found"), repeat=len(suites)), (1, 2, 3), (False, True)
    ):
        names = [
            r if kind != "not found" else f"unknown{i}" for i, (r, kind) in enumerate(zip(suites, mix, strict=True))
        ]
        errors = {r: e for r, kind, e in zip(suites, mix, FAILS_WITH, strict=True) if kind == "fails"}
        # With --fail-fast, no name after an unknown one is looked up.
        found = list((itertools.takewhile if fail_fast else filter)(suites.__contains__, names))
        # These start together. All but the first that fails wait until its failure is reported.
        together = found[:workers_count]
        first = next((r for r in together if r in errors), None)
        started: list[str] = []
        reported: list[str] = []
        failure_seen = threading.Event()

        def work(client: Any, rsid: str, _case: Any = (errors, together, first, started, failure_seen)) -> Any:
            errors, together, first, started, failure_seen = _case
            started.append(rsid)
            if first and rsid in together and rsid != first:
                assert failure_seen.wait(20)
            if rsid in errors:
                raise errors[rsid]
            return fetch_metrics(client, rsid)

        def report(i: int, total: int, rsid: str, message: str, _case: Any = (reported, failure_seen)) -> None:
            _case[0].append(rsid)
            _case[1].set()
            tell(i, total, rsid, message)

        monkeypatch.setattr(batch.fetch, "fetch_metrics", work)
        monkeypatch.setattr(batch, "_on_failure", report)
        outcome = run(["--batch", *names], "--workers", str(workers_count), *(["--fail-fast"] if fail_fast else []))

        rows = outcome.rows
        good = {rsid for rsid, row in rows.items() if row["succeeded"]}
        cancelled = {rsid for rsid, row in rows.items() if (row["error"] or "").startswith("CancelledError")}
        failed_codes = {int(errors[r].exit_code) for r in started if r in errors}
        failed_codes |= {int(ExitCode.NOT_FOUND) for r in rows if r.startswith("unknown") and r not in cancelled}
        expected = {0} if len(good) == len(names) else {int(ExitCode.PARTIAL_SUCCESS)} if good else failed_codes
        checks = {
            f"rows for {sorted(rows)}": sorted(rows) == sorted(names),
            f"succeeded: {sorted(good)}": good == {r for r in suites if any(r in f for f in outcome.files)},
            f"cancelled: {sorted(cancelled)}, started: {started}": not cancelled & set(started),
            f"failures told to the user: {reported}": sorted(reported) == sorted(r for r in started if r in errors),
            f"exit code {outcome.result.code}, not in {expected}": outcome.result.code in expected,
        }
        label = f"{dict(zip(names, mix, strict=True))}, {workers_count} workers, fail-fast {fail_fast}"
        problems += [f"{label}: {text}" for text, ok in checks.items() if not ok]
        seen["cases"] += 1
        seen["finished after a failure"] += bool(fail_fast and first and good & set(together))
        seen["cancelled"] += bool(cancelled)
        seen["all failed"] += bool(cancelled and not good)
    assert not problems, "the batch reports something else than what ran:\n" + "\n".join(problems[:12])
    assert min(seen.values()) > 5, seen


# --- Every field of a result is filled --------------------------------------

# (mode, class, field): why no run in this mode can fill the field.
NEVER_FILLED = {
    **{
        (mode, "RunSummary", name): "only a batch can take a sample"
        for mode in ("single run", "stdout")
        for name in ("sampled", "sample_size", "sample_seed", "sample_strategy", "total_available")
    },
    ("stdout", "PerRsidResult", "output_paths"): "the document is on stdout",
    ("single run", "RunResult", "duration_seconds"): "only the batch banner shows it",
    **{
        (mode, "RunResult", "error"): "a suite that fails raises, or is a BatchFailure"
        for mode in ("single run", "batch", "parallel batch")
    },
}


def _result_classes() -> dict[str, type]:
    """The dataclasses that carry the result of a run, by name."""
    return {
        name: value
        for module in (models, run_summary)
        for name, value in vars(module).items()
        if dataclasses.is_dataclass(value) and isinstance(value, type) and value.__module__ == module.__name__
    }


def _is_default(field: dataclasses.Field[Any], value: Any) -> bool:
    if field.default is not dataclasses.MISSING:
        return bool(value == field.default)
    return not value  # a list, or a required field: empty counts as not filled


def test_every_result_field_is_filled_in_every_mode(three: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    """A field that no run of a mode fills reports nothing: fill it there, or say in NEVER_FILLED why not."""
    made: list[Any] = []
    for cls in _result_classes().values():

        def record(self: Any, *args: Any, _init: Callable[..., None] = cls.__init__, **kwargs: Any) -> None:
            _init(self, *args, **kwargs)
            made.append(self)

        monkeypatch.setattr(cls, "__init__", record)

    full = ["--profile", "prod", "--snapshot", "--git-commit", "--fail-on-quality", "low", "--show-timings"]
    sample = ["--sample", "3", "--sample-seed", "7", "--quality-report", "json"]
    several = ["--batch", RSID, RSID_2, RSID_3, "demo.extra"]
    extra = [_suite(r) for r in (RSID, RSID_2, RSID_3, "demo.extra")]
    for name, child in fake_handle(extra)._mock_children.items():
        getattr(three.handle, name).side_effect = child.side_effect
    run, filled, used = Runs(three), set(), set()
    modes: dict[str, Callable[..., Outcome]] = {
        "single run": lambda: run([RSID], *full, "--quality-report", "json"),
        "stdout": lambda: run([RSID], *full, stdout=True),
        "batch": lambda: run(several, *full, *sample),
        "parallel batch": lambda: run(several, *full, *sample, "--workers", "2"),
    }
    healthy = three.handle.getSegments.side_effect
    for mode, start in modes.items():
        for fault in (healthy, ValueError("no")):
            three.handle.getSegments.side_effect = fault
            made.clear()
            assert start().result.escaped is None
            for result in made:
                name = type(result).__name__
                used.add((mode, name))
                filled |= {
                    (mode, name, f.name)
                    for f in dataclasses.fields(result)
                    if not _is_default(f, getattr(result, f.name))
                }
    classes = _result_classes()
    assert {name for _mode, name in used} == set(classes), "a result class is not used by any mode"
    wanted = {(mode, name, f.name) for mode, name in used for f in dataclasses.fields(classes[name])}
    assert wanted - filled == set(NEVER_FILLED), (
        "fields that no run fills: set them where the result is made, or add a reason to NEVER_FILLED. "
        "An entry of NEVER_FILLED that is filled now must go."
    )


# --- Repeated identifiers ---------------------------------------------------


def _visible(ws: Workspace, argv: list[str], store: Path) -> tuple[Any, ...]:
    """Exit code, output without times and sizes, and the files written, for one run. Removes the files.

    An Excel file holds the time of its creation, so its compressed size differs by some bytes between runs.
    """
    before = {p for p in ws.root.parent.rglob("*") if p.is_file()}
    result = ws.run([*argv, "--snapshot-dir", str(store)])
    assert result.escaped is None, result
    out = result.out.replace(str(store), "").replace(store.as_posix(), "")
    out = re.sub(r"\d+\.\d+(s| RSes/second)", "<duration>", _TIME.sub("<time>", out))
    out = re.sub(r"\b\d+(\.\d+)? (B|KB|MB)\b", "<size>", out)
    new = {p for p in ws.root.parent.rglob("*") if p.is_file() and p.suffix != ".log"} - before
    for path in new:
        path.unlink()
    return result.code, out, sorted(_TIME.sub("<time>", p.name) for p in new)


def test_a_repeated_suite_counts_once_in_every_command(three: Workspace) -> None:
    """Each command that takes several suites gives the same result when one is repeated, by RSID or by name."""
    several, by_name, problems = set(), set(), []
    number = itertools.count()
    history = Path(three.files["store"])
    for name, action in ACTIONS.items():
        if RSID not in action.argv or action.notion:
            continue
        at = action.argv.index(RSID)
        rest = [t for t in action.argv[at + 1 :] if t != RSID_2 and not t.startswith("{") and t != "--snapshot-dir"]
        for formats in ([], ["--format", "json"]):

            def visible(
                *suites: str, _a: Any = (action.argv[:at], rest, formats), _name: str = name
            ) -> tuple[Any, ...]:
                before, after, formats = _a
                store = three.root / f"store{next(number)}"
                if _name in ("compare_with_prev", "trending_window"):  # they read the saved history
                    store = history
                return _visible(three, [*before, *suites, *after, *formats], store)

            one, two = visible(RSID), visible(RSID, RSID_2)
            if two[0] == 2 or one == two:
                continue  # the command takes one suite
            several.add(name)
            repeats = [(two, (RSID, RSID_2, RSID)), (two, (RSID, RSID, RSID_2, RSID_2)), (one, (RSID, RSID))]
            if visible(NAME) == one:
                by_name.add(name)
                repeats += [(two, (RSID, NAME, RSID_2)), (two, (RSID, RSID_2, NAME))]
            problems += [
                f"{name} {' '.join(formats)} {suites}:\n   {got}\n   instead of {expected}"
                for expected, suites in repeats
                if (got := visible(*suites)) != expected
            ]
    assert {"auto_batch", "batch", "watch", "stats", "inventory_summary"} <= several, several
    assert {"stats", "inventory_summary"} <= by_name, by_name
    assert not problems, "a suite given twice must count once (list(dict.fromkeys(...)) on RSIDs):\n" + "\n".join(
        problems
    )


# --diff prints a plain line, and the combined JSON of several suites has the JSON error of a pipe.
JSON_FOR_SEVERAL = [("compare_with_prev", ["json"])]


def test_a_failed_write_looks_the_same_for_one_suite_and_for_two(three: Workspace) -> None:
    """The exit code and the form of the error (JSON or a plain line) do not depend on the number of suites."""
    problems, failed = [], set()
    blocked = Path(three.files["creds"]) / "report"  # its folder is a file
    for name, action in ACTIONS.items():
        if RSID not in action.argv or action.notion:
            continue
        at, end = action.argv.index(RSID), ("--snapshot-dir", three.files["store"], "--output", str(blocked))
        rest = [t for t in action.argv[at + 1 :] if t != RSID_2 and not t.startswith("{") and t != "--snapshot-dir"]
        for fmt in ([], *(["--format", f] for f in ("json", "csv", "markdown", "console"))):
            forms = []
            for suites in ([RSID], [RSID, RSID_2]):
                result = three.run([*action.argv[:at], *suites, *rest, *fmt, *end])
                forms.append((result.code, result.escaped, bool(re.search(r"^\{", result.err, re.MULTILINE))))
            if forms[1][0] == 2:
                continue  # the command takes one suite, or no such output
            if forms[0][0] != 0:  # some commands write into --output-dir only
                failed.add(name)
            if (forms[0] != forms[1]) != ((name, fmt[1:]) in JSON_FOR_SEVERAL):
                problems.append(
                    f"{name} {' '.join(fmt)}: (code, traceback, JSON) is {forms[0]} for one, {forms[1]} for two"
                )
    assert {"compare_with_prev", "trending_window"} <= failed, failed
    assert not problems, "one failure, two forms:\n" + "\n".join(problems)


# Families for which Adobe sends an id several times by design. The fetcher folds these, for every command.
# A repeat in another family is not expected; the builder drops it from the document.
REPEATED_BY_DESIGN = {"classification_datasets": "one row for each pair of dataset and metric"}


def test_a_component_that_adobe_sends_twice_counts_once(three: Workspace) -> None:
    """Repeated and reordered rows in an answer of Adobe change no document, and no listing or count
    of a family in REPEATED_BY_DESIGN."""
    run = Runs(three)

    def repeat(families: Collection[str]) -> None:
        raws = [_suite(r) for r in (RSID, RSID_2, RSID_3)]
        for raw, name in itertools.product(raws, families):
            raw[name] = [*reversed(copy.deepcopy(raw[name])), *raw[name]]
        for name, child in fake_handle(raws)._mock_children.items():
            getattr(three.handle, name).side_effect = child.side_effect

    def listings() -> dict[str, list[str]]:
        names = [n for n in CLIENT_ACTIONS if n.startswith("list_") or n in ("stats", "inventory_summary")]
        assert len(names) > 6
        return {name: sorted(three.action(name).out.splitlines()) for name in [*names, "describe_reportsuite"]}

    families = [name for name, rows in _suite(RSID).items() if isinstance(rows, list)]
    assert len(families) >= 6, families
    document, listed = run([RSID]).docs[RSID], listings()
    repeat(families)
    problems = _differences("document", document, run([RSID]).docs[RSID])
    repeat(REPEATED_BY_DESIGN)
    problems += _differences("listing", listed, listings())
    assert not problems, "give each id one row, and sort the rows, in api/fetch.py:\n" + "\n".join(problems)


def test_a_batch_reports_each_suite_once(three: Workspace) -> None:
    """For every short list of an RSID, its name, another RSID and an unknown name: the same rows and
    the same exit code as the list with each suite once, also with --fail-fast, --sample and --dry-run."""
    run, problems, cases = Runs(three), [], 0
    alias = {NAME: RSID}
    lists = [seq for n in (2, 3) for seq in itertools.product((RSID, NAME, RSID_2, "unknown"), repeat=n)]
    modes = {
        "": (),
        "--fail-fast --dry-run": ("--fail-fast", "--dry-run"),
        "--sample 1": ("--sample", "1", "--sample-seed", "1", "--dry-run"),
    }

    def seen(outcome: Outcome) -> Any:
        rows = [(alias.get(r["rsid"], r["rsid"]), r["succeeded"], r["error"]) for r in outcome.summary["rsids"]]
        return outcome.result.code, rows, outcome.summary["total_available"]

    for label, options in modes.items():
        known: dict[tuple[str, ...], Any] = {}
        for seq in lists:
            once = tuple(dict.fromkeys(alias.get(i, i) for i in seq))
            if once not in known:
                known[once] = seen(run(["--batch", *once], *options))
            if seq == once:
                continue
            cases += 1
            got = seen(run(["--batch", *seq], *options))
            if got != known[once]:
                problems.append(f"--batch {seq} {label}: {got}\n   instead of {known[once]}")
    assert cases > 100
    assert not problems, "each suite must have one row in a batch:\n" + "\n".join(problems[:12])


# --- Order and faults in the batch runners ----------------------------------

SUITES = [f"rs{n}" for n in range(8)]
WORKERS = 2


class _Pool(ThreadPoolExecutor):
    """A thread pool that tells the held suites when the batch waits for its end."""

    closing: threading.Event

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.closing.set()
        super().shutdown(wait, cancel_futures=cancel_futures)


@pytest.fixture
def batch_of(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Callable[..., Any]]:
    """Runs `run_batch` with a given function in place of the work for one suite."""
    from datetime import UTC, datetime

    def start(work: Callable[[str], None], *, suites: list[str], workers_count: int, fail_fast: bool = False) -> Any:
        def run_one(*, rsid: str, **_kwargs: Any) -> RunResult:
            work(rsid)
            return RunResult(rsid=rsid, success=True)

        monkeypatch.setattr(batch_runner, "run_single", run_one)
        monkeypatch.setattr(single, "run_single", run_one)
        return batch_runner.run_batch(
            client=MagicMock(),
            rsids=suites,
            formats=["json"],
            output_dir=tmp_path,
            captured_at=datetime(2026, 1, 1, tzinfo=UTC),
            tool_version="0",
            workers=workers_count,
            fail_fast=fail_fast,
        )

    return start


def test_results_keep_the_input_order_when_suites_finish_in_reverse(batch_of: Callable[..., Any]) -> None:
    """A parallel batch gives the lists of a sequential one, although the last suite finishes first."""
    suites = SUITES[:4]
    for bad in itertools.chain.from_iterable(itertools.combinations(suites, n) for n in range(5)):
        finished = {rsid: threading.Event() for rsid in [*suites, "none"]}
        finished["none"].set()
        after = dict(itertools.pairwise([*suites, "none"]))

        def work(rsid: str, _bad: Any = bad, _finished: Any = finished, _after: Any = after) -> None:
            assert _finished[_after[rsid]].wait(20)
            _finished[rsid].set()
            if rsid in _bad:
                raise exceptions.ApiError(rsid) if rsid in suites[:2] else exceptions.OutputError(rsid)

        parallel = batch_of(work, suites=suites, workers_count=4)
        for event in finished.values():
            event.set()
        sequential = batch_of(work, suites=suites, workers_count=1)
        for part in ("successes", "failures"):
            rows = [
                [dataclasses.replace(r, duration_seconds=0) if part == "successes" else r for r in getattr(b, part)]
                for b in (parallel, sequential)
            ]
            assert rows[0] == rows[1], f"{part} of a parallel batch are not in input order; sort them by submission"


FAULTS = [KeyboardInterrupt(), SystemExit(3), RuntimeError("x"), OSError("x"), exceptions.ApiError("x")]


@pytest.mark.parametrize("fail_fast", [False, True], ids=["continue", "fail-fast"])
@pytest.mark.parametrize("workers_count", [1, WORKERS], ids=["sequential", "parallel"])
def test_a_fault_in_one_suite_leaves_no_suite_running_or_uncounted(
    batch_of: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, workers_count: int, fail_fast: bool
) -> None:
    """An unexpected error stops the batch before the queued suites start. After a typed error
    each suite has exactly one row, and a suite that never ran is a cancelled one."""
    for fault, position in itertools.product(FAULTS, (0, len(SUITES) // 2, len(SUITES) - 1)):
        label = f"{type(fault).__name__} in suite {position + 1} of {len(SUITES)}"
        started: list[str] = []
        closing = threading.Event()
        monkeypatch.setattr(_Pool, "closing", closing, raising=False)
        monkeypatch.setattr(workers, "ThreadPoolExecutor", _Pool)
        typed = isinstance(fault, exceptions.AaAutoSdrError)

        def work(rsid: str, _case: Any = (fault, position, started, closing, typed)) -> None:
            fault, position, started, closing, typed = _case
            started.append(rsid)
            if rsid == SUITES[position]:
                raise fault
            if rsid > SUITES[position] and not typed:
                # Hold a later suite until the batch has cancelled the queue, or has failed to do so.
                closing.wait(20)

        if not typed:
            with pytest.raises(type(fault)):
                batch_of(work, suites=SUITES, workers_count=workers_count, fail_fast=fail_fast)
            extra = 0 if workers_count == 1 else workers_count
            assert len(started) <= position + 1 + extra, (
                f"{label}: {started} started. Cancel the pending futures on BaseException before the pool closes."
            )
            continue

        result = batch_of(work, suites=SUITES, workers_count=workers_count, fail_fast=fail_fast)
        rows = [r.rsid for r in [*result.successes, *result.failures]]
        assert sorted(rows) == SUITES, f"{label}: each suite needs exactly one row, got {rows}"
        cancelled = {f.rsid for f in result.failures if f.error_type == "CancelledError"}
        assert set(SUITES) - set(started) == cancelled, f"{label}: only a suite that never ran is cancelled"
        assert [f.rsid for f in result.failures if f.rsid not in cancelled] == [SUITES[position]], label
        if not fail_fast:
            assert cancelled == set(), label
        elif workers_count == 1:
            assert cancelled == set(SUITES[position + 1 :]), label


def test_the_comparison_reports_a_planted_difference() -> None:
    assert _differences("x", {"a": {"b": 1}}, {"a": {"b": 1}}) == []
    assert _differences("x", {"a": {"b": 1}}, {"a": {"c": 1}}) == [
        "x > a > b: None instead of 1",
        "x > a > c: 1 instead of None",
    ]
    path, rows, count = dataclasses.fields(models.RunResult)[-1], *dataclasses.fields(models.BatchResult)[:2]
    assert _is_default(path, None)
    assert not _is_default(path, Path("x"))
    assert _is_default(rows, [])
    assert not _is_default(count, ["x"])


# Kind of failure -> (what is broken in `os`, the path is broken when this is in it, suites that it stops).
DISK_FAULTS = {
    "one suite cannot be written": (("open", "replace"), RSID_2, {RSID_2}),
    "one suite gets no folder": (("mkdir",), RSID_2, {RSID_2}),
    "the output folder cannot be made": (("mkdir",), f"{os.sep}out", {RSID, RSID_2, RSID_3}),
}


def test_a_disk_failure_stops_only_the_suites_whose_files_it_hits(three: Workspace) -> None:
    """An OSError in one suite, at any of its files, is a row of that suite. The rest of the batch goes on."""
    run, problems, broken, os_open = Runs(three), [], set(), os.open
    outputs = [["--format", fmt] for fmt in sorted(registry._CONCRETE - {"notion", "excel-template"})]
    outputs += [["--template", "{template}"], ["--quality-report", "json"], ["--quality-report", "csv"], ["--snapshot"]]
    for output, (fault, (names, part, stopped)), workers_count in itertools.product(
        outputs, DISK_FAULTS.items(), ("1", "2")
    ):
        hits: list[str] = []

        def refusing(real: Callable[..., Any], _case: Any = (part, hits)) -> Callable[..., Any]:
            def call(path: Any, *args: Any, **kwargs: Any) -> Any:
                if _case[0] in str(path) and (real is not os_open or args[0] & os.O_CREAT):
                    _case[1].append(str(path))
                    raise OSError(errno.ENOSPC, "No space left on device", str(path))
                return real(path, *args, **kwargs)

            return call

        with three.monkeypatch.context() as patch:
            for name in names:
                patch.setattr(os, name, refusing(getattr(os, name)))
            outcome = run(["--batch", RSID, RSID_2, RSID_3], "--workers", workers_count, *output)
        if not hits:
            continue  # this output makes no such folder
        broken.add((fault, *output))
        good = {rsid for rsid, row in outcome.rows.items() if row["succeeded"]}
        wanted = ({RSID, RSID_2, RSID_3} - stopped, 14 if len(stopped) == 1 else 15)
        if (good, outcome.result.code) != wanted or len(outcome.rows) != 3 or outcome.result.escaped:
            label = f"{' '.join(output)}, {workers_count} workers, {fault}"
            problems.append(f"{label}: good {sorted(good)}, rows {sorted(outcome.rows)}, code {outcome.result.code}")
    assert len(broken) > len(outputs)
    assert not problems, "turn the OSError into an OutputError where the file is written:\n" + "\n".join(problems)


# --- A cached audit equals a new one -----------------------------------------

# Values for each type of a component field: the first is the normal one.
FIELD_VALUES: dict[str, tuple[Any, ...]] = {
    "str": ("old_report", "", "Page Views", "page_v2"),
    "int": (1, 0),
    "bool": (True, False),
    "list[Any]": ([], ["old"]),
    "dict[str, Any]": ({}, {"standardComponent": True}, {"standardComponent": False}),
}
FAMILIES: dict[str, type] = {
    name: typing.get_args(hint)[0]
    for name, hint in typing.get_type_hints(SdrDocument).items()
    if typing.get_origin(hint) is list
}


def _values(field: dataclasses.Field[Any]) -> tuple[Any, ...]:
    kind, _, optional = str(field.type).partition(" | ")
    return FIELD_VALUES[kind] + ((None,) if optional else ())


def _component(family: str, **changes: Any) -> Any:
    cls: Any = FAMILIES[family]
    return cls(**{f.name: _values(f)[0] for f in dataclasses.fields(cls)} | changes)


def _bundles() -> list[SimpleNamespace]:
    """A document, and copies that differ from it in one field, one row, the order, the family or a separator."""
    first = {family: _component(family, id="a", name="old_visits") for family in FAMILIES}
    second = {family: _component(family, id="b", name="Page_v2") for family in FAMILIES}
    base = {family: [first[family], second[family]] for family in FAMILIES}
    changed: list[dict[str, list[Any]]] = [{}]
    for family, cls in FAMILIES.items():
        one, two = base[family]
        for f in dataclasses.fields(cls):
            for value in _values(f):
                changed.append({family: [dataclasses.replace(one, **{f.name: value}), two]})
                changed.append({family: [one, dataclasses.replace(two, **{f.name: value})]})
        changed += [{family: rows} for rows in ([two, one], [one], [two], [], [one, one, two])]
        for mark in string.punctuation + string.whitespace + "\0\x1e\x1f":
            pairs = [("a", f"b{mark}c_v2")], [(f"a{mark}b", "c_v2")], [("a", "b"), ("c_v2", "c_v2")]
            joined = [("a", f"b{mark}c_v2{mark}c_v2")]
            changed += [{family: [_component(family, id=i, name=n) for i, n in rows]} for rows in (*pairs, joined)]
    for left, right in itertools.pairwise(FAMILIES):
        changed.append({left: [first[left]], right: [second[right], *base[right]]})
    return [SimpleNamespace(**(base | change)) for change in changed]


def _audit_calls() -> list[dict[str, Any]]:
    """Arguments of `run_audits`: every document with two sets of options, and one document with every option."""
    house = {family: quality.NamingRule(case="snake_case") for family in FAMILIES}
    options: dict[str, list[Any]] = {
        "audit_naming_enabled": [True, False],
        "flag_stale_enabled": [True, False],
        "fail_on_quality": [None, *quality.SeverityLevel],
        "rsid": ["rs1", "rs2"],
        "rules": [
            None,
            quality.QualityRules(naming=house),
            quality.QualityRules(),
            *(quality.QualityRules(naming={f: quality.NamingRule(case="camelCase")}) for f in FAMILIES),
            *(quality.QualityRules(naming={"metrics": quality.NamingRule(pattern=p)}) for p in ("old.*", "P.*")),
            *(
                quality.QualityRules(exceptions=(quality.QualityException(rule, reason, *target),))
                for rule in sorted(quality.KNOWN_RULE_IDS)
                for reason in ("first", "second")
                for target in (("a", None), ("b", None), (None, "metrics"), (None, "segments"))
            ),
        ],
    }
    parameters = set(inspect.signature(quality.run_audits).parameters)
    assert parameters == {*options, "bundle", "cache"}, "give a new parameter of run_audits its values here"
    bundles = _bundles()
    plain = {name: values[0] for name, values in options.items()}
    calls = [{**plain, "bundle": b, "rules": rules} for b in bundles for rules in options["rules"][:2]]
    names = list(options)
    return calls + [
        {**dict(zip(names, values, strict=True)), "bundle": bundles[0]}
        for values in itertools.product(*options.values())
    ]


def _cache_faults(calls: list[dict[str, Any]], expected: list[dict[str, Any]]) -> tuple[list[str], int]:
    """The calls that get another result with one shared cache, and the number of results from the cache."""
    cache = ValidationCache(max_size=2 * len(calls))
    faults = [
        f"{call}: {str(got)[:300]} instead of {str(want)[:300]}"
        for call, want in [*zip(calls, expected, strict=True), *zip(calls, expected, strict=True)]
        if (got := quality.run_audits(**call, cache=cache)) != want
    ]
    return faults, cache.stats()["hits"]


def test_an_audit_with_a_cache_equals_one_without(monkeypatch: pytest.MonkeyPatch) -> None:
    """Documents and options that differ in one thing share a cache, and none gets the result of another."""
    monkeypatch.setattr(quality.logger, "disabled", True)  # thousands of audits, and each one logs
    calls = _audit_calls()
    expected = [quality.run_audits(**call) for call in calls]
    assert len({json.dumps(result) for result in expected}) > 300
    faults, hits = _cache_faults(calls, expected)
    assert hits >= len(calls)
    assert not faults, f"{len(faults)} results are stale. Put all that an audit reads in the cache key:\n" + faults[0]

    blind: dict[str, Callable[[list[Any]], Any]] = {
        "the name": lambda rows: [r.id for r in rows],
        "the order": lambda rows: sorted((r.id, str(r.name)) for r in rows),
        "the separator": lambda rows: ",".join(f"{r.id},{r.name}" for r in rows),
        "the standard flag": lambda rows: [(r.id, r.name) for r in rows],
    }
    for what, key in blind.items():
        with monkeypatch.context() as patch:
            patch.setattr(quality, "_cache_key", lambda _rsid, _family, rows, _version, _key=key: str(_key(rows)))
            assert _cache_faults(calls, expected)[0], f"a key that does not see {what} must fail"


# --- Two runs in one process -------------------------------------------------

# Module state that a run may leave behind: why the next run cannot be harmed by it.
KEPT_BETWEEN_RUNS = {
    "aa_auto_sdr.output.registry._WRITERS": "a run that writes the template format sets both of its settings first",
}


def modules() -> list[ModuleType]:
    found = pkgutil.walk_packages(aa_auto_sdr.__path__, "aa_auto_sdr.")
    return [importlib.import_module(info.name) for info in found]


def contents(value: Any, depth: int = 4) -> Any:
    """The data in a module variable, to compare it later. Functions, classes and locks give their type."""
    if depth == 0:
        return "..."
    if value is None or isinstance(value, bool | int | float | str | Path):
        return repr(value)
    if isinstance(value, dict):
        return {repr(key): contents(item, depth - 1) for key, item in value.items()}
    if isinstance(value, list | tuple | deque):
        return [contents(item, depth - 1) for item in value]
    if isinstance(value, set | frozenset):
        return sorted(map(repr, value))
    if hasattr(value, "cache_info"):
        return f"{value.cache_info().currsize} cached results"
    own = type(value).__module__.startswith("aa_auto_sdr") and hasattr(value, "__dict__")
    if own or isinstance(value, threading.local):
        return {name: contents(item, depth - 1) for name, item in vars(value).items()}
    return type(value).__name__


def module_state() -> dict[str, Any]:
    """Every variable of every module of the tool, except the dunder names and the loggers."""
    return {
        f"{module.__name__}.{name}": contents(value)
        for module in modules()
        for name, value in vars(module).items()
        if not name.startswith("__") and not isinstance(value, ModuleType | type | logging.Logger)
    }


def test_a_run_starts_with_the_module_state_of_a_first_run(three: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each command and option finds the state of a new process, whatever ran before it in this one."""
    entered: list[dict[str, Any]] = []
    real = cli_main._run

    def record(argv: list[str]) -> int:
        entered.append(module_state())
        return real(argv)

    monkeypatch.setattr(cli_main, "_run", record)
    monkeypatch.setenv("NOTION_REGISTRY_DATABASE_ID", "db1")
    connect(monkeypatch, NotionServer())
    run, before, left = Runs(three), "nothing", {}
    commands: dict[str, Callable[[], Any]] = {
        **{name: functools.partial(three.action, name) for name in ACTIONS},
        **{f"option {name}": functools.partial(run, ["--batch", RSID], *argv) for name, argv in BATCH_OPTIONS.items()},
        **{f"option {name}": functools.partial(run, [RSID], *argv) for name, argv in OPTIONS.items()},
        "accessible colors": functools.partial(three.action, "diff", "--color-theme", "accessible"),
        "last": functools.partial(three.run, ["--list-reportsuites"]),
    }
    three.run(["--list-reportsuites"])
    first = entered.pop()
    assert len(first) > 500
    for name, start in commands.items():
        start()
        for now in entered:
            for key in first:
                if now[key] != first[key]:
                    left.setdefault(key, f"after {before}: {str(now[key])[:100]} instead of {str(first[key])[:100]}")
        entered.clear()
        before = name
    new = {key: text for key, text in left.items() if key not in KEPT_BETWEEN_RUNS}
    assert not new, "reset this module state in cli/main.py::run, or say in KEPT_BETWEEN_RUNS why it is safe:\n" + (
        "\n".join(f"{key} {text}" for key, text in new.items())
    )
    assert set(left) == set(KEPT_BETWEEN_RUNS), "an entry of KEPT_BETWEEN_RUNS is never left behind: remove it"


def test_the_state_reader_sees_a_change() -> None:
    from aa_auto_sdr.output.registry import get_writer

    local = threading.local()
    writer = get_writer("json")
    values: list[Any] = [{"a": [1]}, {1}, local, copy.copy(writer), functools.cache(lambda x: x)]
    changes: list[Callable[[Any], Any]] = [
        lambda v: v["a"].append(2),
        lambda v: v.add(2),
        lambda v: setattr(v, "x", 1),
        lambda v: v.__dict__.update(x=1),
        lambda v: v(1),
    ]
    for value, change in zip(values, changes, strict=True):
        before = contents(value)
        change(value)
        assert contents(value) != before, type(value)
