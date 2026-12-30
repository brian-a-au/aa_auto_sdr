"""Shared harness: run the real CLI in-process against a stubbed Adobe client.

`ACTIONS` holds one working command line for every action of the parser.
`test_harness.py` compares it with the parser, so a new action cannot be left
out of the contract tests that loop over it."""

from __future__ import annotations

import argparse
import contextlib
import copy
import io
import itertools
import json
import signal
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from aa_auto_sdr.cli.parser import build_parser

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sample_rs.json"
RSID = "demo.prod"
RSID_2 = "demo.stage"

# Made-up values. None of them has the form of a real Adobe secret.
CREDENTIALS = {
    "ORG_ID": "TESTORG0000000000000000@AdobeOrg",
    "CLIENT_ID": "aaaabbbbccccdddd11112222333334444",
    "SECRET": "made-up/test+value=0000",
    "SCOPES": "openid,AdobeID,additional_info.projectedProductContext",
}


@dataclass(frozen=True)
class Action:
    """One working command line for a parser action. Tokens such as `{sdr}` name workspace files."""

    argv: tuple[str, ...]
    client: bool = False  # signs in to Adobe
    generates: bool = False  # writes an SDR
    notion: bool = False  # talks to Notion


# Keyed by the parser destination of the action, plus the actions that have no
# destination of their own (a bare RSID, several RSIDs).
ACTIONS: dict[str, Action] = {
    "generate": Action((RSID,), client=True, generates=True),
    "auto_batch": Action((RSID, RSID_2), client=True, generates=True),
    "batch": Action(("--batch", RSID, RSID_2), client=True, generates=True),
    "watch": Action((RSID, "--watch", "--interval", "1h"), client=True),
    "list_reportsuites": Action(("--list-reportsuites",), client=True),
    "list_virtual_reportsuites": Action(("--list-virtual-reportsuites",), client=True),
    "describe_reportsuite": Action(("--describe-reportsuite", RSID), client=True),
    "list_metrics": Action(("--list-metrics", RSID), client=True),
    "list_dimensions": Action(("--list-dimensions", RSID), client=True),
    "list_segments": Action(("--list-segments", RSID), client=True),
    "list_calculated_metrics": Action(("--list-calculated-metrics", RSID), client=True),
    "list_classification_datasets": Action(("--list-classification-datasets", RSID), client=True),
    "stats": Action(("--stats", RSID), client=True),
    "inventory_summary": Action(("--inventory-summary", RSID), client=True),
    "interactive": Action(("--interactive",), client=True),
    "diff": Action(("--diff", "{snap_old}", "{snap_new}")),
    "render_from": Action(("--render-from", "{sdr}")),
    "trending_window": Action((RSID, "--trending-window", "500w", "--snapshot-dir", "{store}")),
    "compare_with_prev": Action((RSID, "--compare-with-prev")),
    "list_snapshots": Action(("--list-snapshots", "--snapshot-dir", "{store}")),
    "prune_snapshots": Action(("--prune-snapshots", "--keep-last", "1", "--yes", "--snapshot-dir", "{store}")),
    "exit_codes": Action(("--exit-codes",)),
    "explain_exit_code": Action(("--explain-exit-code", "0")),
    "completion": Action(("--completion", "bash")),
    "notion_print_database_schema": Action(("--notion-print-database-schema",)),
    "profile_add": Action(("--profile-add", "added")),
    "profile_list": Action(("--profile-list",)),
    "profile_test": Action(("--profile-test", "prod"), client=True),
    "profile_show": Action(("--profile-show", "prod")),
    "profile_import": Action(("--profile-import", "imported", "{creds}")),
    "show_config": Action(("--show-config",)),
    "config_status": Action(("--config-status",)),
    "validate_config": Action(("--validate-config",)),
    "sample_config": Action(("--sample-config",)),
    "push_to_notion": Action(("--push-to-notion", "{sdr}"), notion=True),
    "notion_prune_orphans": Action(("--notion-prune-orphans", "--yes"), notion=True),
    "notion_repair_database": Action(
        ("--notion-repair-database", "--notion-registry-database", "db1", "--yes"), notion=True
    ),
    "notion_create_database": Action(("--notion-create-database", "--yes"), notion=True),
}

# Actions that have no parser destination.
_PSEUDO_ACTIONS = frozenset({"generate", "auto_batch"})

CLIENT_ACTIONS = sorted(name for name, action in ACTIONS.items() if action.client)


def parser_actions(parser: argparse.ArgumentParser | None = None) -> set[str]:
    """Destinations in the parser's exclusive action group, plus the Notion modes outside it."""
    parser = parser or build_parser()
    group = next(g for g in parser._mutually_exclusive_groups if any(a.dest == "diff" for a in g._group_actions))
    modes = {"push_to_notion", "notion_prune_orphans", "notion_repair_database", "notion_create_database"}
    return {a.dest for a in group._group_actions} | modes


def raw_suite(rsid: str = RSID) -> dict[str, Any]:
    """The fixture payload in Adobe's API shape, as a fresh copy."""
    suite: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8").replace(RSID, rsid))
    if rsid != RSID:  # Adobe gives each virtual report suite an ID of its own, and the listing covers every parent
        for row in suite["virtual_report_suites"]:
            row["id"] += f"_{rsid}"
    return suite


def fake_handle(suites: list[dict[str, Any]] | None = None) -> MagicMock:
    """A stub of the SDK handle. Tests replace a method's `side_effect` to inject a fault."""
    import pandas as pd

    suites = suites or [raw_suite(RSID), raw_suite(RSID_2)]
    by_rsid = {s["report_suite"]["rsid"]: s for s in suites}

    def family(name: str) -> Any:
        def fetch(*_args: Any, rsid: str | None = None, rsids_list: list[str] | None = None, **_kw: Any) -> Any:
            return copy.deepcopy(by_rsid[rsid or (rsids_list or [RSID])[0]][name])

        return fetch

    def report_suites(*_args: Any, rsid_list: str | None = None, **_kw: Any) -> Any:
        rows = [s["report_suite"] for r, s in by_rsid.items() if rsid_list in (None, r)]
        return pd.DataFrame(copy.deepcopy(rows))

    handle = MagicMock(name="aanalytics2.Analytics")
    handle.getReportSuites.side_effect = report_suites
    handle.getDimensions.side_effect = family("dimensions")
    handle.getMetrics.side_effect = family("metrics")
    handle.getSegments.side_effect = family("segments")
    handle.getCalculatedMetrics.side_effect = family("calculated_metrics")
    handle.getVirtualReportSuites.side_effect = lambda *_a, **_k: pd.DataFrame(
        [copy.deepcopy(v) for s in suites for v in s["virtual_report_suites"]]
    )
    handle.getClassificationDatasets.side_effect = lambda *a, **k: pd.DataFrame(
        family("classification_datasets")(*a, **k)
    )
    return handle


@dataclass
class Result:
    """What a user sees: exit code, both streams, and the exception that escaped, if any."""

    code: int
    out: str
    err: str
    escaped: BaseException | None = None
    argv: list[str] = field(default_factory=list)

    @property
    def traceback(self) -> str:
        return "".join(traceback.format_exception(self.escaped)) if self.escaped else ""

    def __str__(self) -> str:
        return f"{self.argv} -> {self.code}\n--- stdout\n{self.out}\n--- stderr\n{self.err}\n{self.traceback}"


@dataclass
class Workspace:
    """An empty working folder and home, with saved files that the actions read."""

    root: Path
    home: Path
    files: dict[str, str]
    handle: MagicMock
    monkeypatch: pytest.MonkeyPatch

    def argv(self, action: str | Action, *extra: str) -> list[str]:
        spec = ACTIONS[action] if isinstance(action, str) else action
        return [self.files[t[1:-1]] if t.startswith("{") else t for t in spec.argv] + list(extra)

    def run(self, argv: list[str], *, stdin: str | io.StringIO = "", stdout: Any = None) -> Result:
        """Run the real entry point. An escaped exception is recorded, with exit code 1 as Python gives.

        `stdout` replaces the plain text buffer, e.g. with a terminal. It needs a `getvalue()`."""
        from aa_auto_sdr.__main__ import main

        out, err = io.StringIO() if stdout is None else stdout, io.StringIO()
        self.monkeypatch.setattr(sys, "argv", ["aa_auto_sdr", *argv])
        self.monkeypatch.setattr(sys, "stdin", io.StringIO(stdin) if isinstance(stdin, str) else stdin)
        escaped: BaseException | None = None
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                returned = main()
                code = 0 if returned is None else int(returned)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            except BaseException as exc:
                escaped, code = exc, 1
        return Result(code, out.getvalue(), err.getvalue(), escaped, argv)

    def action(self, name: str, *extra: str, stdin: str = "") -> Result:
        return self.run(self.argv(name, *extra), stdin=stdin)


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    """A workspace with credentials, two snapshots, a saved SDR, a profile, and a stubbed client."""
    from aa_auto_sdr.api.client import AaClient
    from aa_auto_sdr.api.resilience import RetryPolicy
    from aa_auto_sdr.api.sign_in import StepResult

    root, home = tmp_path / "work", tmp_path / "home"
    root.mkdir()
    profile = home / ".aa" / "orgs" / "prod"
    profile.mkdir(parents=True)
    creds = {k.lower(): v for k, v in CREDENTIALS.items()}
    (profile / "config.json").write_text(json.dumps(creds), encoding="utf-8")
    (tmp_path / "creds.json").write_text(json.dumps(creds), encoding="utf-8")
    for name, value in CREDENTIALS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("NOTION_TOKEN", "made-up-notion-value")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "0" * 32)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(root)

    handle = fake_handle()

    def from_credentials(_creds: Any, *, company_id: str | None = None, retry_policy: Any = None) -> AaClient:
        return AaClient(handle=handle, company_id=company_id or "testco", retry_policy=retry_policy or RetryPolicy())

    monkeypatch.setattr(AaClient, "from_credentials", from_credentials)
    monkeypatch.setattr(
        "aa_auto_sdr.cli.commands.profiles.request_token", lambda _creds: StepResult(ok=True, code=None, message="ok")
    )
    # The clock of Windows moves in steps of 16 ms, so a fast run can take 0 seconds and print fewer lines.
    clock, readings = time.monotonic, itertools.count(1)
    monkeypatch.setattr("time.monotonic", lambda: clock() + next(readings) / 1000)
    # No test waits: retries do not back off, and watch gets Ctrl+C at its first sleep, after one cycle.
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(
        "aa_auto_sdr.cli.commands.watch._RealSleeper.sleep", lambda _self, _s: signal.raise_signal(signal.SIGINT)
    )

    workspace = Workspace(root, home, {"creds": str(tmp_path / "creds.json")}, handle, monkeypatch)
    _save_captures(workspace, tmp_path)
    return workspace


def watch_cycles(ws: Workspace, *between: Callable[[], Any]) -> None:
    """Let `--watch` run one cycle more than there are functions here. Each function runs while watch waits,
    and the clock then shows two hours more. Ctrl+C ends the run after the last cycle."""
    waits = 0

    def now(tz: tzinfo) -> datetime:
        return datetime.now(tz) + timedelta(hours=2 * waits)

    def wait(_sleeper: object, _seconds: float) -> None:
        nonlocal waits
        if waits == len(between):
            signal.raise_signal(signal.SIGINT)
        else:
            between[waits]()
            waits += 1

    ws.monkeypatch.setattr("aa_auto_sdr.cli.commands.watch.datetime", SimpleNamespace(now=now))
    ws.monkeypatch.setattr("aa_auto_sdr.cli.commands.watch._RealSleeper.sleep", wait)


def _save_captures(ws: Workspace, folder: Path) -> None:
    """Write a saved SDR and two snapshots with the tool itself, one metric apart."""
    saved = ws.run([RSID, "--format", "json", "--snapshot", "--output-dir", str(folder / "saved")])
    assert saved.code == 0, saved
    ws.files["sdr"] = str(folder / "saved" / f"{RSID}.json")
    store = ws.home / ".aa" / "orgs" / "default" / "snapshots" / RSID
    newest = next(iter(sorted(store.glob("*.json"))))
    envelope = json.loads(newest.read_text(encoding="utf-8"))
    older = copy.deepcopy(envelope)
    older["captured_at"] = "2026-01-02T03:04:05+00:00"
    older["components"]["metrics"] = older["components"]["metrics"][1:]
    old_path = store / "2026-01-02T03-04-05+00-00.json"
    old_path.write_text(json.dumps(older, indent=2, sort_keys=True), encoding="utf-8")
    ws.files["store"] = str(store.parent)
    ws.files["snap_old"], ws.files["snap_new"] = str(old_path), str(newest)
