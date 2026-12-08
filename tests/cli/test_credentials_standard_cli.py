"""`--config`, `--format json` on the config commands, and the two results of `--profile-test`.

The sign-in request and the SDK are replaced in every test. Nothing here calls Adobe.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
import requests

from aa_auto_sdr.api import sign_in
from aa_auto_sdr.api.sign_in import StepResult
from aa_auto_sdr.cli.commands import completion
from aa_auto_sdr.cli.commands import profiles as profiles_cmd
from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core import notices
from aa_auto_sdr.core.credentials import Credentials
from aa_auto_sdr.core.exceptions import ApiError, AuthError, NoCompanyAccessError, ProductCheckFailedError
from aa_auto_sdr.core.exit_codes import ExitCode
from tests._discovery_fakes import Answer, answer_discovery, companies_body

A = {
    "org_id": "A1B2C3D4E5F6A7B8C9D0E1F2@AdobeOrg",
    "client_id": "aaaa1111bbbb2222cccc3333dddd4444",
    "secret": "fake-secret-A-not-a-credential-0001",
    "scopes": "openid,AdobeID,additional_info.projectedProductContext",
}
B = {
    "org_id": "B9B8B7B6B5B4B3B2B1B0BABB@AdobeOrg",
    "client_id": "bbbb5555cccc6666dddd7777eeee8888",
    "secret": "fake-secret-B-not-a-credential-0002",
    "scopes": "openid,AdobeID,read_organizations",
}

posix_only = pytest.mark.skipif(os.name == "nt", reason="mode bits do not describe access on Windows")


def _write(path: Path, data: dict[str, Any], mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary home and working folder. Returns the working folder."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(work)
    return work


def _profile(tmp_path: Path, name: str, data: dict[str, Any], mode: int = 0o600) -> Path:
    return _write(tmp_path / "home" / ".aa" / "orgs" / name / "config.json", data, mode)


def _cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = run(["--quiet", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --- --config --------------------------------------------------------------


def test_config_flag_is_used_by_show_config(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write(tmp_path / "cred.json", A)
    _write(home / "config.json", B)
    code, out, err = _cli(["--show-config", "--config", str(path)], capsys)
    assert code == ExitCode.OK.value
    assert out == (
        f"source:    config:{path}\n"
        f"org_id:    {A['org_id']}\n"
        "client_id: aaaa****4444\n"
        "secret:    ****\n"
        f"scopes:    {A['scopes']}\n"
    )
    assert err == ""


def test_config_flag_with_profile_is_a_usage_error(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    _profile(tmp_path, "prod", B)
    for command in (["--show-config"], ["--config-status"], ["--list-reportsuites"]):
        code, out, err = _cli([*command, "--profile", "prod", "--config", str(path)], capsys)
        assert code == ExitCode.USAGE.value
        assert out == ""
        assert (
            err
            == "Error [profile_and_config_both_given]: --profile and --config cannot be used together. Give one of them.\n"
        )


@pytest.mark.parametrize("command", ["--config-status", "--show-config"])
def test_config_flag_with_profile_is_a_json_problem_in_the_config_check(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    """The config check prints its JSON for this problem too, and the exit code stays 2."""
    path = _write(tmp_path / "cred.json", A)
    _profile(tmp_path, "prod", B)
    code, out, err = _cli([command, "--format", "json", "--profile", "prod", "--config", str(path)], capsys)
    assert code == ExitCode.USAGE.value
    report = json.loads(out)
    assert report["schema"] == "adobe-credentials/v1/config-check"
    assert report["ok"] is False
    assert report["profile"] == "prod"
    assert report["sources"] == []
    assert [problem["code"] for problem in report["problems"]] == ["profile_and_config_both_given"]
    assert (
        err
        == "Error [profile_and_config_both_given]: --profile and --config cannot be used together. Give one of them.\n"
    )
    assert A["secret"] not in out + err
    assert B["secret"] not in out + err


def test_config_flag_with_profile_test_is_a_usage_error_that_names_profile_test(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    _profile(tmp_path, "prod", B)
    code, out, err = _cli(["--profile-test", "prod", "--config", str(path)], capsys)
    assert code == ExitCode.USAGE.value
    assert out == ""
    assert (
        err
        == "Error [profile_and_config_both_given]: --profile-test and --config cannot be used together. Give one of them.\n"
    )


def test_config_flag_beats_the_profile_variable(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    _profile(tmp_path, "other", B)
    monkeypatch.setenv("AA_PROFILE", "other")
    code, out, _ = _cli(["--config-status", "--config", str(path)], capsys)
    assert code == ExitCode.OK.value
    assert f"  1. --config={path}" in out
    assert "aaaa****4444" in out


def test_config_flag_does_not_leak_into_the_next_run(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    assert _cli(["--validate-config", "--config", str(path)], capsys)[0] == ExitCode.OK.value
    assert _cli(["--validate-config"], capsys)[0] == ExitCode.CONFIG.value


def test_config_flag_is_in_help_and_in_every_completion(capsys: pytest.CaptureFixture[str]) -> None:
    for shell, marker in (("bash", "--config "), ("zsh", "--config "), ("fish", "-l config\n")):
        assert completion.run_completion(shell) == 0
        assert marker in capsys.readouterr().out


def test_render_from_refuses_config(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write(tmp_path / "cred.json", A)
    code, _, err = _cli(["--render-from", "x.json", "--config", str(path)], capsys)
    assert code == ExitCode.USAGE.value
    assert "--config" in err


# --- --show-config and --config-status ------------------------------------


def test_show_config_json_is_the_config_check(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(home / "config.json", A)
    code, out, err = _cli(["--show-config", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.OK.value
    assert err == ""
    assert report["schema"] == "adobe-credentials/v1/config-check"
    assert report["tool"] == "aa_auto_sdr"
    assert report["product"] == "aa"
    assert report["ok"] is True
    assert report["credential"] == {
        "org_id": A["org_id"],
        "client_id": "aaaa****4444",
        "secret_set": True,
        "scopes": A["scopes"],
    }
    assert report["sources"] == [
        {
            "kind": "default_config",
            "name": "config.json",
            "path": str(home / "config.json"),
            "used": True,
            "fields": ["org_id", "client_id", "secret", "scopes"],
            "skipped": None,
        }
    ]


def test_show_config_json_with_no_credential(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _cli(["--show-config", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.CONFIG.value
    assert report["ok"] is False
    assert report["credential"] == {"org_id": None, "client_id": None, "secret_set": False, "scopes": None}
    assert [p["code"] for p in report["problems"]] == ["no_credential"]
    assert "Error [no_credential]: No credentials found." in err


def test_show_config_text_failure_is_unchanged(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _cli(["--show-config"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert "Error [no_credential]: No credentials found." in err


@pytest.mark.parametrize("flag", ["--show-config", "--config-status"])
def test_agent_mode_alone_keeps_the_text_output(home: Path, capsys: pytest.CaptureFixture[str], flag: str) -> None:
    _write(home / "config.json", A)
    code, out, _ = _cli([flag, "--agent-mode"], capsys)
    assert code == ExitCode.OK.value
    assert "client_id: aaaa****4444" in out
    assert not out.lstrip().startswith("{")
    code, out, _ = _cli([flag, "--agent-mode", "--format", "json"], capsys)
    assert json.loads(out)["ok"] is True


def test_another_format_value_keeps_the_text_output(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(home / "config.json", A)
    code, out, _ = _cli(["--show-config", "--format", "excel"], capsys)
    assert code == ExitCode.OK.value
    assert out.startswith("source:    config.json\n")


def test_config_status_text_names_the_partial_source_and_matches_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLIENT_ID", B["client_id"])
    _write(home / "config.json", A)
    code, out, err = _cli(["--config-status"], capsys)
    assert code == ExitCode.CONFIG.value
    assert (
        "  2. env vars                      ✗ incomplete, the lookup stops here (missing: org_id, secret, scopes)"
        in out
    )
    assert "  4. config.json (cwd)             ⊘ skipped" in out
    assert "MATCHED" not in out
    assert (
        "Error [partial_source]: The environment variables set some credential fields and not ORG_ID, SECRET, SCOPES."
        in err
    )
    assert "notice:" not in err
    assert A["secret"] not in out + err


def test_config_status_json_failure_keeps_the_exit_code(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(home / "config.json", {"org_id": A["org_id"]})
    code, out, err = _cli(["--config-status", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.CONFIG.value
    assert report["ok"] is False
    assert report["problems"][0]["code"] == "partial_source"
    assert report["problems"][0]["missing"] == ["client_id", "secret", "scopes"]
    assert report["sources"][0]["skipped"] == "partial"
    assert report["notices"] == []
    assert "Error [partial_source]: The config.json file set some credential fields and not" in err


@posix_only
def test_profile_show_masks_and_warns_about_a_readable_file(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _profile(tmp_path, "prod", A, mode=0o644)
    code, out, err = _cli(["--profile-show", "prod"], capsys)
    assert code == ExitCode.OK.value
    assert "client_id:  aaaa****4444\n" in out
    assert "secret:     ****\n" in out
    assert A["secret"] not in out + err
    assert err.startswith(f"warning: {path} holds a credential")
    assert err.count("\n") == 1


def test_profile_show_refuses_an_invalid_name(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _cli(["--profile-show", "../other"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert "Error [invalid_profile_name]: invalid profile name '../other'" in err


# --- --profile-test --------------------------------------------------------


def _creds(secret: str = A["secret"]) -> Credentials:
    return Credentials(org_id=A["org_id"], client_id=A["client_id"], secret=secret, scopes=A["scopes"], source="x")


def _answer(monkeypatch: pytest.MonkeyPatch, status: int, body: Any) -> list[dict[str, str]]:
    sent: list[dict[str, str]] = []

    def fake_post(url: str, data: dict[str, str]) -> Answer:
        sent.append({"url": url, **data})
        return Answer(status, body)

    monkeypatch.setattr(sign_in, "_post", fake_post)
    return sent


def test_token_request_sends_the_credential_as_form_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _answer(monkeypatch, 200, {"access_token": "stub-token", "expires_in": 86399})
    assert sign_in.request_token(_creds()) == StepResult(ok=True)
    assert sent == [
        {
            "url": "https://ims-na1.adobelogin.com/ims/token/v3",
            "grant_type": "client_credentials",
            "client_id": A["client_id"],
            "client_secret": A["secret"],
            "scope": A["scopes"],
        }
    ]


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (200, {"page": "login"}, "unreachable"),
        (200, ValueError("not json"), "unreachable"),
        (200, ["access_token"], "unreachable"),
        (400, {"error": "invalid_client", "error_description": "invalid client_id parameter"}, "bad_client_id"),
        (401, {"error": "invalid_client", "error_description": "invalid client_secret parameter"}, "bad_secret"),
        (401, {"error": "invalid_client", "error_description": "Invalid Client Secret"}, "bad_secret"),
        (307, ValueError("not json"), "unreachable"),
        (302, {"error": "invalid_client"}, "unreachable"),
        (400, {"error": "invalid_client"}, "bad_client_id"),
        (400, {"error": "invalid_scope", "error_description": "scope is not allowed"}, "scopes_rejected"),
        (503, {"error": "server_error", "error_description": "try later"}, "sign_in_failed"),
        (502, ValueError("not json"), "sign_in_failed"),
    ],
)
def test_token_answer_codes(monkeypatch: pytest.MonkeyPatch, status: int, body: Any, code: str) -> None:
    _answer(monkeypatch, status, body)
    result = sign_in.request_token(_creds())
    assert (result.ok, result.code, result.no_answer) == (False, code, False)
    assert result.message


def test_network_error_is_unreachable_with_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests

    def fail(url: str, data: dict[str, str]) -> Answer:
        raise requests.Timeout("timed out")

    monkeypatch.setattr(sign_in, "_post", fail)
    result = sign_in.request_token(_creds())
    assert (result.ok, result.code, result.no_answer) == (False, "unreachable", True)


def test_post_makes_one_form_request_with_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests

    seen: list[tuple[str, dict[str, str], Any]] = []

    def fake(url: str, *, data: dict[str, str], timeout: Any, allow_redirects: bool) -> Answer:
        # A redirect must not be followed: a 307 or 308 would send the secret on.
        assert allow_redirects is False
        seen.append((url, data, timeout))
        return Answer(200, {"access_token": "stub-token"})

    monkeypatch.setattr(requests, "post", fake)
    assert sign_in.request_token(_creds()).ok is True
    assert len(seen) == 1
    assert seen[0][0] == sign_in.IMS_SIGN_IN_URL
    assert seen[0][2] == (10, 60)


def test_adobe_message_is_cut_and_holds_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = A["secret"]
    description = f"client_secret={secret} was refused for {secret}. " + "x" * 400
    _answer(monkeypatch, 400, {"error": "other", "error_description": description})
    result = sign_in.request_token(_creds())
    assert result.code == "sign_in_failed"
    assert result.message is not None
    assert secret not in result.message
    # The text from Adobe is cut to 200 characters after the secret is removed.
    # The tool's own words before it do not count.
    prefix = "Adobe answered HTTP 400: "
    assert result.message.startswith(f"{prefix}client_secret=[REDACTED] was refused for ****.")
    assert len(result.message) == len(prefix) + 200


def test_adobe_message_shows_the_client_id_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    description = f"client {A['client_id']} is disabled"
    _answer(monkeypatch, 400, {"error": "other", "error_description": description})
    result = sign_in.request_token(_creds())
    assert result.message == "Adobe answered HTTP 400: client aaaa****4444 is disabled"


@pytest.mark.parametrize(("body", "detail"), [({"error": "access_denied"}, "error access_denied"), ({}, "no message")])
def test_adobe_answer_without_a_description(monkeypatch: pytest.MonkeyPatch, body: Any, detail: str) -> None:
    _answer(monkeypatch, 403, body)
    assert sign_in.request_token(_creds()).message == f"Adobe answered HTTP 403: {detail}"


class _Client:
    company_id = "testco0"


def _no_answer(error: ApiError) -> ApiError:
    """An ApiError of the bootstrap for a request that got no answer."""
    error.no_answer = True
    return error


def _company(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[Any]:
    from aa_auto_sdr.api import client as api_client

    calls: list[Any] = []

    def from_credentials(cls: Any, creds: Any, *, company_id: Any = None, retry_policy: Any = None) -> Any:
        calls.append(creds)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(api_client.AaClient, "from_credentials", classmethod(from_credentials))
    return calls


def test_profile_test_pass_reports_both_results(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _company(monkeypatch, _Client())
    code, out, err = _cli(["--profile-test", "prod"], capsys)
    assert code == ExitCode.OK.value
    assert out == "sign-in: ok\ncompany check: ok\nPASS: profile 'prod' authenticated; company_id=testco0\n"
    assert "stub-token" not in out + err

    code, out, _ = _cli(["--profile-test", "prod", "--format", "json"], capsys)
    assert code == ExitCode.OK.value
    assert json.loads(out) == {
        "schema": "adobe-credentials/v1/live-test",
        "tool": "aa_auto_sdr",
        "tool_version": json.loads(out)["tool_version"],
        "product": "aa",
        "ok": True,
        "source": {"kind": "flag_profile", "name": "profile prod"},
        "profile": "prod",
        "sign_in": {"ok": True, "code": None, "message": None},
        "product_access": {"ok": True, "code": None, "message": None},
        "company_id": "testco0",
    }


def test_profile_test_failed_sign_in_does_not_run_the_company_check(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 401, {"error": "invalid_client", "error_description": "invalid client_secret parameter"})
    calls = _company(monkeypatch, _Client())
    code, out, _ = _cli(["--profile-test", "prod"], capsys)
    assert code == ExitCode.AUTH.value
    lines = out.splitlines()
    assert lines[0].startswith("sign-in: FAIL [bad_secret] Adobe knows the client ID and rejected the secret.")
    assert lines[1] == "company check: not run"
    assert lines[2].startswith("FAIL [auth]: Adobe knows the client ID and rejected the secret.")
    assert calls == []


def test_profile_test_network_failure_at_sign_in_exits_with_the_api_code(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    monkeypatch.setattr(profiles_cmd, "request_token", lambda _c: sign_in._failed("unreachable", no_answer=True))
    code, out, _ = _cli(["--profile-test", "prod", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.API.value
    assert report["sign_in"]["code"] == "unreachable"
    assert report["product_access"] == {"ok": None, "code": None, "message": None}
    code, out, _ = _cli(["--profile-test", "prod"], capsys)
    assert "FAIL [api]: " in out


@pytest.mark.parametrize(
    ("error", "code", "exit_code", "label"),
    [
        (NoCompanyAccessError("this credential sees no Analytics company"), "no_product_access", ExitCode.AUTH, "auth"),
        (AuthError("no globalCompanyId"), "unreachable", ExitCode.AUTH, "auth"),
        (_no_answer(ApiError("auth bootstrap failed")), "unreachable", ExitCode.API, "api"),
        (ApiError("auth bootstrap failed"), "product_check_failed", ExitCode.API, "api"),
        (
            ProductCheckFailedError("Adobe Analytics answered with HTTP 404."),
            "product_check_failed",
            ExitCode.API,
            "api",
        ),
    ],
)
def test_profile_test_company_check_failures(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    code: str,
    exit_code: ExitCode,
    label: str,
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _company(monkeypatch, error)
    rc, out, _ = _cli(["--profile-test", "prod"], capsys)
    assert rc == exit_code.value
    assert out == f"sign-in: ok\ncompany check: FAIL [{code}] {error}\nFAIL [{label}]: {error}\n"
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json"], capsys)
    report = json.loads(out)
    assert rc == exit_code.value
    assert report["ok"] is False
    assert report["sign_in"] == {"ok": True, "code": None, "message": None}
    assert report["product_access"] == {"ok": False, "code": code, "message": str(error)}


def test_profile_test_config_failure(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _cli(["--profile-test", "missing"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out.startswith("FAIL [config]: Profile 'missing' not found")
    assert "sign-in" not in out
    code, out, _ = _cli(["--profile-test", "missing", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.CONFIG.value
    assert report["ok"] is False
    assert report["sign_in"] == {"ok": None, "code": None, "message": None}
    assert [p["code"] for p in report["problems"]] == ["profile_not_found"]


def test_profile_test_agent_mode_alone_keeps_the_text_output(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _company(monkeypatch, _Client())
    code, out, _ = _cli(["--profile-test", "prod", "--agent-mode"], capsys)
    assert code == ExitCode.OK.value
    assert out.endswith("PASS: profile 'prod' authenticated; company_id=testco0\n")


def test_no_company_message_is_the_same_in_every_command() -> None:
    """Rule L2.6: one message for "no access". The SDK bootstrap raises it for every command."""
    from unittest.mock import MagicMock, patch

    from aa_auto_sdr.api.client import AaClient

    login = MagicMock()
    answer_discovery(login, [])
    with (
        patch("aanalytics2.configure"),
        patch("aanalytics2.Login", return_value=login),
        pytest.raises(NoCompanyAccessError) as caught,
    ):
        AaClient.from_credentials(_creds())
    assert str(caught.value) == (
        "Sign-in worked, but this credential sees no Analytics company. In the Adobe Admin Console, "
        "add the credential's technical account to an Analytics product profile."
    )


# --- the profile name and per-profile folders ------------------------------

_UNSAFE_NAMES = ["../x", "..", ".", "a/b", "a\\b", "/etc/passwd"]


@pytest.mark.parametrize("name", _UNSAFE_NAMES)
@pytest.mark.parametrize(
    "command",
    [
        ["--list-snapshots"],
        ["--prune-snapshots", "--keep-last", "1", "--dry-run"],
        ["--diff", "rs1@latest", "rs1@previous"],
        ["rs1", "--trending-window", "30d"],
        ["rs1", "--compare-with-prev"],
        ["--render-from", "rs1@latest"],
        ["rs1", "--snapshot"],
        ["rs1", "--watch", "--interval", "1h"],
        ["--batch", "rs1", "rs2", "--auto-snapshot"],
    ],
    ids=" ".join,
)
def test_unsafe_profile_name_never_reaches_a_snapshot_path(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str], name: str
) -> None:
    code, out, err = _cli([*command, "--profile", name], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert f"Error [invalid_profile_name]: invalid profile name '{name}'" in err
    assert not (tmp_path / "home").exists(), "a folder was created from the name"
    assert [p.name for p in tmp_path.iterdir()] == ["work"]


@pytest.mark.parametrize("name", [*_UNSAFE_NAMES, "", "my store", ".hidden"])
def test_snapshot_dir_refuses_an_invalid_name(home: Path, name: str) -> None:
    from aa_auto_sdr.cli.commands import diff, render_from, snapshots, trending
    from aa_auto_sdr.cli.commands._shared import resolve_snapshot_dir
    from aa_auto_sdr.core import profiles
    from aa_auto_sdr.core.exceptions import ConfigError

    with pytest.raises(ConfigError, match="invalid profile name"):
        profiles.snapshot_dir(name)
    if not name:
        return  # an empty --profile means "no profile" to the commands below
    import argparse

    calls = [
        lambda: resolve_snapshot_dir(argparse.Namespace(snapshot_dir=None, profile=name)),
        lambda: snapshots.list_run(profile=name, rsid=None, format_name=None, snapshot_dir=None),
        lambda: trending._resolve_snapshot_dir(snapshot_dir=None, profile=name),
        lambda: diff.compute_report(
            a="rs1@latest",
            b="rs1@previous",
            profile=name,
            snapshot_dir=None,
            reverse=False,
            ignore_fields=frozenset(),
            extended_fields=False,
        ),
        lambda: render_from._load_token("rs1@latest", profile=name, snapshot_dir=None),
    ]
    for call in calls:
        with pytest.raises(ConfigError, match="invalid profile name"):
            call()


def test_snapshot_folder_under_an_old_style_name_is_refused(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "home" / ".aa" / "orgs" / "my store" / "snapshots"
    store.mkdir(parents=True)
    code, out, err = _cli(["--list-snapshots", "--profile", "my store"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert err.count("\n") == 1
    assert err.startswith("Error [invalid_profile_name]: invalid profile name 'my store': ")
    assert "To rename it, run: " in err


def test_valid_profile_name_with_no_folder_is_accepted_for_snapshots(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = _cli(["--list-snapshots", "--profile", "prod"], capsys)
    assert code == ExitCode.OK.value
    assert err == ""


@pytest.mark.parametrize("command", [["--validate-config"], ["--show-config"], ["--config-status"]], ids=" ".join)
def test_empty_profile_flag_means_no_profile(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    # e.g. `--profile "$NAME"` with NAME unset. The lookup goes on to the other sources, as before.
    for name, value in A.items():
        monkeypatch.setenv(name.upper(), value)
    code, _, err = _cli([*command, "--profile", ""], capsys)
    assert code == ExitCode.OK.value
    assert err == ""


def test_empty_profile_flag_falls_back_to_the_profile_variable(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", B)
    monkeypatch.setenv("AA_PROFILE", "prod")
    code, out, _ = _cli(["--show-config", "--profile", ""], capsys)
    assert code == ExitCode.OK.value
    assert out.startswith("source:    profile:prod\n")


def test_empty_profile_flag_with_a_config_file_is_not_an_error(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    code, out, _ = _cli(["--show-config", "--profile", "", "--config", str(path)], capsys)
    assert code == ExitCode.OK.value
    assert out.startswith(f"source:    config:{path}\n")


def test_empty_profile_flag_uses_the_default_snapshot_folder(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = _cli(["--list-snapshots", "--profile", ""], capsys)
    assert code == ExitCode.CONFIG.value
    assert err == "error: --list-snapshots requires --profile or --snapshot-dir\n"


def test_config_check_reports_an_invalid_name_as_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _cli(["--config-status", "--format", "json", "--profile", "../x"], capsys)
    assert code == ExitCode.CONFIG.value
    assert [p["code"] for p in json.loads(out)["problems"]] == ["invalid_profile_name"]


# --- findings of the second review -----------------------------------------


@pytest.mark.parametrize("error_class", [AuthError, ApiError, ProductCheckFailedError])
def test_profile_test_company_check_message_holds_no_secret_and_masks_the_client_id(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error_class: type[Exception],
) -> None:
    secret = "fake+secret/A=not%a-credential"
    _profile(tmp_path, "prod", {**A, "secret": secret})
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _company(monkeypatch, error_class(f"POST failed: client_secret={secret} client {A['client_id']} sent {secret}"))
    for argv in (["--profile-test", "prod"], ["--profile-test", "prod", "--format", "json"]):
        _, out, err = _cli(argv, capsys)
        assert secret not in out + err
        assert "secret/A" not in out + err
        assert A["client_id"] not in out + err
        assert "client aaaa****4444 sent ****" in out


def test_bootstrap_error_holds_no_secret_and_masks_the_client_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    from aa_auto_sdr.api import client as api_client

    sdk = MagicMock()
    sdk.Login.side_effect = RuntimeError(f"bad answer for {A['client_id']} with {A['secret']}")
    monkeypatch.setattr(api_client, "aanalytics2", sdk)
    with pytest.raises(ApiError) as excinfo:
        api_client.AaClient.from_credentials(_creds())
    assert str(excinfo.value) == "auth bootstrap failed at sign-in: RuntimeError: bad answer for aaaa****4444 with ****"


@pytest.mark.parametrize("flag", ["--profile-test", "--profile-show"])
def test_empty_name_of_a_profile_command_is_an_invalid_name(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    # A complete credential in the environment must not be tested in place of the profile.
    for name, value in A.items():
        monkeypatch.setenv(name.upper(), value)
    monkeypatch.setattr(profiles_cmd, "request_token", lambda _c: pytest.fail("no sign-in for an empty name"))
    code, out, err = _cli([flag, ""], capsys)
    assert code == ExitCode.CONFIG.value
    assert "invalid profile name '': the name is empty" in out + err
    code, _, err = _cli([flag, "", "rs1"], capsys)
    assert code == ExitCode.USAGE.value
    assert f"error: {flag} takes its RSID inline" in err


def test_empty_profile_test_name_with_config_is_still_a_usage_error(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    code, _, err = _cli(["--profile-test", "", "--config", str(path)], capsys)
    assert code == ExitCode.USAGE.value
    assert (
        err
        == "Error [profile_and_config_both_given]: --profile-test and --config cannot be used together. Give one of them.\n"
    )


def test_empty_profile_test_name_as_json_has_the_code(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _cli(["--profile-test", "", "--format", "json"], capsys)
    assert code == ExitCode.CONFIG.value
    assert [p["code"] for p in json.loads(out)["problems"]] == ["invalid_profile_name"]


@pytest.mark.parametrize(
    ("argv", "exit_code", "error_type", "text", "error_code"),
    [
        (
            ["rs1", "--format", "json", "--output", "-", "--profile", "../other"],
            10,
            "ConfigError",
            "invalid profile",
            "invalid_profile_name",
        ),
        (
            ["--render-from", "rs1@latest", "--agent-mode", "--profile", "../other"],
            10,
            "ConfigError",
            "invalid profile",
            "invalid_profile_name",
        ),
        (
            ["rs1", "--agent-mode", "--profile", "prod", "--config", "c.json"],
            2,
            "ValueError",
            "--profile and --config",
            "profile_and_config_both_given",
        ),
    ],
)
def test_early_credential_errors_of_a_stdout_run_are_an_error_line_then_a_json_envelope(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    exit_code: int,
    error_type: str,
    text: str,
    error_code: str,
) -> None:
    code, out, err = _cli(argv, capsys)
    assert code == exit_code
    assert out == ""
    error_line, envelope_line = err.splitlines()
    envelope = json.loads(envelope_line)["error"]
    assert (envelope["code"], envelope["type"]) == (exit_code, error_type)
    assert text in envelope["message"]
    assert error_line == f"Error [{error_code}]: {envelope['message']}"


def test_a_partial_source_stops_a_text_run_with_an_error_line(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLIENT_ID", B["client_id"])
    _write(home / "config.json", A)
    code, out, err = _cli(["--list-reportsuites"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert err == (
        "Error [partial_source]: The environment variables set some credential fields and not ORG_ID, SECRET, "
        "SCOPES. The four fields must come from one source. Set the missing fields in this source, or remove "
        "the fields that it sets.\n"
    )


def test_a_partial_source_stops_a_stdout_run_with_an_error_line_then_a_json_envelope(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """sdr-grader runs the tool this way and shows only the lines that start with a fixed prefix."""
    monkeypatch.setenv("CLIENT_ID", B["client_id"])
    _write(home / "config.json", A)
    code, out, err = _cli(["RS1", "--format", "json", "--output", "-"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    error_line, envelope_line = err.splitlines()
    assert error_line.startswith("Error [partial_source]: The environment variables set some credential fields")
    assert json.loads(envelope_line)["error"]["code"] == ExitCode.CONFIG.value
    assert A["secret"] not in err
    assert B["secret"] not in err


def test_config_path_is_cleared_when_the_run_ends(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from aa_auto_sdr.core import credentials

    path = _write(tmp_path / "cred.json", A)
    _profile(tmp_path, "prod", B)
    code, _, _ = _cli(["--validate-config", "--config", str(path)], capsys)
    assert code == ExitCode.OK.value
    assert credentials.resolve(profile="prod").source == "profile:prod"


def test_config_check_json_reports_an_old_style_name_as_a_problem(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "my profile", A)
    code, out, _ = _cli(["--config-status", "--format", "json", "--profile", "my profile"], capsys)
    assert code == ExitCode.CONFIG.value
    report = json.loads(out)
    assert report["ok"] is False
    assert report["warnings"] == []
    assert [p["code"] for p in report["problems"]] == ["invalid_profile_name"]
    assert "To rename it, run: " in report["problems"][0]["message"]


def test_config_check_lists_the_profile_variable_below_a_config_file(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path / "cred.json", A)
    _profile(tmp_path, "other", B)
    monkeypatch.setenv("AA_PROFILE", "other")
    monkeypatch.setenv("ORG_ID", B["org_id"])
    code, out, _ = _cli(["--config-status", "--format", "json", "--config", str(path)], capsys)
    report = json.loads(out)
    assert code == ExitCode.OK.value
    assert [(s["kind"], s["used"], s["skipped"]) for s in report["sources"]] == [
        ("flag_config", True, None),
        ("profile_variable", False, "lower_priority"),
        ("environment", False, "lower_priority"),
    ]
    assert report["profile"] is None
    assert report["credential"]["client_id"] == "aaaa****4444"


# --- the company check reads the HTTP status of discovery -------------------

_NO_COMPANY = (
    "Sign-in worked, but this credential sees no Analytics company. In the Adobe Admin Console, "
    "add the credential's technical account to an Analytics product profile."
)


def _busy(status: int) -> str:
    return f"Adobe Analytics answered the company check with HTTP {status} after the retries. Wait a few minutes and try again."


_COMPANIES = companies_body([{"globalCompanyId": "testco0"}])


def _discovery(monkeypatch: pytest.MonkeyPatch, *answers: Any) -> Any:
    """Replace the SDK. Discovery gives the answers in turn, and then the last one again.

    An answer is (status, body), or an exception that the connection raises."""
    from unittest.mock import MagicMock

    from aa_auto_sdr.api import client as api_client

    sdk = MagicMock()
    login = sdk.Login.return_value
    answer_discovery(login, *answers)
    monkeypatch.setattr(api_client, "aanalytics2", sdk)
    monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)
    return login


@pytest.mark.parametrize(
    ("answer", "code", "exit_code", "message"),
    [
        ((200, _COMPANIES), None, ExitCode.OK, None),
        ((200, {"imsOrgs": [{"companies": []}]}), "no_product_access", ExitCode.AUTH, _NO_COMPANY),
        ((200, {"imsOrgs": []}), "no_product_access", ExitCode.AUTH, _NO_COMPANY),
        (
            (401, {"error_code": "401013", "message": "Oauth token is not valid"}),
            "no_product_access",
            ExitCode.AUTH,
            _NO_COMPANY,
        ),
        (
            (403, {"error_code": "403025", "message": "Profile is not valid"}),
            "no_product_access",
            ExitCode.AUTH,
            _NO_COMPANY,
        ),
        (
            (429, {"error_code": "429050", "message": "Too many requests"}),
            "product_check_failed",
            ExitCode.API,
            _busy(429),
        ),
        (
            (503, ValueError("not JSON")),
            "product_check_failed",
            ExitCode.API,
            _busy(503),
        ),
        (
            (404, {"error_code": "404", "message": "Not found"}),
            "product_check_failed",
            ExitCode.API,
            "Adobe Analytics answered the company check with HTTP 404.",
        ),
        (
            (200, ValueError("not JSON")),
            "product_check_failed",
            ExitCode.API,
            "Adobe Analytics answered the company check with HTTP 200, but the tool could not read the answer.",
        ),
        (
            (200, {"imsOrgs": [{"companies": [{"name": "no id"}]}]}),
            "product_check_failed",
            ExitCode.API,
            "Adobe Analytics answered the company check with HTTP 200, but the tool could not read the answer.",
        ),
        (
            (200, {"imsOrgs": "x"}),
            "product_check_failed",
            ExitCode.API,
            "Adobe Analytics answered the company check with HTTP 200, but the tool could not read the answer.",
        ),
        (
            (200, {"imsOrgs": [{"companies": "x"}]}),
            "product_check_failed",
            ExitCode.API,
            "Adobe Analytics answered the company check with HTTP 200, but the tool could not read the answer.",
        ),
    ],
    ids=[
        "company",
        "no-company",
        "no-org",
        "401",
        "403",
        "429",
        "503",
        "404",
        "not-json",
        "no-id",
        "bad-shape",
        "companies-not-a-list",
    ],
)
def test_profile_test_company_check_reads_the_status(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: tuple[int, Any],
    code: str | None,
    exit_code: ExitCode,
    message: str | None,
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _discovery(monkeypatch, answer)
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json", "--max-retries", "0"], capsys)
    report = json.loads(out)
    assert rc == exit_code.value
    assert report["product_access"] == {"ok": code is None, "code": code, "message": message}
    rc, out, _ = _cli(["--profile-test", "prod", "--max-retries", "0"], capsys)
    assert rc == exit_code.value
    if code is not None:
        assert f"company check: FAIL [{code}] {message}\n" in out


def test_profile_test_retries_a_busy_answer_and_then_passes(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    login = _discovery(monkeypatch, (503, {}), (429, {}), (200, _COMPANIES))
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json", "--max-retries", "2"], capsys)
    assert rc == ExitCode.OK.value
    assert json.loads(out)["company_id"] == "testco0"
    assert login.connector.getData.call_count == 3


def test_profile_test_busy_answer_after_every_retry_is_product_check_failed(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    login = _discovery(monkeypatch, (429, {}))
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json", "--max-retries", "2"], capsys)
    assert rc == ExitCode.API.value
    assert json.loads(out)["product_access"]["code"] == "product_check_failed"
    assert login.connector.getData.call_count == 3


def test_profile_test_no_answer_from_discovery_is_unreachable(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import requests

    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _discovery(monkeypatch, requests.ConnectionError("the network is down"))
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json", "--max-retries", "0"], capsys)
    assert rc == ExitCode.API.value
    assert json.loads(out)["product_access"]["code"] == "unreachable"


def test_every_client_reads_the_status_of_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """There is one company check. Every command builds its client this way, and none calls the SDK's getCompanyId."""
    login = _discovery(monkeypatch, (200, _COMPANIES))
    from aa_auto_sdr.api import client as api_client

    assert api_client.AaClient.from_credentials(_creds()).company_id == "testco0"
    login.connector.getData.assert_called_once()
    login.getCompanyId.assert_not_called()


def test_config_check_shows_a_dotenv_value_as_written_with_a_warning(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".env").write_text(
        "".join(f"{k.upper()}={v}\n" for k, v in {**A, "scopes": "openid,AdobeID,${EXTRA_SCOPE}"}.items()),
        encoding="utf-8",
    )
    (home / ".env").chmod(0o600)
    monkeypatch.setenv("EXTRA_SCOPE", "additional_info.projectedProductContext")
    code, out, err = _cli(["--config-status", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.OK.value
    assert report["credential"]["scopes"] == "openid,AdobeID,${EXTRA_SCOPE}"
    assert report["notices"] == []
    assert [w["code"] for w in report["warnings"]] == ["dotenv_value_read_as_written"]
    assert f"warning: {report['warnings'][0]['message']}\n" in err
    notices.reset()  # a warning is printed once per process
    code, out, err = _cli(["--config-status"], capsys)
    assert code == ExitCode.OK.value
    assert "warning: The .env file sets SCOPES with ${NAME} in the value." in err


# --- a credential file that the lookup cannot use (code file_unreadable) ----

_UNUSABLE = {"not_json": '{"org_id": ', "not_an_object": "[]"}


def _unusable_file(path: Path, kind: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind != "missing":
        path.write_text(_UNUSABLE[kind], encoding="utf-8")
        path.chmod(0o600)
    return path


@pytest.mark.parametrize("kind", ["missing", "not_json", "not_an_object"])
@pytest.mark.parametrize("command", ["--config-status", "--show-config"])
def test_config_check_reports_an_unusable_config_file_as_file_unreadable(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    kind: str,
) -> None:
    for name, value in B.items():
        monkeypatch.setenv(name.upper(), value)  # a lower source does not take over
    path = _unusable_file(tmp_path / "cred.json", kind)
    code, out, _ = _cli([command, "--format", "json", "--config", str(path)], capsys)
    report = json.loads(out)
    assert code == ExitCode.CONFIG.value
    assert report["ok"] is False
    assert [p["code"] for p in report["problems"]] == ["file_unreadable"]
    assert str(path) in report["problems"][0]["message"]
    assert report["credential"]["client_id"] is None
    # The text form is the same as before: it names the file, with exit 10.
    code, out, err = _cli([command, "--config", str(path)], capsys)
    assert code == ExitCode.CONFIG.value
    assert f"--config: {'no file at ' if kind == 'missing' else ''}{path}" in out + err


@pytest.mark.parametrize("kind", ["not_json", "not_an_object"])
def test_config_check_reports_an_unusable_profile_as_file_unreadable(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    for name, value in B.items():
        monkeypatch.setenv(name.upper(), value)
    _unusable_file(tmp_path / "home" / ".aa" / "orgs" / "prod" / "config.json", kind)
    code, out, _ = _cli(["--config-status", "--format", "json", "--profile", "prod"], capsys)
    report = json.loads(out)
    assert code == ExitCode.CONFIG.value
    assert [p["code"] for p in report["problems"]] == ["file_unreadable"]
    assert [s["kind"] for s in report["sources"] if s["used"]] == []


@pytest.mark.parametrize("kind", ["not_json", "not_an_object"])
def test_config_check_reports_an_unusable_config_json_as_file_unreadable(
    home: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    _unusable_file(home / "config.json", kind)
    code, out, _ = _cli(["--config-status", "--format", "json"], capsys)
    assert code == ExitCode.CONFIG.value
    assert [p["code"] for p in json.loads(out)["problems"]] == ["file_unreadable"]


def test_profile_test_reports_an_unusable_profile_as_file_unreadable(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _unusable_file(tmp_path / "home" / ".aa" / "orgs" / "prod" / "config.json", "not_json")
    calls = _company(monkeypatch, _Client())
    monkeypatch.setattr(profiles_cmd, "request_token", lambda _c: pytest.fail("no sign-in for an unusable file"))
    code, out, _ = _cli(["--profile-test", "prod", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.CONFIG.value
    assert [p["code"] for p in report["problems"]] == ["file_unreadable"]
    assert calls == []


@pytest.mark.parametrize("kind", ["missing", "not_json", "not_an_object"])
def test_a_run_with_an_unusable_config_file_stops_with_exit_10(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    for name, value in B.items():
        monkeypatch.setenv(name.upper(), value)
    calls = _company(monkeypatch, _Client())
    path = _unusable_file(tmp_path / "cred.json", kind)
    code, out, err = _cli(["RS1", "--config", str(path)], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert f"Error [file_unreadable]: --config: {'no file at ' if kind == 'missing' else ''}{path}" in err
    assert calls == []  # the run never signs in
    code, out, err = _cli(["RS1", "--config", str(path), "--format", "json", "--output", "-"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    lines = err.splitlines()
    assert json.loads(lines[-1])["error"]["code"] == ExitCode.CONFIG.value
    assert len(lines) == 2
    assert lines[0].startswith("Error [file_unreadable]: --config: ")


# --- the second round of the standard: rules about sign-in and the company check ---


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": "Too many requests"},
        # The status names the cause even when the body has a sign-in error.
        {"error": "invalid_client", "error_description": "invalid client_secret parameter"},
    ],
    ids=["empty", "message", "error-fields"],
)
def test_sign_in_429_or_5xx_is_sign_in_failed_and_says_the_cause_can_be_at_adobe(
    monkeypatch: pytest.MonkeyPatch, status: int, body: dict[str, str]
) -> None:
    _answer(monkeypatch, status, body)
    result = sign_in.request_token(_creds())
    assert result.code == "sign_in_failed"
    assert result.no_answer is False
    assert result.message is not None
    assert result.message.startswith(
        f"Adobe's sign-in service answered HTTP {status}. The cause can be at Adobe, "
        "e.g., a rate limit or a fault. Wait a few minutes and try again."
    )


def test_sign_in_429_cuts_adobe_text_after_removing_the_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    said = f"slow down {A['secret']} " + "y" * 400
    _answer(monkeypatch, 429, {"message": said})
    result = sign_in.request_token(_creds())
    assert result.message is not None
    head, adobe = result.message.split(" Adobe said: ")
    assert head.startswith("Adobe's sign-in service answered HTTP 429.")
    assert adobe.startswith("slow down **** ")
    assert len(adobe) == 200
    assert not any(A["secret"][i : i + 4] in result.message for i in range(len(A["secret"]) - 3))


def test_profile_test_sign_in_503_exits_with_the_auth_code(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 503, {"message": "Service unavailable"})
    calls = _company(monkeypatch, _Client())
    code, out, _ = _cli(["--profile-test", "prod", "--format", "json"], capsys)
    report = json.loads(out)
    assert code == ExitCode.AUTH.value
    assert report["sign_in"]["code"] == "sign_in_failed"
    assert "HTTP 503" in report["sign_in"]["message"]
    assert report["product_access"] == {"ok": None, "code": None, "message": None}
    assert calls == []


def _sdk_sign_in_fails(monkeypatch: pytest.MonkeyPatch, step: str, error: BaseException) -> None:
    """The SDK's own token request in the product step fails, in `Login()` or in `Analytics()`."""
    from unittest.mock import MagicMock

    from aa_auto_sdr.api import client as api_client

    sdk = MagicMock()
    answer_discovery(sdk.Login.return_value, (200, _COMPANIES))
    getattr(sdk, step).side_effect = error
    monkeypatch.setattr(api_client, "aanalytics2", sdk)
    monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)


@pytest.mark.parametrize("step", ["Login", "Analytics"])
@pytest.mark.parametrize(
    ("error", "code", "detail"),
    [
        # Adobe answered with JSON but no token, so the SDK indexes a str.
        (
            TypeError("string indices must be integers, not 'str'"),
            "product_check_failed",
            "Sign-in failed: Adobe did not return an access token.",
        ),
        # Adobe answered with a body that is not JSON.
        (
            requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0),
            "product_check_failed",
            "JSONDecodeError",
        ),
        # No answer came.
        (requests.ConnectionError("the network is down"), "unreachable", "ConnectionError: the network is down"),
        (requests.Timeout("read timed out"), "unreachable", "Timeout: read timed out"),
    ],
    ids=["no-token", "not-json", "connection", "timeout"],
)
def test_profile_test_failed_sign_in_again_in_the_company_check(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    step: str,
    error: BaseException,
    code: str,
    detail: str,
) -> None:
    """Rule L2.5: the SDK signs in again in the company check. When that fails,
    the code is `unreachable` only when no answer came, and the message says
    that the tool could not sign in again."""
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    _sdk_sign_in_fails(monkeypatch, step, error)
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json", "--max-retries", "0"], capsys)
    report = json.loads(out)
    assert rc == ExitCode.API.value
    assert report["sign_in"]["ok"] is True
    assert report["product_access"]["code"] == code
    message = report["product_access"]["message"]
    assert message.startswith("The tool could not sign in again for the company check. ")
    assert detail in message
    rc, out, _ = _cli(["--profile-test", "prod", "--max-retries", "0"], capsys)
    assert rc == ExitCode.API.value
    assert f"company check: FAIL [{code}] The tool could not sign in again" in out
    assert "FAIL [api]: " in out


def test_company_check_cuts_sdk_text_to_200_characters_after_removing_the_secret(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Rule L2.5: text that the tool takes from Adobe or the SDK in the product step is cut to 200 characters."""
    _profile(tmp_path, "prod", A)
    _answer(monkeypatch, 200, {"access_token": "stub-token"})
    long_text = f"refused {A['secret']} " + "z" * 500
    _discovery(monkeypatch, requests.ConnectionError(long_text))
    rc, out, _ = _cli(["--profile-test", "prod", "--format", "json", "--max-retries", "0"], capsys)
    message = json.loads(out)["product_access"]["message"]
    assert rc == ExitCode.API.value
    prefix = "auth bootstrap failed at getCompanyId: ConnectionError: "
    assert message.startswith(f"{prefix}refused **** ")
    assert len(message) == len(prefix) + 200
    assert A["secret"] not in out


def test_empty_config_flag_is_ignored_with_a_warning(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`--config ""` keeps its lookup result, and a warning says that the empty value was ignored."""
    _write(home / "config.json", A)
    code, out, err = _cli(["--show-config", "--config", ""], capsys)
    assert code == ExitCode.OK.value
    assert "source:    config.json" in out
    warnings = [line for line in err.splitlines() if line.startswith("warning: ")]
    assert len(warnings) == 1
    assert "--config" in warnings[0]
    assert "empty" in warnings[0]


def test_empty_config_flag_gives_no_warning_when_not_given(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(home / "config.json", A)
    code, _, err = _cli(["--show-config"], capsys)
    assert code == ExitCode.OK.value
    assert "warning: " not in err


def test_config_status_text_shows_the_scopes_as_given(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Rule L2.1: the scopes are shown exactly as given, in the text form too."""
    as_given = "openid, AdobeID,,additional_info.projectedProductContext"
    _write(home / "config.json", {**A, "scopes": as_given})
    code, out, _ = _cli(["--config-status"], capsys)
    assert code == ExitCode.OK.value
    assert f"  scopes:    {as_given}\n" in out
    code, out, _ = _cli(["--config-status", "--format", "json"], capsys)
    assert json.loads(out)["credential"]["scopes"] == as_given


def test_the_scopes_sent_to_adobe_are_the_scopes_as_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """Showing the scopes as given changes nothing in what the tool sends."""
    from aa_auto_sdr.api.auth import credentials_to_aanalytics2_config

    as_given = "openid, AdobeID,,additional_info.projectedProductContext"
    creds = Credentials(**{**A, "scopes": as_given}, source="config.json")
    sent = _answer(monkeypatch, 200, {"access_token": "stub-token"})
    assert sign_in.request_token(creds) == StepResult(ok=True)
    assert sent[0]["scope"] == as_given
    assert credentials_to_aanalytics2_config(creds)["scopes"] == as_given
