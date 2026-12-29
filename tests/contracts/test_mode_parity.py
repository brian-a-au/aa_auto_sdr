"""One suite gives the same result in every mode, and every suite is counted once.

The surfaces come from the code: the options are the parameters of
`generate.run` and `batch.run`, the errors are the subclasses of
`AaAutoSdrError`, the result fields are the fields of the result dataclasses,
and the commands are the actions of the parser."""

from __future__ import annotations

import copy
import dataclasses
import functools
import importlib
import inspect
import itertools
import json
import logging
import pkgutil
import re
import threading
from collections import deque
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import MagicMock

import pytest

import aa_auto_sdr
from aa_auto_sdr.cli import main as cli_main
from aa_auto_sdr.cli.commands import batch, generate
from aa_auto_sdr.core import exceptions, run_summary
from aa_auto_sdr.output import registry
from aa_auto_sdr.pipeline import batch as batch_runner
from aa_auto_sdr.pipeline import models, single, workers
from aa_auto_sdr.pipeline.models import RunResult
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
    """Exit code, output without times, and the files written, for one run. Removes the files."""
    before = {p for p in ws.root.parent.rglob("*") if p.is_file()}
    result = ws.run([*argv, "--snapshot-dir", str(store)])
    assert result.escaped is None, result
    out = result.out.replace(str(store), "").replace(store.as_posix(), "")
    out = re.sub(r"\d+\.\d+(s| RSes/second)", "<duration>", _TIME.sub("<time>", out))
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
