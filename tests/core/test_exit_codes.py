"""core/exit_codes.py — central ExitCode IntEnum + ROWS + EXPLANATIONS."""

from __future__ import annotations

from aa_auto_sdr.core.exit_codes import EXPLANATIONS, ROWS, ExitCode


def test_every_existing_exit_code_in_enum() -> None:
    """No code changes its number or goes away: scripts compare these."""
    assert {code.value: code.name for code in ExitCode} == {
        0: "OK",
        1: "GENERIC",
        2: "USAGE",
        3: "WARN",
        10: "CONFIG",
        11: "AUTH",
        12: "API",
        13: "NOT_FOUND",
        14: "PARTIAL_SUCCESS",
        15: "OUTPUT",
        16: "SNAPSHOT",
        17: "QUALITY",
    }


def test_intenum_compares_to_int() -> None:
    assert ExitCode.OK == 0
    assert ExitCode.SNAPSHOT == 16


def test_quality_exit_code_is_17() -> None:
    assert ExitCode.QUALITY.value == 17


def test_explain_exit_code_17_succeeds(capsys) -> None:
    from aa_auto_sdr.__main__ import main

    rc = main(["--explain-exit-code", "17"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "17" in out
    assert "Quality" in out
    assert "--fail-on-quality" in out


def test_rows_has_one_entry_per_enum_value() -> None:
    """ROWS structure must be complete — used by --exit-codes table."""
    enum_values = {c.value for c in ExitCode}
    rows_values = {code.value for code, _meaning in ROWS}
    assert enum_values == rows_values


def test_rows_meanings_are_one_line() -> None:
    for _code, meaning in ROWS:
        assert "\n" not in meaning
        assert len(meaning) > 0
        assert len(meaning) < 80


def test_rows_sorted_by_code() -> None:
    codes = [c.value for c, _m in ROWS]
    assert codes == sorted(codes)


def test_explanations_complete() -> None:
    """EXPLANATIONS has an entry for every enum value."""
    for code in ExitCode:
        assert code in EXPLANATIONS
        assert len(EXPLANATIONS[code]) > 50


def test_output_explanation_names_notion_request_failure() -> None:
    """--format notion and --push-to-notion exit 15 when a Notion request fails."""
    text = EXPLANATIONS[ExitCode.OUTPUT]
    assert "Notion request failed" in text
    assert "NOTION_PARENT_PAGE_ID" in text


def test_snapshot_explanation_covers_git_commit_and_push_failures() -> None:
    """--git-commit / --git-push failures exit 16, so the explanation names
    them as a cause and says what to try. The envelope hint (the first
    remediation line) stays the path check for the existing causes."""
    from aa_auto_sdr.output.error_envelope import _hint_for

    text = EXPLANATIONS[ExitCode.SNAPSHOT]
    causes, _, remedies = text.partition("What to try:")
    assert "`--git-commit`" in causes
    assert "`--git-push`" in causes
    assert "git status" in remedies
    assert "user.email" in remedies
    assert _hint_for(ExitCode.SNAPSHOT.value) == "Verify the path with `ls`."


def test_explanations_have_what_to_try_section_for_failures() -> None:
    """Failure codes (>=1) should include a 'What to try:' remediation block."""
    for code in ExitCode:
        if code == ExitCode.OK:
            continue
        assert "What to try:" in EXPLANATIONS[code], f"missing remediation for {code.name}"


def test_auth_explanation_lists_verified_minimum_three_scopes() -> None:
    """M-3: AUTH explanation must say verified-minimum 3 scopes, not 5.

    Aligns with 4fcf155 and CLAUDE.md doctrine."""
    text = EXPLANATIONS[ExitCode.AUTH]
    assert "verified-minimum" in text
    assert "openid,AdobeID," in text
    assert "additional_info.projectedProductContext" in text
    # The two recommended-but-not-required scopes should be called out as
    # *recommended* (not as part of the required set).
    assert "recommended" in text
    assert "read_organizations" in text
    assert "additional_info.job_function" in text


def test_corrupt_snapshot_retains_snapshot_exit_code(tmp_path, capsys) -> None:
    import json

    from aa_auto_sdr.cli.commands import diff
    from aa_auto_sdr.core.exceptions import SnapshotCorruptError, SnapshotSchemaError

    assert issubclass(SnapshotCorruptError, SnapshotSchemaError)
    path = tmp_path / "malformed.json"
    path.write_text('{"schema": "aa-sdr-snapshot/v4"}', encoding="utf-8")
    rc = diff.run(a=str(path), b=str(path), format_name="json", output="-", profile=None)
    assert rc == ExitCode.SNAPSHOT
    captured = capsys.readouterr()
    assert captured.out == ""
    error = json.loads(captured.err)["error"]
    assert error["code"] == ExitCode.SNAPSHOT
    assert error["type"] == "SnapshotCorruptError"
