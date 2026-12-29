"""What `batch` prints, writes and passes on, for each way that a run can end.

Most tests replace `run_batch`, because the command only resolves the names,
passes the options on, and turns the result into output and an exit code."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from aa_auto_sdr.cli.commands import batch as cmd
from aa_auto_sdr.core import credentials
from aa_auto_sdr.core.exceptions import ApiError, AuthError, ConfigError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.output import registry
from aa_auto_sdr.pipeline import batch as batch_runner
from aa_auto_sdr.pipeline.models import BatchFailure, BatchResult, RunResult
from aa_auto_sdr.sdr.builder import ComponentFilter
from aa_auto_sdr.snapshot.git import GitOpResult

TIMINGS_HEADER = "Timings:\n"


@pytest.fixture(autouse=True)
def _client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(credentials, "resolve", lambda **_kw: MagicMock())
    handle = MagicMock()
    # "Shop" is the name of two suites.
    handle.getReportSuites.return_value = pd.DataFrame(
        [{"rsid": "rs1", "name": "Shop"}, {"rsid": "rs2", "name": "Shop"}, {"rsid": "rs3", "name": "Blog"}]
    )
    with patch("aa_auto_sdr.cli.commands.batch.AaClient") as client_cls:
        client_cls.from_credentials.return_value = MagicMock(handle=handle, company_id="testco")
        yield


@pytest.fixture
def run_batch(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replaces the runner. By default every suite succeeds."""

    def succeed(**kwargs):
        return BatchResult(successes=[_ok(rsid) for rsid in kwargs["rsids"]])

    runner = MagicMock(side_effect=succeed)
    monkeypatch.setattr(batch_runner, "run_batch", runner)
    return runner


def _ok(rsid: str, **fields) -> RunResult:
    return RunResult(rsid=rsid, success=True, **fields)


def _bad(rsid: str, code: ExitCode, error_type: str = "ApiError") -> BatchFailure:
    return BatchFailure(rsid=rsid, error_type=error_type, message="boom", exit_code=code.value)


def _run(tmp_path: Path, rsids: list[str], **options) -> tuple[int, dict]:
    summary = tmp_path / "summary.json"
    rc = cmd.run(
        rsids=rsids,
        output_dir=tmp_path / "out",
        profile="prof",
        run_summary_json=str(summary),
        show_timings=True,
        **({"format_name": "json", "snapshot_dir": tmp_path / "snaps"} | options),
    )
    return rc, json.loads(summary.read_text(encoding="utf-8"))


def _row(rsid: str, **fields) -> dict:
    return {
        "rsid": rsid,
        "name": None,
        "succeeded": True,
        "formats": ["json"],
        "output_paths": [],
        "snapshot_path": None,
        "error": None,
        "quality_verdict": "",
    } | fields


# --- the exit code and the summary rows -------------------------------------


@pytest.mark.parametrize(
    ("result", "gate", "code"),
    [
        (BatchResult(successes=[_ok("rs1")]), None, ExitCode.OK),
        (BatchResult(successes=[_ok("rs1")], failures=[_bad("rs3", ExitCode.API)]), None, ExitCode.PARTIAL_SUCCESS),
        (BatchResult(failures=[_bad("rs1", ExitCode.API), _bad("rs3", ExitCode.OUTPUT)]), None, ExitCode.OUTPUT),
        # A cancelled suite does not hide the error that caused the stop.
        (
            BatchResult(failures=[_bad("rs1", ExitCode.API), _bad("rs3", ExitCode.GENERIC, "CancelledError")]),
            None,
            ExitCode.API,
        ),
        (BatchResult(failures=[_bad("rs1", ExitCode.GENERIC, "CancelledError")]), None, ExitCode.GENERIC),
        (BatchResult(successes=[_ok("rs1")], quality_verdicts={"rs1": "fail"}), "HIGH", ExitCode.QUALITY),
        (BatchResult(successes=[_ok("rs1")], quality_verdicts={"rs1": "pass"}), "HIGH", ExitCode.OK),
        (BatchResult(successes=[_ok("rs1")], quality_verdicts={"rs1": "fail"}), None, ExitCode.OK),
        (
            BatchResult(successes=[_ok("rs1")], failures=[_bad("rs3", ExitCode.API)], quality_verdicts={"rs1": "fail"}),
            "HIGH",
            ExitCode.PARTIAL_SUCCESS,
        ),
        (
            BatchResult(successes=[_ok("rs1", git_op=GitOpResult(ok=False))], quality_verdicts={"rs1": "fail"}),
            "HIGH",
            ExitCode.PARTIAL_SUCCESS,
        ),
        (BatchResult(successes=[_ok("rs1", git_op=GitOpResult(ok=True))]), None, ExitCode.OK),
    ],
    ids=[
        "all-ok",
        "some-failed",
        "all-failed",
        "failed-then-cancelled",
        "only-cancelled",
        "gate-failed",
        "gate-passed",
        "no-gate",
        "failure-before-gate",
        "git-before-gate",
        "git-ok",
    ],
)
def test_exit_code(result, gate, code, run_batch, tmp_path: Path) -> None:
    run_batch.side_effect = None
    run_batch.return_value = result
    rc, _ = _run(tmp_path, ["rs1", "rs3"], fail_on_quality=gate)
    assert rc == code.value


def test_summary_has_successes_then_failures_then_unresolved_names(run_batch, tmp_path: Path, capsys) -> None:
    out = tmp_path / "out" / "rs1.json"
    run_batch.side_effect = None
    run_batch.return_value = BatchResult(
        successes=[_ok("rs1", outputs=[out], report_suite_name="Shop", quality_verdict="pass")],
        failures=[_bad("rs3", ExitCode.API)],
        sampled=True,
        sample_size=2,
        sample_seed=7,
        sample_strategy="random",
        total_available=9,
    )
    rc, summary = _run(tmp_path, ["rs1", "nope", "rs3"])

    assert rc == ExitCode.PARTIAL_SUCCESS.value
    missing = summary["rsids"][2]["error"]
    assert summary["rsids"] == [
        _row("rs1", name="Shop", output_paths=[str(out)], quality_verdict="pass"),
        _row("rs3", succeeded=False, error="ApiError: boom"),
        _row("nope", succeeded=False, error=missing),
    ]
    assert missing.startswith("ReportSuiteNotFoundError: ")
    fields = ("sampled", "sample_size", "sample_seed", "sample_strategy", "total_available", "profile")
    assert [summary[name] for name in fields] == [True, 2, 7, "random", 9, "prof"]
    captured = capsys.readouterr()
    assert "Total report suites: 3" in captured.out
    assert captured.err.startswith(f"error: {missing.removeprefix('ReportSuiteNotFoundError: ')}\n{TIMINGS_HEADER}")


def test_git_failures_are_listed_after_the_timings(run_batch, tmp_path: Path, capsys) -> None:
    run_batch.side_effect = None
    run_batch.return_value = BatchResult(
        successes=[
            _ok("rs1", git_op=GitOpResult(ok=False, error_kind="GitPushError", error_message="no remote")),
            _ok("rs3", git_op=GitOpResult(ok=False)),
        ]
    )
    rc, _ = _run(tmp_path, ["rs1", "rs3"])
    assert rc == ExitCode.PARTIAL_SUCCESS.value
    err = capsys.readouterr().err
    assert err.startswith(TIMINGS_HEADER)
    assert err.endswith(
        "warning: rsid=rs1 git GitPushError failed: no remote\nwarning: rsid=rs3 git operation failed: (no message)\n"
    )


# --- names ------------------------------------------------------------------


def test_names_resolve_once_and_in_order(run_batch, tmp_path: Path) -> None:
    rc, _ = _run(tmp_path, ["Blog", "Shop", "rs1", "rs3"])
    assert rc == ExitCode.OK.value
    assert run_batch.call_args.kwargs["rsids"] == ["rs3", "rs1", "rs2"]


def test_ambiguous_name_lists_the_candidates(run_batch, tmp_path: Path, monkeypatch, capsys) -> None:
    from aa_auto_sdr.core.exceptions import AmbiguousMatchError

    def ambiguous(*_args, **_kwargs):
        raise AmbiguousMatchError("two match", [("rs1", "One"), ("rs2", "Two")])

    monkeypatch.setattr(cmd.fetch, "resolve_rsid", ambiguous)
    rc, summary = _run(tmp_path, ["sho"])
    assert rc == ExitCode.NOT_FOUND.value
    assert summary["rsids"] == [_row("sho", succeeded=False, error="AmbiguousMatchError: two match")]
    run_batch.assert_not_called()
    assert capsys.readouterr().err.startswith(
        "error: identifier 'sho' is ambiguous; matched 2 report suites:\n"
        "  - rs1  (One)\n"
        "  - rs2  (Two)\n"
        "Use a more specific identifier or pass `--name-match exact` (or the rsid directly).\n"
    )


@pytest.mark.parametrize("fail_fast", [False, True])
def test_api_error_during_the_lookup(fail_fast, run_batch, tmp_path: Path, monkeypatch, capsys) -> None:
    real = cmd.fetch.resolve_rsid

    def fail_on_rs3(client, identifier, **kwargs):
        if identifier == "rs3":
            raise ApiError("boom")
        return real(client, identifier, **kwargs)

    monkeypatch.setattr(cmd.fetch, "resolve_rsid", fail_on_rs3)
    rc, summary = _run(tmp_path, ["rs1", "rs3", "rs2", "rs1", "rs2"], fail_fast=fail_fast)

    assert rc == ExitCode.PARTIAL_SUCCESS.value
    assert "api error: boom\n" in capsys.readouterr().err
    failed = [_row("rs3", succeeded=False, error="ApiError: boom")]
    if fail_fast:
        # Names after the failure are cancelled once each. rs1 had resolved.
        assert summary["rsids"] == [
            _row("rs1"),
            *failed,
            _row("rs2", succeeded=False, error="CancelledError: cancelled"),
        ]
    else:
        assert summary["rsids"] == [_row("rs1"), _row("rs2"), *failed]


# --- after the run ----------------------------------------------------------


def test_summary_is_written_before_the_prune_and_timings_after_it(run_batch, tmp_path: Path, capsys) -> None:
    run_batch.side_effect = None
    run_batch.return_value = BatchResult(successes=[_ok("rs1")], failures=[_bad("rs3", ExitCode.API)])
    seen: list = []

    def prune(folder, policy, *, rsid):
        captured = capsys.readouterr()
        seen.append((folder, policy.keep_last, rsid, (tmp_path / "summary.json").exists(), captured.err))

    with patch("aa_auto_sdr.snapshot.store.prune_snapshots", side_effect=prune):
        rc, _ = _run(tmp_path, ["rs1", "rs3"], snapshot=True, auto_prune=True, keep_last=2)
    assert rc == ExitCode.PARTIAL_SUCCESS.value
    # Only the suite that succeeded is pruned.
    assert seen == [(tmp_path / "snaps", 2, "rs1", True, "")]
    assert capsys.readouterr().err.startswith(TIMINGS_HEADER)


def test_prune_failure_after_the_run(run_batch, tmp_path: Path, monkeypatch, capsys) -> None:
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
        rc, summary = _run(tmp_path, ["rs1"], snapshot=True, auto_prune=True, keep_last=1, open_after=True)
    assert rc == ExitCode.CONFIG.value
    assert summary["rsids"] == [_row("rs1")]
    assert capsys.readouterr().err.startswith(f"error: boom\n{TIMINGS_HEADER}")
    os_open.assert_not_called()


def test_prune_file_error_does_not_stop_the_other_suites(run_batch, tmp_path: Path, caplog) -> None:
    with (
        caplog.at_level("WARNING", logger="aa_auto_sdr.cli.commands.batch"),
        patch("aa_auto_sdr.snapshot.store.prune_snapshots", side_effect=[OSError("disk"), []]) as prune,
    ):
        rc, _ = _run(tmp_path, ["rs1", "rs3"], snapshot=True, auto_prune=True, keep_last=1)
    assert rc == ExitCode.OK.value
    assert [call.kwargs["rsid"] for call in prune.call_args_list] == ["rs1", "rs3"]
    assert "prune failed rsid=rs1 error_class=OSError" in caplog.messages


# --- options and messages ---------------------------------------------------


def test_every_option_reaches_the_runner(run_batch, tmp_path: Path) -> None:
    forwarded = {
        "workers": 3,
        "fail_fast": True,
        "audit_naming": True,
        "flag_stale": True,
        "sample_size": 2,
        "sample_seed": 7,
        "sample_stratified": True,
        "fail_on_quality": "HIGH",
        "quality_report": "csv",
        "quality_rules": object(),
        "git_commit": True,
        "git_push": True,
        "git_message": "message",
        "template_path": tmp_path / "template.xlsx",
        "template_organization": "Org",
        "snapshot_dir": tmp_path / "snaps",
        "notion_force_new": True,
        "notion_registry_database": "db",
        "no_notion_registry": True,
        "notion_company": "Company",
    }
    retry_policy = object()
    _run(
        tmp_path,
        ["rs1", "rs3"],
        dimensions_only=True,
        retry_policy=retry_policy,
        enable_cache=True,
        cache_size=5,
        cache_ttl=6,
        **forwarded,
    )
    seen = run_batch.call_args.kwargs
    assert {name: seen[name] for name in forwarded} == forwarded
    assert cmd.AaClient.from_credentials.call_args.kwargs == {"retry_policy": retry_policy}
    assert seen["component_filter"] == ComponentFilter.from_args(metrics_only=False, dimensions_only=True)
    assert seen["tool_version"] == __version__
    assert seen["output_dir"] == tmp_path / "out"
    assert seen["formats"] == ["json"]
    assert (seen["cache"].max_size, seen["cache"].ttl_seconds) == (5, 6)
    assert seen["report_suites"] is not None


@pytest.mark.parametrize("save", [{}, {"snapshot": True}, {"auto_snapshot": True}, {"git_commit": True}])
def test_snapshot_folder_is_passed_only_when_a_snapshot_is_saved(save, run_batch, tmp_path: Path) -> None:
    _run(tmp_path, ["rs1"], **save)
    assert run_batch.call_args.kwargs["snapshot_dir"] == (tmp_path / "snaps" if save else None)
    assert run_batch.call_args.kwargs["cache"] is None


def test_progress_lines(run_batch, tmp_path: Path, capsys) -> None:
    _run(tmp_path, ["rs1"])
    capsys.readouterr()
    run_batch.call_args.kwargs["progress_callback"](1, 2, "rs1")
    run_batch.call_args.kwargs["failure_callback"](2, 2, "rs3", "boom")
    streams = capsys.readouterr()
    assert streams.out == "[1/2] generating rs1...\n"
    assert streams.err == "[2/2] rs3: FAILED — boom\n"


@pytest.mark.parametrize(
    ("error", "line", "code"),
    [
        (AuthError("boom"), "auth error: boom\n", ExitCode.AUTH),
        (ApiError("boom"), "api error: boom\n", ExitCode.API),
    ],
)
def test_sign_in_error_prints_timings_and_writes_no_summary(error, line, code, tmp_path: Path, capsys) -> None:
    cmd.AaClient.from_credentials.side_effect = error
    summary = tmp_path / "summary.json"
    rc = cmd.run(
        rsids=["rs1"],
        output_dir=tmp_path / "out",
        format_name="json",
        profile=None,
        run_summary_json=str(summary),
        show_timings=True,
    )
    assert rc == code.value
    captured = capsys.readouterr()
    assert captured.err.startswith(f"{line}{TIMINGS_HEADER}")
    assert captured.out == ""
    assert not summary.exists()


@pytest.mark.parametrize(
    ("options", "message", "code"),
    [
        (
            {"metrics_only": True, "dimensions_only": True},
            "error: --metrics-only and --dimensions-only are mutually exclusive\n",
            ExitCode.USAGE,
        ),
        (
            {"snapshot": True, "auto_prune": True, "snapshot_dir": Path("unused")},
            "error: --auto-prune requires --keep-last or --keep-since\n",
            ExitCode.CONFIG,
        ),
    ],
)
def test_rejected_option_stops_before_sign_in(options, message, code, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(credentials, "resolve", MagicMock(side_effect=AssertionError("must not sign in")))
    rc = cmd.run(**{"rsids": ["rs1"], "output_dir": tmp_path, "format_name": "json", "profile": None, **options})
    assert rc == code.value
    assert capsys.readouterr() == ("", message)


def test_credential_error_line(tmp_path: Path, monkeypatch, capsys) -> None:
    error = ConfigError("boom")
    monkeypatch.setattr(credentials, "resolve", MagicMock(side_effect=error))
    rc = cmd.run(rsids=["rs1"], output_dir=tmp_path, format_name="json", profile="prof")
    assert rc == ExitCode.CONFIG.value
    assert capsys.readouterr() == ("", credentials.error_line(error) + "\n")
    credentials.resolve.assert_called_once_with(profile="prof")


def test_format_errors(run_batch, tmp_path: Path, monkeypatch, capsys) -> None:
    options = {"rsids": ["rs1"], "output_dir": tmp_path, "profile": None}
    assert cmd.run(**options, format_name="bogus") == ExitCode.OUTPUT.value
    assert "bogus" in capsys.readouterr().err

    monkeypatch.setattr(registry, "get_writer", MagicMock(side_effect=KeyError("json")))
    assert cmd.run(**options, format_name="json") == ExitCode.OUTPUT.value
    assert capsys.readouterr().err == "error: format 'json' is not available in this build\n"
    run_batch.assert_not_called()


def test_no_format_means_excel(run_batch, tmp_path: Path) -> None:
    _run(tmp_path, ["rs1"], format_name="")
    assert run_batch.call_args.kwargs["formats"] == ["excel"]


# --- dry run ----------------------------------------------------------------


def test_dry_run_output(run_batch, tmp_path: Path, capsys) -> None:
    rc, summary = _run(tmp_path, ["Shop", "rs3"], dry_run=True, sample_size=2, sample_seed=1)
    assert rc == ExitCode.OK.value
    picked = [row["rsid"] for row in summary["rsids"]]
    assert len(picked) == 2
    out = tmp_path / "out"
    assert capsys.readouterr().out == (
        "DRY RUN — would generate:\n"
        f"  {out / f'{picked[0]}.json'}\n"
        f"  {out / f'{picked[1]}.json'}\n"
        "(--sample drew 2 of 3 report suites)\n"
        "(no files were written; remove --dry-run to execute)\n"
        f"wrote run summary: {tmp_path / 'summary.json'}\n"
    )
    assert summary["rsids"] == [_row(rsid) for rsid in picked]
    assert (summary["sampled"], summary["sample_size"], summary["total_available"]) == (True, 2, 3)
    run_batch.assert_not_called()


@pytest.mark.parametrize(
    ("rsids", "fail_fast", "code", "rows"),
    [
        (["rs1", "nope"], False, ExitCode.PARTIAL_SUCCESS, [("rs1", True), ("nope", False)]),
        (["nope", "gone"], False, ExitCode.NOT_FOUND, [("nope", False), ("gone", False)]),
        (["nope", "rs1"], True, ExitCode.NOT_FOUND, [("nope", False), ("rs1", False)]),
    ],
)
def test_dry_run_with_unresolved_names(rsids, fail_fast, code, rows, tmp_path: Path, capsys) -> None:
    rc, summary = _run(tmp_path, rsids, dry_run=True, fail_fast=fail_fast)
    assert rc == code.value
    assert [(row["rsid"], row["succeeded"]) for row in summary["rsids"]] == rows
    assert TIMINGS_HEADER in capsys.readouterr().err


def test_dry_run_lists_the_files_of_every_format(tmp_path: Path, monkeypatch, capsys) -> None:
    formats = ["excel", "excel-template", "csv", "json", "html", "markdown", "notion", "ossie", "other"]
    monkeypatch.setattr(registry, "resolve_formats", lambda _name: list(formats))
    monkeypatch.setattr(registry, "get_writer", MagicMock())
    _run(tmp_path, ["rs3"], dry_run=True, snapshot=True)
    out = tmp_path / "out"
    lines = capsys.readouterr().out.splitlines()
    assert lines[1:-3] == [
        f"  {out / 'rs3.xlsx'}",
        f"  {out / 'rs3.xlsx'}",
        f"  {out / 'rs3.<component>.csv'}",
        f"  {out / 'rs3._manifest.json'} (CSV completion manifest)",
        f"  {out / 'rs3.json'}",
        f"  {out / 'rs3.html'}",
        f"  {out / 'rs3.md'}",
        f"  {out / '.notion_pages.json'} (Notion page registry; pages are written to Notion, not disk)",
        f"  {out / 'rs3.ossie.json'}",
        f"  {out / 'rs3.ossie.portability.json'} (Ossie portability report)",
        f"  {out / 'rs3.other'}",
    ]
    assert lines[-3].startswith(f"  {tmp_path / 'snaps' / 'rs3'}")
    assert lines[-3].endswith(".json")


def test_dry_run_passes_the_sample_options_on(tmp_path: Path, monkeypatch) -> None:
    sample = MagicMock(side_effect=batch_runner.resolve_sample)
    monkeypatch.setattr(batch_runner, "resolve_sample", sample)
    _run(tmp_path, ["rs1", "rs3"], dry_run=True, sample_size=1, sample_seed=7, sample_stratified=True)
    sample.assert_called_once_with(["rs1", "rs3"], sample_size=1, sample_seed=7, sample_stratified=True)


@pytest.mark.parametrize("dry_run", [False, True])
def test_summary_write_error(dry_run, run_batch, tmp_path: Path) -> None:
    options = {"output_dir": tmp_path / "out", "format_name": "json", "profile": None, "dry_run": dry_run}
    blocked = str(tmp_path)  # a folder, not a file
    assert cmd.run(rsids=["rs1"], **options, run_summary_json=blocked) == ExitCode.OUTPUT.value
    # It does not replace the code of a run that failed for another reason.
    rc = cmd.run(rsids=["rs1", "nope"], **options, run_summary_json=blocked)
    assert rc == ExitCode.PARTIAL_SUCCESS.value


@pytest.mark.parametrize("dry_run", [False, True])
def test_summary_has_the_timings_of_this_run_only(dry_run, run_batch, tmp_path: Path) -> None:
    _run(tmp_path, ["rs1"], dry_run=dry_run)
    _, summary = _run(tmp_path, ["rs1"], dry_run=dry_run)
    assert [label for label, _ in summary["timings"]] == ["auth", "resolve"]
    assert summary["profile"] == "prof"


def test_open_after_opens_the_output_folder(run_batch, tmp_path: Path) -> None:
    with patch("aa_auto_sdr.core._open.os_open") as os_open:
        _run(tmp_path, ["rs1"])
        os_open.assert_not_called()
        _run(tmp_path, ["rs1"], dry_run=True, open_after=True)
        os_open.assert_not_called()
        _run(tmp_path, ["rs1"], open_after=True)
    os_open.assert_called_once_with(tmp_path / "out")


def test_keep_since_alone_is_a_valid_policy(run_batch, tmp_path: Path) -> None:
    with patch("aa_auto_sdr.snapshot.store.prune_snapshots") as prune:
        rc, _ = _run(tmp_path, ["rs1"], snapshot=True, auto_prune=True, keep_since="30d")
    assert rc == ExitCode.OK.value
    assert prune.call_args.args[1].keep_since is not None


def test_only_lookup_errors_give_the_code_of_the_error(run_batch, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cmd.fetch, "resolve_rsid", MagicMock(side_effect=ApiError("boom")))
    rc, _ = _run(tmp_path, ["rs1", "rs3"], fail_fast=True)
    assert rc == ExitCode.API.value
    run_batch.assert_not_called()


def test_fail_fast_does_not_cancel_a_name_that_was_handled(run_batch, tmp_path: Path) -> None:
    # "Shop" resolved to rs1 and rs2, and "nope" has its own row.
    rc, summary = _run(tmp_path, ["Shop", "nope", "Shop", "nope", "Blog"], fail_fast=True)
    assert rc == ExitCode.PARTIAL_SUCCESS.value
    assert [(row["rsid"], row["succeeded"]) for row in summary["rsids"]] == [
        ("rs1", True),
        ("rs2", True),
        ("nope", False),
        ("Blog", False),
    ]


def test_metrics_only_reaches_the_runner(run_batch, tmp_path: Path) -> None:
    _run(tmp_path, ["rs1"], metrics_only=True)
    expected = ComponentFilter.from_args(metrics_only=True, dimensions_only=False)
    assert run_batch.call_args.kwargs["component_filter"] == expected
    assert run_batch.call_args.kwargs["client"] is cmd.AaClient.from_credentials.return_value
