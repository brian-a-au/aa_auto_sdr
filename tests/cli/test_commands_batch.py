"""cli.commands.batch.run — orchestrates resolve+dedup → run_batch → summary."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sample_rs.json"


def _df(records: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(records)


@pytest.fixture
def mock_handle() -> MagicMock:
    raw = json.loads(FIXTURE.read_text())
    rs_records = [
        raw["report_suite"],
        {**raw["report_suite"], "rsid": "demo.staging", "name": "Demo Staging"},
        {**raw["report_suite"], "rsid": "demo.dev", "name": "Demo Dev"},
    ]
    handle = MagicMock()
    handle.getReportSuites.return_value = _df(rs_records)
    handle.getDimensions.return_value = _df(raw["dimensions"])
    handle.getMetrics.return_value = _df(raw["metrics"])
    handle.getSegments.return_value = _df(raw["segments"])
    handle.getCalculatedMetrics.return_value = _df(raw["calculated_metrics"])
    handle.getVirtualReportSuites.return_value = _df(raw["virtual_report_suites"])
    handle.getClassificationDatasets.return_value = _df(raw["classification_datasets"])
    return handle


@pytest.fixture
def authed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORG_ID", "O")
    monkeypatch.setenv("CLIENT_ID", "C")
    monkeypatch.setenv("SECRET", "S")
    monkeypatch.setenv("SCOPES", "X")


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_happy_path_returns_0(mock_client_cls, mock_handle, authed_env, tmp_path, capsys) -> None:
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "[1/2]" in out
    assert "demo.prod" in out
    assert "[2/2]" in out
    assert "demo.staging" in out
    assert "BATCH PROCESSING SUMMARY" in out
    assert "Successful: 2" in out
    assert "Failed: 0" in out


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_partial_success_returns_14(
    mock_client_cls,
    mock_handle,
    authed_env,
    tmp_path,
    capsys,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aa_auto_sdr.cli.commands import batch as batch_cmd
    from aa_auto_sdr.core.exceptions import ApiError
    from aa_auto_sdr.pipeline import single

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")

    real_run_single = single.run_single

    def fake_run_single(**kwargs):
        if kwargs["rsid"] == "demo.staging":
            raise ApiError("rate limit exceeded")
        return real_run_single(**kwargs)

    monkeypatch.setattr("aa_auto_sdr.pipeline.batch.run_single", fake_run_single)

    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging", "demo.dev"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 14  # PARTIAL_SUCCESS
    out = capsys.readouterr().out
    assert "Successful: 2" in out
    assert "Failed: 1" in out
    assert "demo.staging" in out
    assert "rate limit" in out


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_preload_listing_failure_falls_back_to_per_identifier_resolve(
    mock_client_cls,
    mock_handle,
    authed_env,
    tmp_path,
    capsys,
) -> None:
    """The resolve-phase preload (fetch_report_suites_raw) is best-effort: when the
    one-shot listing call fails, batch falls back to preloaded_suites=None and each
    identifier resolves through its own getReportSuites call (unstubbed resolve_rsid),
    completing the run exactly as before the listing-once optimization existed."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd
    from aa_auto_sdr.core.exceptions import ApiError

    listing_df = mock_handle.getReportSuites.return_value
    listing_calls: list[dict] = []

    def _get_report_suites(**kwargs):
        listing_calls.append(kwargs)
        if len(listing_calls) == 1:  # first call is the preload listing — fail it
            raise ApiError("listing endpoint down")
        return listing_df

    mock_handle.getReportSuites.side_effect = _get_report_suites
    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")

    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Successful: 2" in out
    assert "Failed: 0" in out
    # Fallback proof: after the failed preload, each identifier re-listed on its
    # own (full listings, no rsid_list filter) through the real resolve_rsid.
    assert len(listing_calls) >= 3
    assert "rsid_list" not in listing_calls[1]
    assert "rsid_list" not in listing_calls[2]


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_all_fail_returns_last_failure_code(
    mock_client_cls,
    mock_handle,
    authed_env,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aa_auto_sdr.cli.commands import batch as batch_cmd
    from aa_auto_sdr.core.exceptions import ApiError, ReportSuiteNotFoundError

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")

    def fake_run_single(**kwargs):
        if kwargs["rsid"] == "demo.prod":
            raise ApiError("rate")
        raise ReportSuiteNotFoundError("not here")

    monkeypatch.setattr("aa_auto_sdr.pipeline.batch.run_single", fake_run_single)

    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    # All failed → exit code = last failure's exit_code (ReportSuiteNotFound = 13).
    assert rc == 13


def test_batch_missing_credentials_returns_10(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    for v in ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "AA_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.chdir(tmp_path)
    rc = batch_cmd.run(
        rsids=["demo.prod"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 10


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_dedups_after_name_resolution(
    mock_client_cls,
    mock_handle,
    authed_env,
    tmp_path,
    capsys,
) -> None:
    """Passing the same RSID twice (or a name + its RSID) must not generate twice."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.prod", "Demo Production"],  # name resolves to demo.prod
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 0
    out = capsys.readouterr().out
    # After dedup: only one [1/1] line referencing demo.prod
    assert out.count("demo.prod") >= 1
    assert "[1/1]" in out
    assert "[2/" not in out


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_name_lookup_fans_out_within_batch(
    mock_client_cls,
    authed_env,
    tmp_path,
    capsys,
) -> None:
    """A name that matches multiple RSes generates one SDR per match (matches v0.2)."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    raw = json.loads(FIXTURE.read_text())
    # Two RSes share the name "Shared Name".
    rs_records = [
        {**raw["report_suite"], "rsid": "rs.a", "name": "Shared Name"},
        {**raw["report_suite"], "rsid": "rs.b", "name": "Shared Name"},
        {**raw["report_suite"], "rsid": "demo.prod", "name": "Demo Production"},
    ]
    handle = MagicMock()
    handle.getReportSuites.return_value = _df(rs_records)
    handle.getDimensions.return_value = _df(raw["dimensions"])
    handle.getMetrics.return_value = _df(raw["metrics"])
    handle.getSegments.return_value = _df(raw["segments"])
    handle.getCalculatedMetrics.return_value = _df(raw["calculated_metrics"])
    handle.getVirtualReportSuites.return_value = _df(raw["virtual_report_suites"])
    handle.getClassificationDatasets.return_value = _df(raw["classification_datasets"])
    mock_client_cls.from_credentials.return_value = MagicMock(handle=handle, company_id="testco")

    rc = batch_cmd.run(
        rsids=["Shared Name"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "[1/2]" in out  # fans out to two RSIDs
    assert "[2/2]" in out
    assert (tmp_path / "rs.a.json").exists()
    assert (tmp_path / "rs.b.json").exists()


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_unknown_rsid_in_resolution_records_failure_and_continues(
    mock_client_cls,
    mock_handle,
    authed_env,
    tmp_path,
    capsys,
) -> None:
    """One bad identifier among many shouldn't abort the whole batch."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    rc = batch_cmd.run(
        rsids=["demo.prod", "nonexistent.rsid", "demo.staging"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
    )
    assert rc == 14  # partial success
    out = capsys.readouterr().out
    assert "Successful: 2" in out
    assert "Failed: 1" in out
    assert "nonexistent.rsid" in out


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_snapshot_writes_one_per_success(
    mock_client_cls,
    mock_handle,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json as _json

    from aa_auto_sdr.cli.commands import batch as batch_cmd

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    profile_dir = fake_home / ".aa" / "orgs" / "prod"
    profile_dir.mkdir(parents=True)
    (profile_dir / "config.json").write_text(
        _json.dumps(
            {
                "org_id": "O",
                "client_id": "C",
                "secret": "S",
                "scopes": "X",
            }
        )
    )
    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")

    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging"],
        output_dir=tmp_path / "out",
        format_name="json",
        profile="prod",
        snapshot=True,
        snapshot_dir=fake_home / ".aa" / "orgs" / "prod" / "snapshots",
    )
    assert rc == 0
    snap_root = fake_home / ".aa" / "orgs" / "prod" / "snapshots"
    assert (snap_root / "demo.prod").exists()
    assert (snap_root / "demo.staging").exists()
    assert len(list((snap_root / "demo.prod").glob("*.json"))) == 1


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_snapshot_without_profile_resolves_default(mock_client_cls, monkeypatch, tmp_path) -> None:
    """v1.15.0 P1 fix: --snapshot without --profile falls back to 'default' profile
    dir. No longer returns CONFIG (10) at the profile check."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd
    from aa_auto_sdr.core.exceptions import AuthError

    monkeypatch.setenv("ORG_ID", "O")
    monkeypatch.setenv("CLIENT_ID", "C")
    monkeypatch.setenv("SECRET", "S")
    monkeypatch.setenv("SCOPES", "X")
    mock_client_cls.from_credentials.side_effect = AuthError("bad creds")
    rc = batch_cmd.run(
        rsids=["demo.prod"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
        snapshot=True,
    )
    # Must NOT be CONFIG (10) — the profile check no longer fires.
    assert rc != 10


# ---------------------------------------------------------------------------
# v1.1 — --auto-snapshot / --auto-prune wiring
# ---------------------------------------------------------------------------


class TestBatchAutoSnapshot:
    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_auto_snapshot_per_rsid(
        self,
        mock_client_cls,
        mock_handle,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        monkeypatch.setenv("HOME", str(tmp_path))
        prof_dir = tmp_path / ".aa" / "orgs" / "prod"
        prof_dir.mkdir(parents=True)
        (prof_dir / "config.json").write_text(
            json.dumps(
                {
                    "org_id": "O",
                    "client_id": "C",
                    "secret": "S",
                    "scopes": "X",
                }
            )
        )
        rc = batch_cmd.run(
            rsids=["demo.prod", "demo.staging"],
            output_dir=tmp_path / "out",
            format_name="json",
            profile="prod",
            auto_snapshot=True,
            snapshot_dir=tmp_path / ".aa" / "orgs" / "prod" / "snapshots",
        )
        assert rc in (0, 14)  # OK or PARTIAL_SUCCESS
        snap_root = tmp_path / ".aa" / "orgs" / "prod" / "snapshots"
        assert len(list((snap_root / "demo.prod").glob("*.json"))) == 1
        assert len(list((snap_root / "demo.staging").glob("*.json"))) == 1

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_auto_snapshot_without_profile_resolves_default(
        self,
        mock_client_cls,
        authed_env,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """v1.15.0 P1 fix: --auto-snapshot without --profile falls back to 'default'
        profile dir. No longer returns CONFIG (10) at the profile check."""
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exceptions import AuthError

        mock_client_cls.from_credentials.side_effect = AuthError("bad creds")
        rc = batch_cmd.run(
            rsids=["demo.prod"],
            output_dir=tmp_path,
            format_name="excel",
            profile=None,
            auto_snapshot=True,
        )
        # Must NOT be CONFIG (10) — the profile check no longer fires.
        assert rc != 10

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_auto_prune_applies_policy_per_rsid(
        self,
        mock_client_cls,
        mock_handle,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        monkeypatch.setenv("HOME", str(tmp_path))
        prof_dir = tmp_path / ".aa" / "orgs" / "prod"
        prof_dir.mkdir(parents=True)
        (prof_dir / "config.json").write_text(
            json.dumps(
                {
                    "org_id": "O",
                    "client_id": "C",
                    "secret": "S",
                    "scopes": "X",
                }
            )
        )
        # Pre-seed older snapshots for one RSID
        snap_root = tmp_path / ".aa" / "orgs" / "prod" / "snapshots"
        prod_dir = snap_root / "demo.prod"
        prod_dir.mkdir(parents=True)
        for day in ("20", "21", "22"):
            (prod_dir / f"2026-04-{day}T10-00-00+00-00.json").write_text("{}")
        rc = batch_cmd.run(
            rsids=["demo.prod", "demo.staging"],
            output_dir=tmp_path / "out",
            format_name="json",
            profile="prod",
            auto_snapshot=True,
            auto_prune=True,
            keep_last=1,
            snapshot_dir=tmp_path / ".aa" / "orgs" / "prod" / "snapshots",
        )
        assert rc in (0, 14)
        # demo.prod: 3 pre-seeded + 1 new = 4 → keep-last 1 leaves 1
        assert len(list((snap_root / "demo.prod").glob("*.json"))) == 1
        # demo.staging: 1 new → keep-last 1 leaves 1
        assert len(list((snap_root / "demo.staging").glob("*.json"))) == 1


class TestBatchDryRun:
    @pytest.mark.parametrize(("failure_type", "expected_code"), [("not_found", 13), ("api", 12)])
    @pytest.mark.parametrize("resolved_first", [False, True])
    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_fail_fast_preserves_real_failure_code(
        self,
        mock_client_cls,
        mock_handle,
        authed_env,
        tmp_path,
        monkeypatch,
        failure_type,
        expected_code,
        resolved_first,
    ) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exceptions import ApiError, ReportSuiteNotFoundError

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        failure = ReportSuiteNotFoundError("missing") if failure_type == "not_found" else ApiError("unavailable")
        resolve = MagicMock(
            side_effect=lambda _client, given, **_kw: (
                (_ for _ in ()).throw(failure) if given == "missing" else ([given], False)
            )
        )
        monkeypatch.setattr(batch_cmd.fetch, "resolve_rsid", resolve)
        summary_path = tmp_path / "summary.json"
        identifiers = (["demo.prod"] if resolved_first else []) + ["missing", "demo.staging"]
        rc = batch_cmd.run(
            rsids=identifiers,
            output_dir=tmp_path,
            format_name="json",
            profile=None,
            dry_run=True,
            fail_fast=True,
            run_summary_json=str(summary_path),
        )
        assert rc == (14 if resolved_first else expected_code)
        # After the failure, a name is only looked up in the listing that is already there.
        after = resolve.call_args_list[2 if resolved_first else 1 :]
        assert all(call.kwargs["preloaded_suites"] is not None for call in after)
        summary = json.loads(summary_path.read_text())
        assert summary["rsids"][-1]["error"] == "CancelledError: cancelled"
        assert not (tmp_path / "demo.prod.json").exists()
        mock_handle.getDimensions.assert_not_called()

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_dry_run_writes_no_files_in_batch(
        self,
        mock_client_cls,
        mock_handle,
        authed_env,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exit_codes import ExitCode

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        rc = batch_cmd.run(
            rsids=["demo.prod"],
            output_dir=tmp_path,
            format_name="json",
            profile=None,
            dry_run=True,
        )
        assert rc == ExitCode.OK.value
        # No file written for the RSID
        assert not (tmp_path / "demo.prod.json").exists()
        out = capsys.readouterr().out
        assert "DRY RUN" in out or "would generate" in out


class TestBatchFilteredSnapshots:
    """Filtered captures may be snapshotted: they persist their scope as v5,
    so later diffs suppress the excluded families instead of reporting removals."""

    @pytest.mark.parametrize(
        ("flag", "expected"),
        [("metrics_only", ["metrics"]), ("dimensions_only", ["dimensions"])],
    )
    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_filtered_snapshot_writes_v5(
        self,
        mock_client_cls,
        mock_handle,
        authed_env,
        tmp_path: Path,
        flag: str,
        expected: list[str],
    ) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exit_codes import ExitCode

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        snaps = tmp_path / "snaps"
        rc = batch_cmd.run(
            rsids=["demo.prod"],
            output_dir=tmp_path / "out",
            format_name="json",
            profile=None,
            snapshot=True,
            snapshot_dir=snaps,
            **{flag: True},
        )
        assert rc == ExitCode.OK.value
        (snapshot_file,) = (snaps / "demo.prod").glob("*.json")
        env = json.loads(snapshot_file.read_text())
        assert env["schema"] == "aa-sdr-snapshot/v5"
        assert env["collected_components"] == expected


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("all_fail", [False, True])
@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_output_failures_preserve_results(
    mock_client_cls, mock_handle, authed_env, tmp_path, monkeypatch, workers, all_fail
):
    import os

    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    output_dir = tmp_path / "outputs"
    output_dir.mkdir()
    failed_target = output_dir / "demo.prod.json"
    failed_target.write_text("previous output")
    real_replace = os.replace

    def fail_output_replace(source, destination):
        if destination.parent == output_dir and (all_fail or destination == failed_target):
            raise PermissionError("destination locked")
        real_replace(source, destination)

    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.os.replace", fail_output_replace)
    summary_path = tmp_path / "summary.json"
    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging", "demo.dev"],
        output_dir=output_dir,
        format_name="json",
        profile=None,
        workers=workers,
        run_summary_json=str(summary_path),
    )

    assert rc == (15 if all_fail else 14)
    rows = {row["rsid"]: row for row in json.loads(summary_path.read_text())["rsids"]}
    assert set(rows) == {"demo.prod", "demo.staging", "demo.dev"}
    assert not rows["demo.prod"]["succeeded"]
    assert "OutputError" in rows["demo.prod"]["error"]
    assert str(failed_target) in rows["demo.prod"]["error"]
    assert failed_target.read_text() == "previous output"
    for rsid in ("demo.staging", "demo.dev"):
        assert rows[rsid]["succeeded"] is (not all_fail)
        assert (output_dir / f"{rsid}.json").exists() is (not all_fail)
    assert not list(output_dir.glob(".*"))


@pytest.mark.parametrize("workers", [1, 2])
@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_fail_fast_accounts_for_output_failure_and_cancellations(
    mock_client_cls, mock_handle, authed_env, tmp_path, monkeypatch, workers
):
    import os

    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    output_dir = tmp_path / "outputs"
    real_replace = os.replace

    def fail_output_replace(source, destination):
        if destination.parent == output_dir:
            raise PermissionError("destination locked")
        real_replace(source, destination)

    monkeypatch.setattr("aa_auto_sdr.core.atomic_io.os.replace", fail_output_replace)
    summary_path = tmp_path / "summary.json"
    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging", "demo.dev"],
        output_dir=output_dir,
        format_name="json",
        profile=None,
        workers=workers,
        fail_fast=True,
        run_summary_json=str(summary_path),
    )

    assert rc == 15
    rows = json.loads(summary_path.read_text())["rsids"]
    assert {row["rsid"] for row in rows} == {"demo.prod", "demo.staging", "demo.dev"}
    assert all(not row["succeeded"] for row in rows)
    assert any("OutputError" in row["error"] for row in rows)
    assert any("CancelledError" in row["error"] for row in rows)
    assert not list(output_dir.iterdir())


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_run_summary_records_quality_verdict(mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
    # The single-RSID path records quality_verdict; batch left it "".
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    summary_path = tmp_path / "summary.json"
    rc = batch_cmd.run(
        rsids=["demo.prod"],
        output_dir=tmp_path / "out",
        format_name="json",
        profile=None,
        audit_naming=True,
        flag_stale=True,
        fail_on_quality="LOW",
        run_summary_json=str(summary_path),
    )

    assert rc == 0
    assert json.loads(summary_path.read_text())["rsids"][0]["quality_verdict"] == "pass"


class TestBatchRunSummaryWriteFailure:
    """A run summary that cannot be written turns an OK exit into OUTPUT (15)."""

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_write_failure_exits_output(self, mock_client_cls, mock_handle, authed_env, tmp_path, capsys) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exit_codes import ExitCode

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        out_dir = tmp_path / "out"
        rc = batch_cmd.run(
            rsids=["demo.prod", "demo.staging"],
            output_dir=out_dir,
            format_name="json",
            profile=None,
            run_summary_json=str(tmp_path / "missing" / "s.json"),
        )
        assert rc == ExitCode.OUTPUT.value
        assert "could not write run summary" in capsys.readouterr().err
        assert sorted(p.name for p in out_dir.iterdir()) == ["demo.prod.json", "demo.staging.json"]

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_write_failure_keeps_partial_code(self, mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exit_codes import ExitCode

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        rc = batch_cmd.run(
            rsids=["demo.prod", "nope"],
            output_dir=tmp_path / "out",
            format_name="json",
            profile=None,
            run_summary_json=str(tmp_path / "missing" / "s.json"),
        )
        assert rc == ExitCode.PARTIAL_SUCCESS.value

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_dry_run_write_failure_exits_output(self, mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
        from aa_auto_sdr.cli.commands import batch as batch_cmd
        from aa_auto_sdr.core.exit_codes import ExitCode

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        rc = batch_cmd.run(
            rsids=["demo.prod"],
            output_dir=tmp_path / "out",
            format_name="json",
            profile=None,
            dry_run=True,
            run_summary_json=str(tmp_path / "missing" / "s.json"),
        )
        assert rc == ExitCode.OUTPUT.value


class TestFailFastResolutionCancellations:
    def _rows(self, mock_client_cls, mock_handle, tmp_path, identifiers) -> list[dict]:
        from aa_auto_sdr.cli.commands import batch as batch_cmd

        mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
        summary_path = tmp_path / "summary.json"
        batch_cmd.run(
            rsids=identifiers,
            output_dir=tmp_path / "out",
            format_name="json",
            profile=None,
            dry_run=True,
            fail_fast=True,
            run_summary_json=str(summary_path),
        )
        return json.loads(summary_path.read_text())["rsids"]

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_skips_identifier_that_already_resolved(self, mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
        rows = self._rows(mock_client_cls, mock_handle, tmp_path, ["Demo Production", "nope", "Demo Production"])
        failed = [(r["rsid"], r["error"].split(":")[0]) for r in rows if not r["succeeded"]]
        assert failed == [("nope", "ReportSuiteNotFoundError")]

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_cancels_repeated_identifier_once(self, mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
        rows = self._rows(mock_client_cls, mock_handle, tmp_path, ["nope", "demo.dev", "demo.dev"])
        cancelled = [r["rsid"] for r in rows if r["error"] and r["error"].startswith("CancelledError")]
        assert cancelled == ["demo.dev"]

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_failing_identifier_repeated_is_not_cancelled(
        self, mock_client_cls, mock_handle, authed_env, tmp_path
    ) -> None:
        rows = self._rows(mock_client_cls, mock_handle, tmp_path, ["nope", "demo.dev", "nope"])
        failed = [(r["rsid"], r["error"].split(":")[0]) for r in rows if not r["succeeded"]]
        assert failed == [("nope", "ReportSuiteNotFoundError"), ("demo.dev", "CancelledError")]

    @patch("aa_auto_sdr.cli.commands.batch.AaClient")
    def test_distinct_identifiers_unchanged(self, mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
        rows = self._rows(mock_client_cls, mock_handle, tmp_path, ["demo.prod", "nope", "demo.dev"])
        cancelled = [r["rsid"] for r in rows if r["error"] and r["error"].startswith("CancelledError")]
        assert cancelled == ["demo.dev"]


# --- the resolve-phase listing is reused for each report suite row ---


@pytest.mark.parametrize("workers", [1, 2])
@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_of_three_makes_one_get_report_suites_call(
    mock_client_cls, mock_handle, authed_env, tmp_path, workers
) -> None:
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    rc = batch_cmd.run(
        rsids=["demo.prod", "demo.staging", "demo.dev"],
        output_dir=tmp_path,
        format_name="json",
        profile=None,
        workers=workers,
    )
    assert rc == 0
    assert mock_handle.getReportSuites.call_count == 1
    for rsid, name in (("demo.prod", "Demo Production"), ("demo.staging", "Demo Staging"), ("demo.dev", "Demo Dev")):
        doc = json.loads((tmp_path / f"{rsid}.json").read_text())
        assert doc["report_suite"]["rsid"] == rsid
        assert doc["report_suite"]["name"] == name


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_of_one_makes_one_get_report_suites_call(mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
    """One identifier keeps the plain list (no ReportSuiteIndex); still one call."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd

    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    rc = batch_cmd.run(rsids=["demo.dev"], output_dir=tmp_path, format_name="json", profile=None)
    assert rc == 0
    assert mock_handle.getReportSuites.call_count == 1


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_falls_back_when_listing_preload_fails(mock_client_cls, mock_handle, authed_env, tmp_path) -> None:
    """A failed preload leaves no listing to reuse, so every build makes its own
    filtered per-suite call, as before."""
    from aa_auto_sdr.cli.commands import batch as batch_cmd
    from aa_auto_sdr.core.exceptions import ApiError

    listing_df = mock_handle.getReportSuites.return_value
    calls: list[dict] = []

    def _get_report_suites(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise ApiError("listing endpoint down")
        return listing_df

    mock_handle.getReportSuites.side_effect = _get_report_suites
    mock_client_cls.from_credentials.return_value = MagicMock(handle=mock_handle, company_id="testco")
    rc = batch_cmd.run(rsids=["demo.prod", "demo.staging"], output_dir=tmp_path, format_name="json", profile=None)
    assert rc == 0
    # 1 failed preload + 2 per-identifier resolves + 2 per-suite builds.
    assert len(calls) == 5
    assert [c.get("rsid_list") for c in calls[3:]] == ["demo.prod", "demo.staging"]
