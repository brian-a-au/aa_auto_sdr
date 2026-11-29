"""Every command that builds a client reads the HTTP status of the company check.

Rules L2.5 and L2.6 of the Adobe credentials standard. HTTP 401 or 403 from
Analytics discovery, or an answer with no company, means that access is
missing (exit 11). A 429 or a 5xx that is still there after the retries,
another 4xx, or an answer the tool cannot read is an API error (exit 12)
that names the status. No answer is an API error too, as before.

The SDK here keeps its own `Login.getCompanyId` and `AdobeRequest.getData`
code. Only the HTTP session is replaced (`sdk_with_discovery`), so these
tests show what a user saw before the change as well: the SDK hid the
status, and every answer without a company list gave the "no Analytics
company" message with exit 11. No test calls Adobe.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
import requests

from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core.exit_codes import ExitCode
from tests._discovery_fakes import sdk_with_discovery

# Made-up values. None of them has the form of a real Adobe secret.
_CRED = {
    "org_id": "TESTORG0000000000000000@AdobeOrg",
    "client_id": "aaaabbbbccccdddd11112222333334444",
    "secret": "made-up-test-value-0000",
    "scopes": "openid,AdobeID,additional_info.projectedProductContext",
}

NO_COMPANY = (
    "Sign-in worked, but this credential sees no Analytics company. In the Adobe Admin Console, "
    "add the credential's technical account to an Analytics product profile."
)
UNREADABLE = "Adobe Analytics answered the company check with HTTP 200, but the tool could not read the answer."


def _busy(status: int) -> str:
    return f"Adobe Analytics answered the company check with HTTP {status} after the retries. Wait a few minutes and try again."


# (answer from discovery, exit code, stderr prefix, error class in the JSON envelope, message)
ANSWERS: list[Any] = [
    pytest.param(
        (401, {"error_code": "401013"}), ExitCode.AUTH, "auth error", "NoCompanyAccessError", NO_COMPANY, id="401"
    ),
    pytest.param(
        (403, {"error_code": "403025"}), ExitCode.AUTH, "auth error", "NoCompanyAccessError", NO_COMPANY, id="403"
    ),
    pytest.param(
        (429, {"error_code": "429050"}), ExitCode.API, "api error", "ProductCheckFailedError", _busy(429), id="429"
    ),
    pytest.param(
        (503, ValueError("not JSON")), ExitCode.API, "api error", "ProductCheckFailedError", _busy(503), id="503"
    ),
    pytest.param(
        (404, {"error_code": "404"}),
        ExitCode.API,
        "api error",
        "ProductCheckFailedError",
        "Adobe Analytics answered the company check with HTTP 404.",
        id="404",
    ),
    pytest.param(
        (200, ValueError("not JSON")), ExitCode.API, "api error", "ProductCheckFailedError", UNREADABLE, id="not-json"
    ),
    pytest.param(
        requests.ConnectionError("the network is down"),
        ExitCode.API,
        "api error",
        "ApiError",
        "auth bootstrap failed at getCompanyId: ConnectionError: the network is down",
        id="no-answer",
    ),
]


@pytest.fixture
def prod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary home with the profile `prod`, and an empty working folder."""
    folder = tmp_path / "home" / ".aa" / "orgs" / "prod"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps(_CRED), encoding="utf-8")
    (folder / "config.json").chmod(0o600)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "AA_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(work)
    yield work
    # run() replaces the root handlers, like the other CLI tests.
    for handler in list(logging.getLogger().handlers):
        logging.getLogger().removeHandler(handler)
        handler.close()


def _cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = run(["--quiet", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# Each command builds a client. The flags keep the run offline after the company check.
COMMANDS: list[Any] = [
    pytest.param(["RS1"], id="report"),
    pytest.param(["RS1", "RS2"], id="batch"),
    pytest.param(["--batch", "RS1", "RS2", "--workers", "2"], id="batch-parallel"),
    pytest.param(["RS1", "--format", "notion"], id="report-notion"),
    pytest.param(["RS1", "--watch", "--interval", "1h", "--snapshot-dir", "snaps"], id="watch"),
    pytest.param(["--list-reportsuites"], id="list-reportsuites"),
    pytest.param(["--list-virtual-reportsuites"], id="list-virtual-reportsuites"),
    pytest.param(["--describe-reportsuite", "RS1"], id="describe-reportsuite"),
    pytest.param(["--list-metrics", "RS1"], id="list-metrics"),
    pytest.param(["--list-dimensions", "RS1"], id="list-dimensions"),
    pytest.param(["--list-segments", "RS1"], id="list-segments"),
    pytest.param(["--list-calculated-metrics", "RS1"], id="list-calculated-metrics"),
    pytest.param(["--list-classification-datasets", "RS1"], id="list-classification-datasets"),
    pytest.param(["--interactive"], id="interactive"),
    pytest.param(["--stats"], id="stats"),
    pytest.param(["--inventory-summary"], id="inventory-summary"),
]


@pytest.mark.parametrize(("answer", "exit_code", "prefix", "error_type", "message"), ANSWERS)
@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_reports_the_company_check(
    prod: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    answer: Any,
    exit_code: ExitCode,
    prefix: str,
    error_type: str,
    message: str,
) -> None:
    monkeypatch.setenv("NOTION_TOKEN", "made-up-notion-value")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "00000000000000000000000000000000")
    sdk, _session = sdk_with_discovery(monkeypatch, answer)
    code, out, err = _cli([*command, "--profile", "prod", "--max-retries", "0"], capsys)
    assert code == exit_code.value
    assert f"{prefix}: {message}\n" in err
    if exit_code is ExitCode.API:
        assert NO_COMPANY not in err
    assert out == ""
    sdk.Analytics.assert_not_called()  # the run stopped at the company check


@pytest.mark.parametrize(("answer", "exit_code", "prefix", "error_type", "message"), ANSWERS)
@pytest.mark.parametrize(
    "command",
    [
        pytest.param(["RS1", "--format", "json", "--output", "-"], id="report-stdout"),
        pytest.param(["RS1", "--agent-mode", "--output", "-"], id="report-agent-mode"),
    ],
)
def test_report_to_stdout_gives_the_json_error_envelope(
    prod: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    answer: Any,
    exit_code: ExitCode,
    prefix: str,
    error_type: str,
    message: str,
) -> None:
    sdk_with_discovery(monkeypatch, answer)
    code, out, err = _cli([*command, "--profile", "prod", "--max-retries", "0"], capsys)
    assert code == exit_code.value
    assert out == ""
    envelopes = [json.loads(line) for line in err.splitlines() if line.startswith('{"error"')]
    assert len(envelopes) == 1
    envelope = envelopes[0]["error"]
    assert envelope["code"] == exit_code.value
    assert envelope["type"] == error_type
    assert envelope["message"] == message
    assert envelope["hint"]


@pytest.mark.parametrize(
    ("answer", "record"),
    [
        pytest.param((401, {}), ("auth_failure reason=discovery_refused status=401", "AuthError"), id="401"),
        pytest.param((403, {}), ("auth_failure reason=discovery_refused status=403", "AuthError"), id="403"),
        pytest.param((429, {}), (f"company_check_failed {_busy(429)}", "ProductCheckFailedError"), id="429"),
        pytest.param((503, {}), (f"company_check_failed {_busy(503)}", "ProductCheckFailedError"), id="503"),
        pytest.param(
            (404, {}),
            (
                "company_check_failed Adobe Analytics answered the company check with HTTP 404.",
                "ProductCheckFailedError",
            ),
            id="404",
        ),
        pytest.param(
            (200, ValueError("not JSON")),
            (f"company_check_failed {UNREADABLE}", "ProductCheckFailedError"),
            id="not-json",
        ),
    ],
)
def test_json_log_names_the_company_check_failure(
    prod: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: Any,
    record: tuple[str, str],
) -> None:
    """`--log-format json` (also set by `--agent-mode`) has one ERROR record for the failed company check."""
    sdk_with_discovery(monkeypatch, answer)
    code, _, err = _cli(["RS1", "--agent-mode", "--output", "-", "--profile", "prod", "--max-retries", "0"], capsys)
    assert code in (ExitCode.AUTH.value, ExitCode.API.value)
    records = [json.loads(line) for line in err.splitlines() if line.startswith('{"timestamp"')]
    errors = [(r["message"], r["error_class"]) for r in records if r["level"] == "ERROR"]
    assert errors == [record]


@pytest.mark.parametrize(("answer", "exit_code", "prefix", "error_type", "message"), ANSWERS)
def test_discovery_command_with_json_output_keeps_stdout_empty(
    prod: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: Any,
    exit_code: ExitCode,
    prefix: str,
    error_type: str,
    message: str,
) -> None:
    """The discovery commands print an error as one `auth error:` or `api error:` line, also with JSON output."""
    sdk_with_discovery(monkeypatch, answer)
    code, out, err = _cli(
        ["--list-reportsuites", "--format", "json", "--output", "-", "--profile", "prod", "--max-retries", "0"], capsys
    )
    assert code == exit_code.value
    assert out == ""
    assert f"{prefix}: {message}\n" in err


@pytest.mark.parametrize(
    "command",
    [pytest.param(["RS1"], id="report"), pytest.param(["--list-reportsuites"], id="list-reportsuites")],
)
@pytest.mark.parametrize("status", [429, 503])
def test_a_busy_answer_is_retried_under_max_retries(
    prod: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: list[str], status: int
) -> None:
    _, session = sdk_with_discovery(monkeypatch, (status, {}))
    code, _, err = _cli([*command, "--profile", "prod", "--max-retries", "2"], capsys)
    assert code == ExitCode.API.value
    assert session.calls == 3
    assert f"api error: {_busy(status)}\n" in err


def test_a_busy_answer_that_clears_lets_the_run_go_on(
    prod: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sdk, session = sdk_with_discovery(monkeypatch, (503, {}), (429, {}), [{"globalCompanyId": "testco0"}])
    sdk.Analytics.return_value.getReportSuites.return_value = []
    code, _, err = _cli(["--list-reportsuites", "--profile", "prod", "--max-retries", "2"], capsys)
    assert session.calls == 3
    sdk.Analytics.assert_called_once_with("testco0")
    assert "api error" not in err
    assert "auth error" not in err
    assert code == ExitCode.OK.value


def test_401_and_403_are_not_retried(
    prod: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for status in (401, 403):
        _, session = sdk_with_discovery(monkeypatch, (status, {}))
        code, _, _ = _cli(["RS1", "--profile", "prod", "--max-retries", "3"], capsys)
        assert code == ExitCode.AUTH.value
        assert session.calls == 1


def test_an_answer_with_no_company_is_still_no_access(
    prod: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sdk_with_discovery(monkeypatch, [])
    code, out, err = _cli(["RS1", "--format", "json", "--output", "-", "--profile", "prod"], capsys)
    assert code == ExitCode.AUTH.value
    assert out == ""
    assert json.loads(err.splitlines()[-1])["error"]["message"] == NO_COMPANY
