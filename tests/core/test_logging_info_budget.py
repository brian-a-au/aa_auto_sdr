"""v1.5 — assert default-INFO line counts at single / batch / diff are within
the spec §8.8 budgets. Counts are read from the per-run log file (not caplog)
so the assertion includes the 5-record startup banner.

Pattern A from the autouse-fixture disambiguation table:
- ``setup_logging`` fires (via ``cli.main.run``), so we attach
  ``caplog.handler`` to the package logger to survive the root-handler reset
  done inside setup_logging — even though this test reads the on-disk file
  rather than ``caplog.records``, the autouse fixture keeps the package
  logger sane between tests.
- ``_isolate_root_handlers`` snapshots and restores the root logger so the
  per-run RotatingFileHandler from one test doesn't leak file handles into
  the next test in this module.
"""

from __future__ import annotations

import json
import logging
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from aa_auto_sdr.cli.main import run
from tests._discovery_fakes import answer_discovery


@pytest.fixture(autouse=True)
def _attach_caplog_to_package_logger(caplog):
    """Attach caplog's handler to the aa_auto_sdr package logger so records
    survive setup_logging's root-handler reset, then restore on teardown so
    handlers don't leak into other tests."""
    pkg = logging.getLogger("aa_auto_sdr")
    saved_handlers = pkg.handlers[:]
    saved_level = pkg.level
    pkg.addHandler(caplog.handler)
    pkg.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        pkg.handlers.clear()
        for h in saved_handlers:
            pkg.addHandler(h)
        pkg.setLevel(saved_level)


@pytest.fixture(autouse=True)
def _isolate_root_handlers():
    """Snapshot the root logger handler list before each test, restore after.
    Prevents the per-run RotatingFileHandler installed by setup_logging from
    leaking across tests in this module."""
    root = logging.getLogger()
    saved = root.handlers[:]
    saved_level = root.level
    yield
    for h in root.handlers[:]:
        h.close()
        root.removeHandler(h)
    for h in saved:
        root.addHandler(h)
    root.setLevel(saved_level)


def _read_log_file(tmp_path: Path) -> list[str]:
    log_files = sorted((tmp_path / "logs").glob("*.log"))
    assert log_files, f"expected a log file under {tmp_path / 'logs'}"
    return [line for line in log_files[-1].read_text().splitlines() if line.strip()]


def _empty_fetcher_patches() -> list:
    """Component fetchers run end-to-end so their INFO records count."""
    return []


def _stub_empty_components(handle) -> None:
    """Every component endpoint answers with a healthy empty list.

    A bare MagicMock return value is not a list, and the fetchers reject an
    unexpected response shape rather than reading it as empty success, so
    each endpoint the builder calls has to be stubbed explicitly.
    """
    for method in (
        "getDimensions",
        "getMetrics",
        "getSegments",
        "getCalculatedMetrics",
        "getVirtualReportSuites",
        "getClassificationDatasets",
    ):
        getattr(handle, method).return_value = []


def _set_env(monkeypatch):
    monkeypatch.setenv("ORG_ID", "id@AdobeOrg")
    monkeypatch.setenv("CLIENT_ID", "ci")
    monkeypatch.setenv("SECRET", "s")
    monkeypatch.setenv("SCOPES", "openid,AdobeID,additional_info.projectedProductContext")


def _make_report_suite_mock(rsid: str = "RS1"):
    """Build a mock ReportSuite-shaped object whose attributes the SDR
    builder reads (rsid, name, timezone, currency, parent_rsid)."""
    rs = MagicMock()
    rs.rsid = rsid
    rs.name = "Test RS"
    rs.timezone = None
    rs.currency = None
    rs.parent_rsid = None
    return rs


def test_single_rsid_excel_info_budget(tmp_path, monkeypatch):
    """Spec §8.1: single-RSID --format excel = 19 lines ±2 → 17..21."""
    monkeypatch.chdir(tmp_path)
    _set_env(monkeypatch)

    fetcher_patches = _empty_fetcher_patches()
    with ExitStack() as stack:
        for p in fetcher_patches:
            stack.enter_context(p)
        stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.configure"))
        login = stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.Login"))
        analytics = stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.Analytics"))
        _stub_empty_components(analytics.return_value)
        rs_patch = stack.enter_context(patch("aa_auto_sdr.api.fetch.fetch_report_suite"))
        stack.enter_context(
            patch("aa_auto_sdr.api.fetch.resolve_rsid", return_value=(["RS1"], False)),
        )

        answer_discovery(login.return_value, [{"globalCompanyId": "co"}])
        rs_patch.return_value = _make_report_suite_mock("RS1")

        exit_code = run(
            [
                "RS1",
                "--format",
                "excel",
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )

    assert exit_code == 0, f"unexpected exit code {exit_code}"
    lines = _read_log_file(tmp_path)
    assert 17 <= len(lines) <= 21, f"expected 17..21 lines (spec §8.1: 19 ±2); got {len(lines)}: {lines!r}"


def test_batch_n2_excel_info_budget(tmp_path, monkeypatch):
    """Spec §8.3: batch N=2 --format excel = 12 + 9·2 = 30 lines ±2 → 28..32."""
    monkeypatch.chdir(tmp_path)
    _set_env(monkeypatch)

    fetcher_patches = _empty_fetcher_patches()
    with ExitStack() as stack:
        for p in fetcher_patches:
            stack.enter_context(p)
        stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.configure"))
        login = stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.Login"))
        analytics = stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.Analytics"))
        _stub_empty_components(analytics.return_value)
        rs_patch = stack.enter_context(patch("aa_auto_sdr.api.fetch.fetch_report_suite"))
        # resolve_rsid maps each input identifier to itself, no name lookup.
        stack.enter_context(
            patch(
                "aa_auto_sdr.api.fetch.resolve_rsid",
                side_effect=lambda _client, ident, **_kwargs: ([ident], False),
            ),
        )

        answer_discovery(login.return_value, [{"globalCompanyId": "co"}])
        # **_kwargs: batch hands each build the resolve listing as preloaded_suites.
        rs_patch.side_effect = lambda _client, rsid, **_kwargs: _make_report_suite_mock(rsid)

        exit_code = run(
            [
                "RS1",
                "RS2",
                "--format",
                "excel",
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )

    assert exit_code == 0, f"unexpected exit code {exit_code}"
    lines = _read_log_file(tmp_path)
    assert 28 <= len(lines) <= 32, f"expected 28..32 lines (spec §8.3: 30 ±2); got {len(lines)}: {lines!r}"


def test_info_budget_unchanged_on_vrs_degrade(tmp_path, monkeypatch, caplog):
    """VRS-degraded run stays inside the healthy run's INFO envelope.

    The single full-expansion rung fast-fails on ``KeyError("content")``
    (v1.16.1: classified as permanent VrsEndpointShapeError — no retries)
    and the fetch degrades directly (the reduced-expansion fallback rung was
    retired: its rows lack parentRsid, so it could only return empty).
    The degradation surfaces at WARNING, NEVER at INFO — so the INFO budget
    stays within the healthy single-RSID excel envelope (spec §8.1: 19 ±2).
    A future change that promotes a DEBUG/WARNING record on this path to
    INFO would silently inflate the budget; this test locks that down.
    """
    monkeypatch.chdir(tmp_path)
    _set_env(monkeypatch)
    monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)

    fetcher_patches = _empty_fetcher_patches()
    with ExitStack() as stack:
        for p in fetcher_patches:
            stack.enter_context(p)
        stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.configure"))
        login = stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.Login"))
        analytics = stack.enter_context(patch("aa_auto_sdr.api.client.aanalytics2.Analytics"))
        _stub_empty_components(analytics.return_value)
        rs_patch = stack.enter_context(patch("aa_auto_sdr.api.fetch.fetch_report_suite"))
        stack.enter_context(
            patch("aa_auto_sdr.api.fetch.resolve_rsid", return_value=(["RS1"], False)),
        )

        answer_discovery(login.return_value, [{"globalCompanyId": "co"}])
        rs_patch.return_value = _make_report_suite_mock("RS1")

        # Drive the VRS degrade: the single full-expansion rung fast-fails on
        # KeyError("content") — v1.16.1 classifies this as permanent
        # VrsEndpointShapeError, no retries. Total SDK calls: 1.
        handle = analytics.return_value
        handle.getVirtualReportSuites.side_effect = KeyError("content")

        caplog.set_level(logging.DEBUG)
        exit_code = run(
            [
                "RS1",
                "--format",
                "excel",
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )

    assert exit_code == 0, f"unexpected exit code {exit_code}"

    info_records = [r for r in caplog.records if r.levelname == "INFO"]
    warning_records = [r for r in caplog.records if r.levelname == "WARNING"]

    # 19 ±2 — same envelope as the healthy single-RSID excel scenario.
    # Locks down the spec §8.1 budget against accidental DEBUG→INFO promotions
    # on the VRS-degraded path.
    assert 17 <= len(info_records) <= 21, (
        f"expected 17..21 INFO records (spec §8.1: 19 ±2); "
        f"got {len(info_records)}: {[r.message for r in info_records]!r}"
    )
    # Exactly two WARNINGs — the fetch-failed record (expansion_level=
    # exhausted) plus the additive vrs_unavailable record that fires when the
    # cause is the permanent endpoint-shape error.
    assert len(warning_records) == 2, (
        f"expected exactly 2 WARNINGs (fetch failed + vrs_unavailable); "
        f"got {len(warning_records)}: {[r.message for r in warning_records]!r}"
    )
    messages = [r.getMessage() for r in warning_records]
    assert any("virtual report suites fetch failed" in m and "exhausted" in m for m in messages), messages
    assert any("vrs_unavailable" in m for m in messages), messages
    # Belt-and-suspenders: confirm the SDK was actually called exactly once —
    # the permanent classification means no retries, and there is no
    # reduced-expansion fallback rung. If aanalytics2 gets called more times,
    # the fast-fail or single-rung behavior regressed.
    assert handle.getVirtualReportSuites.call_count == 1, (
        f"expected 1 SDK call (single full rung, permanent fast-fail); got {handle.getVirtualReportSuites.call_count}"
    )


def test_diff_info_budget(tmp_path, monkeypatch):
    """Spec §8.5: diff = 9 lines ±2 → 7..11.

    No auth, no per-component fetches: diff operates on snapshot files.
    Snapshot resolution and comparator work happen at DEBUG; INFO budget
    is purely banner + run_start + command_start + command_complete +
    run_complete.
    """
    monkeypatch.chdir(tmp_path)
    snap_dir = tmp_path / "snaps"
    snap_dir.mkdir()
    # Canonical v1 envelope shape per src/aa_auto_sdr/snapshot/schema.py:
    # `report_suite` lives under `components`, not at the top level.
    envelope = {
        "schema": "aa-sdr-snapshot/v1",
        "rsid": "RS1",
        "captured_at": "2026-04-29T00:00:00+00:00",
        "tool_version": "1.5.0",
        "components": {
            "report_suite": {
                "rsid": "RS1",
                "name": "n",
                "timezone": "UTC",
                "currency": "USD",
                "parent_rsid": None,
            },
            "dimensions": [],
            "metrics": [],
            "segments": [],
            "calculated_metrics": [],
            "virtual_report_suites": [],
            "classifications": [],
        },
    }
    a_path = snap_dir / "a.json"
    b_path = snap_dir / "b.json"
    a_path.write_text(json.dumps(envelope))
    # Slight diff so the report has at least one component change to render.
    envelope_b = {
        **envelope,
        "components": {
            **envelope["components"],
            "report_suite": {**envelope["components"]["report_suite"], "name": "n2"},
        },
    }
    b_path.write_text(json.dumps(envelope_b))

    exit_code = run(
        [
            "--diff",
            str(a_path),
            str(b_path),
            "--format",
            "json",
            "--output",
            "-",
        ]
    )
    # Diff exit code is 0 (no diff) or 3 (warn threshold tripped). Both fine.
    assert exit_code in (0, 3), f"unexpected exit code {exit_code}"
    lines = _read_log_file(tmp_path)
    assert 7 <= len(lines) <= 11, f"expected 7..11 lines (spec §8.5: 9 ±2); got {len(lines)}: {lines!r}"
