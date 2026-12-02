"""`--format ossie` through the CLI: offline rendering, stdout refusal, dry run."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from aa_auto_sdr.cli.commands import batch as batch_cmd
from aa_auto_sdr.cli.commands import generate as generate_cmd
from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.sdr.ossie import build_ossie
from aa_auto_sdr.snapshot.schema import document_to_envelope
from tests.sdr import _ossie_docs as docs

MODEL = "demo.prod.ossie.json"
REPORT = "demo.prod.ossie.portability.json"


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """No credentials anywhere, so an auth attempt would fail the run."""
    for var in ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "AA_PROFILE", "NOTION_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _rc(argv: list[str]) -> int:
    try:
        return run(argv)
    except SystemExit as exc:
        return int(exc.code)


def _sdr_json(folder: Path) -> Path:
    path = folder / "in" / "sdr.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(docs.doc().to_dict(), indent=2, sort_keys=True), encoding="utf-8")
    return path


def _snapshot(folder: Path) -> Path:
    path = folder / "in" / "snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document_to_envelope(docs.doc()), indent=2, sort_keys=True), encoding="utf-8")
    return path


def test_render_from_sdr_json_writes_both_files(offline: Path) -> None:
    out = offline / "out"
    rc = _rc(["--render-from", str(_sdr_json(offline)), "--format", "ossie", "--output-dir", str(out)])
    assert rc == ExitCode.OK.value
    assert sorted(p.name for p in out.iterdir()) == [MODEL, REPORT]
    model, report = build_ossie(docs.doc())
    assert json.loads((out / MODEL).read_text(encoding="utf-8")) == model
    assert json.loads((out / REPORT).read_text(encoding="utf-8")) == report


def test_render_from_snapshot_gives_the_same_bytes_as_sdr_json(offline: Path) -> None:
    from_json, from_snapshot = offline / "a", offline / "b"
    assert _rc(["--render-from", str(_sdr_json(offline)), "--format", "ossie", "--output-dir", str(from_json)]) == 0
    assert _rc(["--render-from", str(_snapshot(offline)), "--format", "ossie", "--output-dir", str(from_snapshot)]) == 0
    for name in (MODEL, REPORT):
        assert (from_json / name).read_bytes() == (from_snapshot / name).read_bytes()


def test_render_from_refuses_stdout(offline: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = _rc(["--render-from", str(_sdr_json(offline)), "--format", "ossie", "--output", "-"])
    assert rc == ExitCode.OUTPUT.value
    assert capsys.readouterr().out == ""


def test_json_and_ossie_outputs_do_not_clash(offline: Path) -> None:
    out = offline / "out"
    source = str(_sdr_json(offline))
    assert _rc(["--render-from", source, "--format", "json", "--output-dir", str(out)]) == 0
    assert _rc(["--render-from", source, "--format", "ossie", "--output-dir", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["demo.prod.json", MODEL, REPORT]


@pytest.fixture
def env_creds(monkeypatch: pytest.MonkeyPatch) -> None:
    for var, value in (("ORG_ID", "O"), ("CLIENT_ID", "C"), ("SECRET", "S"), ("SCOPES", "X")):
        monkeypatch.setenv(var, value)


def _handle() -> MagicMock:
    import pandas as pd

    raw = json.loads((Path(__file__).parent.parent / "fixtures" / "sample_rs.json").read_text())
    handle = MagicMock()
    handle.getReportSuites.return_value = pd.DataFrame([raw["report_suite"]])
    handle.getDimensions.return_value = pd.DataFrame(raw["dimensions"])
    handle.getMetrics.return_value = pd.DataFrame(raw["metrics"])
    handle.getSegments.return_value = pd.DataFrame(raw["segments"])
    handle.getCalculatedMetrics.return_value = pd.DataFrame(raw["calculated_metrics"])
    handle.getVirtualReportSuites.return_value = pd.DataFrame(raw["virtual_report_suites"])
    handle.getClassificationDatasets.return_value = pd.DataFrame(raw["classification_datasets"])
    return handle


@patch("aa_auto_sdr.cli.commands.generate.AaClient")
def test_generate_dry_run_lists_both_files(
    mock_client_cls: MagicMock, env_creds: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mock_client_cls.from_credentials.return_value = MagicMock(handle=_handle(), company_id="testco")
    rc = generate_cmd.run(rsid="demo.prod", output_dir=tmp_path, format_name="ossie", profile=None, dry_run=True)
    out = capsys.readouterr().out
    assert rc == ExitCode.OK.value
    assert str(tmp_path / MODEL) in out
    assert str(tmp_path / REPORT) in out
    assert str(tmp_path / "demo.prod.ossie") + "\n" not in out


@patch("aa_auto_sdr.cli.commands.batch.AaClient")
def test_batch_dry_run_lists_both_files(
    mock_client_cls: MagicMock, env_creds: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mock_client_cls.from_credentials.return_value = MagicMock(handle=_handle(), company_id="testco")
    rc = batch_cmd.run(rsids=["demo.prod"], output_dir=tmp_path, format_name="ossie", profile=None, dry_run=True)
    out = capsys.readouterr().out
    assert rc == ExitCode.OK.value
    assert str(tmp_path / MODEL) in out
    assert str(tmp_path / REPORT) in out


@patch("aa_auto_sdr.cli.commands.generate.AaClient")
def test_generate_writes_both_files(mock_client_cls: MagicMock, env_creds: None, tmp_path: Path) -> None:
    mock_client_cls.from_credentials.return_value = MagicMock(handle=_handle(), company_id="testco")
    rc = generate_cmd.run(rsid="demo.prod", output_dir=tmp_path, format_name="ossie", profile=None)
    assert rc == ExitCode.OK.value
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == [MODEL, REPORT]


@patch("aa_auto_sdr.cli.commands.generate.AaClient")
def test_generate_refuses_stdout(
    mock_client_cls: MagicMock, env_creds: None, capsys: pytest.CaptureFixture[str]
) -> None:
    mock_client_cls.from_credentials.return_value = MagicMock(handle=_handle(), company_id="testco")
    rc = generate_cmd.run(rsid="demo.prod", output_dir=Path("-"), format_name="ossie", profile=None)
    assert rc == ExitCode.OUTPUT.value
    assert capsys.readouterr().out == ""


def test_help_names_the_format(capsys: pytest.CaptureFixture[str]) -> None:
    from aa_auto_sdr.cli.parser import build_parser

    assert "excel|csv|json|html|markdown|ossie|all" in " ".join(build_parser().format_help().split())
