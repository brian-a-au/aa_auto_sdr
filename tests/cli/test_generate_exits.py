"""What `generate` leaves behind on each exit after the report suite is resolved.

Every such exit writes the run summary, then prints the timings, then returns.
A failed suite has one row in the summary with its error."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from aa_auto_sdr.cli.commands import generate as cmd
from aa_auto_sdr.core import credentials
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    AmbiguousMatchError,
    ApiError,
    AuthError,
    ConfigError,
    OutputError,
    ReportSuiteNotFoundError,
)
from aa_auto_sdr.core.exit_codes import ExitCode

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sample_rs.json"
TIMINGS_HEADER = "Timings:\n"


@pytest.fixture(autouse=True)
def _client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(credentials, "resolve", lambda **_kw: MagicMock())
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    handle = MagicMock()
    # Two suites with one name, so that a name lookup matches both.
    second = {**raw["report_suite"], "rsid": "demo.stage"}
    handle.getReportSuites.return_value = pd.DataFrame([raw["report_suite"], second])
    handle.getDimensions.return_value = pd.DataFrame(raw["dimensions"])
    handle.getMetrics.return_value = pd.DataFrame(raw["metrics"])
    handle.getSegments.return_value = pd.DataFrame(raw["segments"])
    handle.getCalculatedMetrics.return_value = pd.DataFrame(raw["calculated_metrics"])
    handle.getVirtualReportSuites.return_value = pd.DataFrame(raw["virtual_report_suites"])
    handle.getClassificationDatasets.return_value = pd.DataFrame(raw["classification_datasets"])
    with patch("aa_auto_sdr.cli.commands.generate.AaClient") as client_cls:
        client_cls.from_credentials.return_value = MagicMock(handle=handle, company_id="testco")
        yield


def _run(tmp_path: Path, *, pipe: bool, rsid: str = "demo.prod", **options) -> tuple[int, dict]:
    summary = tmp_path / "summary.json"
    rc = cmd.run(
        rsid=rsid,
        output_dir=Path("-") if pipe else tmp_path / "out",
        format_name="json",
        profile="prof",
        run_summary_json=str(summary),
        show_timings=True,
        **({"snapshot_dir": tmp_path / "snaps"} | options),
    )
    return rc, json.loads(summary.read_text(encoding="utf-8"))


def _failed_row(rsid: str, error: str, name: str | None = None) -> dict:
    return {
        "rsid": rsid,
        "name": name,
        "succeeded": False,
        "formats": ["json"],
        "output_paths": [],
        "snapshot_path": None,
        "error": error,
        "quality_verdict": "",
    }


FILE_ERRORS = [
    (ReportSuiteNotFoundError, "error: boom", ExitCode.NOT_FOUND),
    (ApiError, "api error: boom", ExitCode.API),
    (OutputError, "output error: boom", ExitCode.OUTPUT),
    (AaAutoSdrError, "error: boom", ExitCode.GENERIC),
]


@pytest.mark.parametrize(("error", "line", "code"), FILE_ERRORS)
def test_file_run_error_on_the_second_suite(error, line, code, tmp_path: Path, monkeypatch, capsys) -> None:
    from aa_auto_sdr.pipeline import single

    real = single.run_single

    def fail_on_stage(**kwargs):
        if kwargs["rsid"] == "demo.stage":
            raise error("boom")
        return real(**kwargs)

    monkeypatch.setattr(single, "run_single", fail_on_stage)
    rc, summary = _run(tmp_path, pipe=False, rsid="Demo Production")

    assert rc == code.value
    err = capsys.readouterr().err
    assert err.startswith(f"{line}\n{TIMINGS_HEADER}")
    assert [row["succeeded"] for row in summary["rsids"]] == [True, False]
    assert summary["rsids"][0]["output_paths"] == [str(tmp_path / "out" / "demo.prod.json")]
    assert summary["rsids"][1] == _failed_row("demo.stage", "boom")
    assert summary["profile"] == "prof"
    assert [label for label, _ in summary["timings"]][:2] == ["auth", "resolve"]


@pytest.mark.parametrize(
    ("error", "code"),
    [(ReportSuiteNotFoundError, ExitCode.NOT_FOUND), (ApiError, ExitCode.API)],
)
def test_stdout_run_error_on_the_second_suite(error, code, tmp_path: Path, monkeypatch, capsys) -> None:
    real = cmd.build_sdr

    def fail_on_stage(client, rsid, **kwargs):
        if rsid == "demo.stage":
            raise error("boom")
        return real(client, rsid, **kwargs)

    monkeypatch.setattr(cmd, "build_sdr", fail_on_stage)
    rc, summary = _run(tmp_path, pipe=True, rsid="Demo Production")

    assert rc == code.value
    captured = capsys.readouterr()
    assert captured.out == ""  # no partial document
    envelope = json.loads(captured.err.splitlines()[0])
    assert envelope["error"]["code"] == code.value
    assert TIMINGS_HEADER in captured.err
    assert [row["succeeded"] for row in summary["rsids"]] == [True, False]
    assert summary["rsids"][1] == _failed_row("demo.stage", "boom")


def test_stdout_run_snapshot_write_error(tmp_path: Path, monkeypatch, capsys) -> None:
    from aa_auto_sdr.snapshot import store

    def fail(*_args, **_kwargs):
        raise OutputError("boom")

    monkeypatch.setattr(store, "save_snapshot", fail)
    rc, summary = _run(tmp_path, pipe=True, snapshot=True)

    assert rc == ExitCode.OUTPUT.value
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err.splitlines()[0])["error"]["code"] == ExitCode.OUTPUT.value
    assert TIMINGS_HEADER in captured.err
    # The build had finished, so the name is known.
    assert summary["rsids"] == [_failed_row("demo.prod", "boom", name="Demo Production")]


@pytest.mark.parametrize("pipe", [False, True], ids=["files", "stdout"])
def test_git_failure_keeps_the_suite_as_a_success_in_the_summary(pipe, tmp_path: Path, capsys) -> None:
    from aa_auto_sdr.snapshot.git import GitOpResult

    failed = GitOpResult(ok=False, error_kind="GitPushError", error_message="no remote")
    with (
        patch("aa_auto_sdr.snapshot.git.git_commit_snapshot", return_value=failed) as commit,
        patch("aa_auto_sdr.snapshot.store.prune_snapshots") as prune,
    ):
        rc, summary = _run(tmp_path, pipe=pipe, rsid="Demo Production", git_commit=True, auto_prune=True, keep_last=1)

    assert rc == ExitCode.SNAPSHOT.value
    captured = capsys.readouterr()
    assert "git GitPushError failed: no remote" in captured.err
    assert TIMINGS_HEADER in captured.err
    assert commit.call_count == 1  # the run stops at the first git failure
    prune.assert_not_called()
    # Files are written suite by suite; stdout gets every suite before the git step.
    assert [row["succeeded"] for row in summary["rsids"]] == ([True, True] if pipe else [True])
    if pipe:
        assert [doc["report_suite"]["rsid"] for doc in json.loads(captured.out)] == ["demo.prod", "demo.stage"]


@pytest.mark.parametrize("pipe", [False, True], ids=["files", "stdout"])
def test_auto_prune_removes_old_snapshots(pipe, tmp_path: Path, capsys) -> None:
    folder = tmp_path / "snaps" / "demo.prod"
    folder.mkdir(parents=True)
    old = folder / "2020-01-01T00-00-00+00-00.json"
    old.write_text("{}", encoding="utf-8")

    rc, summary = _run(tmp_path, pipe=pipe, snapshot=True, auto_prune=True, keep_last=1)

    assert rc == ExitCode.OK.value
    assert not old.exists()
    assert len(list(folder.glob("*.json"))) == 1
    assert [row["succeeded"] for row in summary["rsids"]] == [True]
    captured = capsys.readouterr()
    assert TIMINGS_HEADER in captured.err
    if pipe:
        assert json.loads(captured.out)["report_suite"]["rsid"] == "demo.prod"


@pytest.mark.parametrize("pipe", [False, True], ids=["files", "stdout"])
def test_auto_prune_failure_after_the_run(pipe, tmp_path: Path, monkeypatch, capsys) -> None:
    """The policy is checked before sign-in and again at the prune step. A
    failure at the second check still leaves the summary and the timings."""
    from aa_auto_sdr.snapshot import retention

    real = retention.parse_policy
    calls: list[dict] = []

    def fail_second_time(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            raise ConfigError("boom")
        return real(**kwargs)

    monkeypatch.setattr(retention, "parse_policy", fail_second_time)
    with patch("aa_auto_sdr.core._open.os_open") as os_open:
        rc, summary = _run(tmp_path, pipe=pipe, snapshot=True, auto_prune=True, keep_last=1, open_after=True)

    assert rc == ExitCode.CONFIG.value
    assert len(calls) == 2
    captured = capsys.readouterr()
    assert "boom" in captured.err
    assert TIMINGS_HEADER in captured.err
    assert [row["succeeded"] for row in summary["rsids"]] == [True]
    os_open.assert_not_called()
    if pipe:
        assert json.loads(captured.out)["report_suite"]["rsid"] == "demo.prod"
        assert json.loads(captured.err.splitlines()[0])["error"]["code"] == ExitCode.CONFIG.value


# --- exits before any suite is built ---------------------------------------


@pytest.mark.parametrize("pipe", [False, True], ids=["files", "stdout"])
@pytest.mark.parametrize(
    ("target", "error", "line", "code"),
    [
        ("sign-in", AuthError("boom"), "auth error: boom", ExitCode.AUTH),
        ("sign-in", ApiError("boom"), "api error: boom", ExitCode.API),
        ("lookup", ReportSuiteNotFoundError("boom"), "error: boom", ExitCode.NOT_FOUND),
        ("lookup", ApiError("boom"), "api error: boom", ExitCode.API),
        (
            "lookup",
            AmbiguousMatchError("boom", [("rs1", "One"), ("rs2", "Two")]),
            (
                "error: identifier 'demo.prod' is ambiguous; matched 2 report suites:\n"
                "  - rs1  (One)\n"
                "  - rs2  (Two)\n"
                "Use a more specific identifier or pass `--name-match exact` (or the rsid directly)."
            ),
            ExitCode.NOT_FOUND,
        ),
    ],
    ids=["auth", "company-check", "not-found", "lookup-api", "ambiguous"],
)
def test_early_error_prints_timings_and_writes_no_summary(
    target, error, line, code, pipe, tmp_path: Path, monkeypatch, capsys
) -> None:
    def fail(*_args, **_kwargs):
        raise error

    if target == "sign-in":
        monkeypatch.setattr(cmd.AaClient, "from_credentials", fail)
    else:
        monkeypatch.setattr(cmd.fetch, "resolve_rsid", fail)
    summary = tmp_path / "summary.json"
    rc = cmd.run(
        rsid="demo.prod",
        output_dir=Path("-") if pipe else tmp_path / "out",
        format_name="json",
        profile=None,
        run_summary_json=str(summary),
        show_timings=True,
    )

    assert rc == code.value
    captured = capsys.readouterr()
    assert captured.out == ""
    head, _, _ = captured.err.partition(TIMINGS_HEADER)
    assert TIMINGS_HEADER in captured.err
    if pipe:
        assert json.loads(head)["error"]["code"] == code.value
    else:
        assert head == f"{line}\n"
    assert not summary.exists()


def test_quality_report_with_stdout_output_is_rejected_before_sign_in(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(credentials, "resolve", MagicMock(side_effect=AssertionError("must not sign in")))
    rc = cmd.run(rsid="demo.prod", output_dir=Path("-"), format_name="json", profile=None, quality_report="json")
    assert rc == ExitCode.OUTPUT.value
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--quality-report cannot be combined with --output -" in json.loads(captured.err)["error"]["message"]


def test_dry_run_writes_the_summary_and_prints_timings(tmp_path: Path, capsys) -> None:
    rc, summary = _run(tmp_path, pipe=False, rsid="Demo Production", dry_run=True, snapshot=True)
    assert rc == ExitCode.OK.value
    assert [(row["rsid"], row["succeeded"], row["name"]) for row in summary["rsids"]] == [
        ("demo.prod", True, None),
        ("demo.stage", True, None),
    ]
    assert capsys.readouterr().err.startswith(TIMINGS_HEADER)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["summary.json"]
