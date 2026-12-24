"""Cross-RSID inventory rollup — cli/commands/inventory.py."""

from __future__ import annotations

import json as _json
from unittest.mock import MagicMock, patch

import pytest

from aa_auto_sdr.cli.commands import inventory as inv_command
from aa_auto_sdr.cli.commands.inventory import _COMPONENT_TYPES, _aggregate
from aa_auto_sdr.core.exit_codes import ExitCode


def _row(rsid: str, **counts: int) -> dict:
    full = dict.fromkeys(_COMPONENT_TYPES, 0)
    full.update(counts)
    return {"rsid": rsid, "name": rsid.upper(), "counts": full}


class TestAggregateEmpty:
    def test_empty_list_returns_zeros(self) -> None:
        result = _aggregate([])
        assert result["report_suites_count"] == 0
        for ct in _COMPONENT_TYPES:
            assert result["totals"][ct] == 0
            assert result["min"][ct] == 0
            assert result["max"][ct] == 0
            assert result["avg"][ct] == 0.0

    def test_empty_avg_is_float_to_match_populated_shape(self) -> None:
        """avg type must be float for both empty and populated input —
        a downstream JSON consumer should not see int(0) vs float(0.0)
        depending on whether any RSIDs were supplied."""
        empty = _aggregate([])
        populated = _aggregate([_row("rs1")])
        for ct in _COMPONENT_TYPES:
            assert isinstance(empty["avg"][ct], float)
            assert isinstance(populated["avg"][ct], float)


class TestAggregateSingleRow:
    def test_single_row_min_eq_max_eq_avg(self) -> None:
        rows = [_row("rs1", dimensions=10, metrics=5)]
        result = _aggregate(rows)
        assert result["report_suites_count"] == 1
        assert result["totals"]["dimensions"] == 10
        assert result["min"]["dimensions"] == 10
        assert result["max"]["dimensions"] == 10
        assert result["avg"]["dimensions"] == 10.0


class TestAggregateMultipleRows:
    def test_totals_sum_correctly(self) -> None:
        rows = [
            _row("rs1", dimensions=100, metrics=50),
            _row("rs2", dimensions=200, metrics=75),
            _row("rs3", dimensions=300, metrics=100),
        ]
        result = _aggregate(rows)
        assert result["report_suites_count"] == 3
        assert result["totals"]["dimensions"] == 600
        assert result["totals"]["metrics"] == 225

    def test_min_max_correct(self) -> None:
        rows = [
            _row("rs1", dimensions=100),
            _row("rs2", dimensions=200),
            _row("rs3", dimensions=300),
        ]
        result = _aggregate(rows)
        assert result["min"]["dimensions"] == 100
        assert result["max"]["dimensions"] == 300

    def test_avg_rounded_to_one_decimal(self) -> None:
        rows = [
            _row("rs1", dimensions=10),
            _row("rs2", dimensions=20),
            _row("rs3", dimensions=15),
        ]
        result = _aggregate(rows)
        assert result["avg"]["dimensions"] == 15.0

    def test_avg_with_uneven_division(self) -> None:
        rows = [
            _row("rs1", dimensions=10),
            _row("rs2", dimensions=11),
            _row("rs3", dimensions=12),
        ]
        result = _aggregate(rows)
        assert result["avg"]["dimensions"] == 11.0

    def test_zero_counts_supported(self) -> None:
        rows = [_row("rs1"), _row("rs2")]
        result = _aggregate(rows)
        assert result["totals"]["classifications"] == 0
        assert result["min"]["classifications"] == 0
        assert result["max"]["classifications"] == 0
        assert result["avg"]["classifications"] == 0.0


class _StubReportSuite:
    def __init__(self, rsid: str, name: str) -> None:
        self.rsid = rsid
        self.name = name


class _StubFetchOutcome:
    def __init__(self, data: list, status: str = "healthy", expansion_level: str = "full") -> None:
        self.data = data
        self.status = status
        self.expansion_level = expansion_level


def _stub_fetch_table(client: object, rsid: str, **_: object) -> _StubReportSuite:
    return _StubReportSuite(rsid, rsid.upper())


def _stub_resolve_rsid(
    _client: object,
    ident: str,
    name_match: str = "insensitive",
    preloaded_suites: list | None = None,
) -> tuple[list[str], bool]:
    """Identity-resolve: pass the supplied identifier through as the canonical RSID.

    `name_match` and `preloaded_suites` are accepted because production calls
    `resolve_rsid` with them as keyword args; the stub ignores both.
    """
    _ = name_match
    _ = preloaded_suites
    return ([ident], False)


def _patch_fetchers(*, vrs_outcome: _StubFetchOutcome | None = None, cls_outcome: _StubFetchOutcome | None = None):
    """Patch every fetcher inventory.run calls with deterministic stubs.

    Default counts (per-RSID): 100 dim, 50 met, 25 seg, 10 calc, 5 vrs, 2 cls.
    """
    vrs = vrs_outcome or _StubFetchOutcome([{"id": f"vrs{i}"} for i in range(5)])
    cls = cls_outcome or _StubFetchOutcome([{"id": f"cls{i}"} for i in range(2)])
    return [
        patch.object(inv_command.fetch, "fetch_report_suite", side_effect=_stub_fetch_table),
        patch.object(inv_command.fetch, "fetch_dimensions", return_value=[{"id": f"d{i}"} for i in range(100)]),
        patch.object(inv_command.fetch, "fetch_metrics", return_value=[{"id": f"m{i}"} for i in range(50)]),
        patch.object(inv_command.fetch, "fetch_segments", return_value=[{"id": f"s{i}"} for i in range(25)]),
        patch.object(inv_command.fetch, "fetch_calculated_metrics", return_value=[{"id": f"cm{i}"} for i in range(10)]),
        patch.object(inv_command.fetch, "fetch_virtual_report_suites", return_value=vrs),
        patch.object(inv_command.fetch, "fetch_classification_datasets", return_value=cls),
        patch.object(inv_command.fetch, "resolve_rsid", side_effect=_stub_resolve_rsid),
        patch.object(inv_command.AaClient, "from_credentials", return_value=MagicMock()),
        patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
    ]


def _enter_all(patches: list) -> list:
    return [p.__enter__() for p in patches]


def _exit_all(patches: list) -> None:
    # Reverse order mirrors Python's nested-context-manager semantics —
    # safe even if two patches stack on the same attribute.
    for p in reversed(patches):
        p.__exit__(None, None, None)


class TestRunTable:
    def test_table_renders_aggregate_and_per_rsid(self, capsys: pytest.CaptureFixture[str]) -> None:
        patches = _patch_fetchers()
        _enter_all(patches)
        try:
            exit_code = inv_command.run(
                rsids=["rs1", "rs2"],
                profile=None,
                format_name="table",
            )
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        out = capsys.readouterr().out
        assert "INVENTORY SUMMARY (2 report suites)" in out
        assert "Total" in out
        assert "Min" in out
        assert "Max" in out
        assert "Avg" in out
        assert "Per-RSID" in out
        assert "rs1" in out
        assert "rs2" in out
        assert "200" in out  # totals['dimensions'] = 100 + 100

    def test_table_default_when_format_none(self, capsys: pytest.CaptureFixture[str]) -> None:
        patches = _patch_fetchers()
        _enter_all(patches)
        try:
            exit_code = inv_command.run(
                rsids=["rs1"],
                profile=None,
                format_name=None,
            )
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        assert "INVENTORY SUMMARY" in capsys.readouterr().out


class TestRunJson:
    def test_json_emits_structured_object(self, capsys: pytest.CaptureFixture[str]) -> None:
        patches = _patch_fetchers()
        _enter_all(patches)
        try:
            exit_code = inv_command.run(
                rsids=["rs1", "rs2"],
                profile=None,
                format_name="json",
            )
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        payload = _json.loads(capsys.readouterr().out)
        assert payload["report_suites_count"] == 2
        assert payload["totals"]["dimensions"] == 200
        assert payload["min"]["dimensions"] == 100
        assert payload["max"]["dimensions"] == 100
        assert payload["avg"]["dimensions"] == 100.0
        assert len(payload["per_rsid"]) == 2
        assert payload["per_rsid"][0]["rsid"] == "rs1"


class TestRunCsv:
    def test_csv_per_rsid_matrix_with_total_row(self, capsys: pytest.CaptureFixture[str]) -> None:
        patches = _patch_fetchers()
        _enter_all(patches)
        try:
            exit_code = inv_command.run(
                rsids=["rs1", "rs2"],
                profile=None,
                format_name="csv",
            )
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        out = capsys.readouterr().out
        lines = [line for line in out.splitlines() if line.strip()]
        # Header + 2 RSID rows + TOTAL row
        assert len(lines) == 4
        assert lines[0].startswith("rsid,name,dimensions,metrics,")
        assert lines[1].startswith("rs1,")
        assert lines[2].startswith("rs2,")
        assert lines[3].startswith("TOTAL,")
        assert ",200," in lines[3]  # totals['dimensions']

    def test_emit_csv_neutralizes_suite_name(self, capsys: pytest.CaptureFixture[str]) -> None:
        import csv as _csv

        rows = [{**_row("rs1", dimensions=3), "name": "=cmd"}]
        inv_command._emit_csv(rows, _aggregate(rows))
        parsed = list(_csv.reader(capsys.readouterr().out.splitlines()))
        assert parsed[1][:3] == ["rs1", "'=cmd", "3"]
        assert parsed[2][:3] == ["TOTAL", "", "3"]

    def test_emit_csv_has_single_cr_on_windows_text_stream(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """csv.writer ends rows with CRLF; a Windows text stdout must not add another CR."""
        import io

        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n")
        monkeypatch.setattr("sys.stdout", stream)
        rows = [_row("rs1", dimensions=3), _row("rs2", dimensions=4)]
        inv_command._emit_csv(rows, _aggregate(rows))
        stream.flush()
        data = raw.getvalue()
        assert b"\r\r\n" not in data
        assert data.count(b"\r\n") == 4  # header + 2 rows + TOTAL
        assert data.startswith(b"rsid,name,dimensions,")


class TestRunFormatRejection:
    @pytest.mark.parametrize("bad_format", ["excel", "html", "markdown", "all"])
    def test_disallowed_format_errors(self, capsys: pytest.CaptureFixture[str], bad_format: str) -> None:
        exit_code = inv_command.run(
            rsids=["rs1"],
            profile=None,
            format_name=bad_format,
        )
        assert exit_code == ExitCode.OUTPUT.value
        err = capsys.readouterr().err
        assert "table|json|csv" in err
        assert bad_format in err


class TestRunNoPositional:
    def test_no_rsids_summarizes_all_visible(self, capsys: pytest.CaptureFixture[str]) -> None:
        """With no positional RSIDs, --inventory-summary defaults to all visible RSes."""
        all_summaries = [_StubReportSuite(f"rs{i}", f"RS{i}") for i in range(3)]
        patches = _patch_fetchers()
        # Override resolve_rsid (not called when rsids is empty) and add summaries fetcher.
        patches.append(patch.object(inv_command.fetch, "fetch_report_suite_summaries", return_value=all_summaries))
        _enter_all(patches)
        try:
            exit_code = inv_command.run(
                rsids=[],
                profile=None,
                format_name="json",
            )
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        payload = _json.loads(capsys.readouterr().out)
        assert payload["report_suites_count"] == 3


class TestRunFetchStatusFooter:
    def test_non_healthy_vrs_marks_table_with_asterisk(self, capsys: pytest.CaptureFixture[str]) -> None:
        degraded = _StubFetchOutcome(data=[], status="degraded", expansion_level="minimal")
        patches = _patch_fetchers(vrs_outcome=degraded)
        _enter_all(patches)
        try:
            inv_command.run(
                rsids=["rs1"],
                profile=None,
                format_name="json",
            )
        finally:
            _exit_all(patches)
        payload = _json.loads(capsys.readouterr().out)
        # fetch_status appears on the per-RSID row when VRS fetch is degraded.
        assert payload["per_rsid"][0]["fetch_status"]["virtual_report_suites"]["status"] == "degraded"


class TestRunErrorPaths:
    """Symmetric exit codes for each upstream failure mode in inventory.run."""

    def test_config_error_returns_config_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        from aa_auto_sdr.core.exceptions import ConfigError

        with patch.object(inv_command.credentials, "resolve", side_effect=ConfigError("bad profile")):
            exit_code = inv_command.run(rsids=["rs1"], profile=None, format_name="json")
        assert exit_code == ExitCode.CONFIG.value
        assert "bad profile" in capsys.readouterr().err

    def test_auth_error_returns_auth_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        from aa_auto_sdr.core.exceptions import AuthError

        with (
            patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
            patch.object(inv_command.AaClient, "from_credentials", side_effect=AuthError("token expired")),
        ):
            exit_code = inv_command.run(rsids=["rs1"], profile=None, format_name="json")
        assert exit_code == ExitCode.AUTH.value
        assert "token expired" in capsys.readouterr().err

    def test_ambiguous_match_returns_not_found_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        from aa_auto_sdr.core.exceptions import AmbiguousMatchError

        ambiguous = AmbiguousMatchError(
            "two matches for 'prod'",
            candidates=[("rs_prod_us", "Production US"), ("rs_prod_eu", "Production EU")],
        )
        with (
            patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
            patch.object(inv_command.AaClient, "from_credentials", return_value=MagicMock()),
            patch.object(inv_command.fetch, "resolve_rsid", side_effect=ambiguous),
        ):
            exit_code = inv_command.run(rsids=["prod"], profile=None, format_name="json")
        assert exit_code == ExitCode.NOT_FOUND.value
        err = capsys.readouterr().err
        assert "ambiguous" in err
        assert "rs_prod_us" in err
        assert "rs_prod_eu" in err

    def test_report_suite_not_found_returns_not_found_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        from aa_auto_sdr.core.exceptions import ReportSuiteNotFoundError

        with (
            patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
            patch.object(inv_command.AaClient, "from_credentials", return_value=MagicMock()),
            patch.object(
                inv_command.fetch, "resolve_rsid", side_effect=ReportSuiteNotFoundError("no such rsid 'rs_nope'")
            ),
        ):
            exit_code = inv_command.run(rsids=["rs_nope"], profile=None, format_name="json")
        assert exit_code == ExitCode.NOT_FOUND.value
        assert "rs_nope" in capsys.readouterr().err

    def test_api_error_during_summaries_returns_api_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        """No-positional path: ApiError raised inside fetch_report_suite_summaries."""
        from aa_auto_sdr.core.exceptions import ApiError

        with (
            patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
            patch.object(inv_command.AaClient, "from_credentials", return_value=MagicMock()),
            patch.object(inv_command.fetch, "fetch_report_suite_summaries", side_effect=ApiError("502 Bad Gateway")),
        ):
            exit_code = inv_command.run(rsids=[], profile=None, format_name="json")
        assert exit_code == ExitCode.API.value
        assert "502 Bad Gateway" in capsys.readouterr().err

    def test_api_error_during_per_rsid_fetch_returns_api_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Per-RSID fetch loop: ApiError on fetch_report_suite raises mid-loop."""
        from aa_auto_sdr.core.exceptions import ApiError

        with (
            patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
            patch.object(inv_command.AaClient, "from_credentials", return_value=MagicMock()),
            patch.object(inv_command.fetch, "resolve_rsid", side_effect=_stub_resolve_rsid),
            patch.object(inv_command.fetch, "fetch_report_suite", side_effect=ApiError("503 on rs1")),
        ):
            exit_code = inv_command.run(rsids=["rs1"], profile=None, format_name="json")
        assert exit_code == ExitCode.API.value
        assert "503 on rs1" in capsys.readouterr().err

    def test_api_error_during_resolve_returns_api_exit(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Per-identifier resolve loop: ApiError raised inside resolve_rsid."""
        from aa_auto_sdr.core.exceptions import ApiError

        with (
            patch.object(inv_command.credentials, "resolve", return_value=MagicMock()),
            patch.object(inv_command.AaClient, "from_credentials", return_value=MagicMock()),
            patch.object(inv_command.fetch, "resolve_rsid", side_effect=ApiError("500 during resolve")),
        ):
            exit_code = inv_command.run(rsids=["rs1"], profile=None, format_name="json")
        assert exit_code == ExitCode.API.value
        assert "500 during resolve" in capsys.readouterr().err

    def test_preload_listing_failure_falls_back_to_per_identifier_resolve(self) -> None:
        """fetch_report_suites_raw failing is best-effort: the resolve loop falls back
        to preloaded_suites=None (not some other value) and resolves each identifier
        on its own, exactly as before the listing-once optimization existed."""
        from aa_auto_sdr.core.exceptions import ApiError

        patches = _patch_fetchers()
        _enter_all(patches)
        try:
            with (
                patch.object(inv_command.fetch, "fetch_report_suites_raw", side_effect=ApiError("listing failed")),
                patch.object(inv_command.fetch, "resolve_rsid", side_effect=_stub_resolve_rsid) as resolve_mock,
            ):
                exit_code = inv_command.run(rsids=["rs1"], profile=None, format_name="json")
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        # The fallback must hand resolve_rsid exactly None — a wrong value (e.g. a
        # stub or partial listing) would silently change matching inputs.
        assert resolve_mock.call_count == 1
        assert resolve_mock.call_args.kwargs["preloaded_suites"] is None


class TestRunClassificationFetchStatus:
    def test_non_healthy_cls_marks_fetch_status(self, capsys: pytest.CaptureFixture[str]) -> None:
        """A degraded classification fetch records fetch_status on the per-RSID row."""
        degraded = _StubFetchOutcome(data=[], status="degraded", expansion_level="minimal")
        patches = _patch_fetchers(cls_outcome=degraded)
        _enter_all(patches)
        try:
            inv_command.run(
                rsids=["rs1"],
                profile=None,
                format_name="json",
            )
        finally:
            _exit_all(patches)
        payload = _json.loads(capsys.readouterr().out)
        assert payload["per_rsid"][0]["fetch_status"]["classifications"]["status"] == "degraded"


class TestRunTableFooter:
    def test_table_footer_printed_when_fetch_degraded(self, capsys: pytest.CaptureFixture[str]) -> None:
        """When a row carries a non-healthy fetch_status, the table emits a footer."""
        degraded = _StubFetchOutcome(data=[], status="degraded", expansion_level="minimal")
        patches = _patch_fetchers(vrs_outcome=degraded)
        _enter_all(patches)
        try:
            exit_code = inv_command.run(
                rsids=["rs1"],
                profile=None,
                format_name="table",
            )
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        out = capsys.readouterr().out
        assert "fetch degraded" in out
        assert "may be inaccurate" in out


class TestPrintTableAlignment:
    def test_per_rsid_counts_align_when_labels_exceed_forty_chars(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Long rsid + name labels must not push their counts out of the column."""
        rows = [
            {"rsid": "short", "name": "S", "counts": dict.fromkeys(_COMPONENT_TYPES, 1)},
            {
                "rsid": "egeo1xxpnwcidevangelists",
                "name": "Demo Data Evangelists",
                "counts": dict.fromkeys(_COMPONENT_TYPES, 2),
            },
        ]
        inv_command._print_table(rows, _aggregate(rows))
        out = capsys.readouterr().out
        lines = [line for line in out.splitlines() if line.startswith("  ") and "/" in line]
        assert len(lines) == 2
        assert lines[0].index("1/1/1") == lines[1].index("2/2/2")


class TestRunDedupe:
    @pytest.mark.parametrize("idents", [["demo.prod", "Demo Production"], ["demo.prod", "demo.prod"]])
    def test_repeated_report_suite_counts_once(self, idents: list[str], capsys: pytest.CaptureFixture[str]) -> None:
        def resolve(_client, ident, name_match="insensitive", preloaded_suites=None):
            return (["demo.prod"], ident != "demo.prod")

        patches = _patch_fetchers()
        patches.append(patch.object(inv_command.fetch, "resolve_rsid", side_effect=resolve))
        _enter_all(patches)
        try:
            exit_code = inv_command.run(rsids=idents, profile=None, format_name="json")
        finally:
            _exit_all(patches)
        assert exit_code == ExitCode.OK.value
        payload = _json.loads(capsys.readouterr().out)
        assert payload["report_suites_count"] == 1
        assert [r["rsid"] for r in payload["per_rsid"]] == ["demo.prod"]
        assert payload["totals"]["dimensions"] == 100
