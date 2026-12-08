"""Names in `.env` that are not upper case.

The tool reads only ORG_ID, CLIENT_ID, SECRET and SCOPES in `.env` (rule L2.2
of the credentials standard). A credential name in another case, e.g.
`secret`, is not read, and the tool prints one warning that names it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core import credentials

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


def _dotenv(work: Path, lines: list[str]) -> None:
    path = work / ".env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _upper(cred: dict[str, str]) -> list[str]:
    return [f"{name.upper()}={value}" for name, value in cred.items()]


def _config_json(work: Path, cred: dict[str, str]) -> None:
    path = work / "config.json"
    path.write_text(json.dumps(cred), encoding="utf-8")
    path.chmod(0o600)


def _codes(found: credentials.Lookup) -> list[str]:
    return [warning.code for warning in found.warnings]


def test_a_later_lower_case_line_does_not_replace_the_secret(tmp_path: Path) -> None:
    _dotenv(tmp_path, [*_upper(A), f"secret={B['secret']}"])
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert found.creds.secret == A["secret"]
    assert found.used is not None
    assert found.used.kind == "dotenv"
    assert found.notices == []
    assert _codes(found) == ["dotenv_name_not_read"]
    message = found.warnings[0].message
    assert message == (
        "The .env file sets secret, which is not upper case, so the tool does not read it. "
        "The tool reads only the names ORG_ID, CLIENT_ID, SECRET and SCOPES in .env. "
        "Write the names in upper case."
    )


def test_a_dotenv_with_only_lower_case_names_is_not_a_source(tmp_path: Path) -> None:
    _dotenv(tmp_path, [f"{name}={value}" for name, value in B.items()])
    _config_json(tmp_path, A)
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert found.used is not None
    assert found.used.kind == "default_config"
    assert {name: getattr(found.creds, name) for name in A} == A
    assert _codes(found) == ["dotenv_name_not_read"]
    message = found.warnings[0].message
    assert "sets org_id, client_id, secret, scopes, which are not upper case, so the tool does not read them." in (
        message
    )
    for value in B.values():
        assert value not in message


def test_a_dotenv_with_only_lower_case_names_and_nothing_else_is_no_credential(tmp_path: Path) -> None:
    _dotenv(tmp_path, [f"{name}={value}" for name, value in B.items()])
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is None
    assert found.error is not None
    assert found.error.code == "no_credential"
    assert _codes(found) == ["dotenv_name_not_read"]


def test_a_mixed_case_name_leaves_the_field_missing(tmp_path: Path) -> None:
    _dotenv(tmp_path, ["Org_Id=" + A["org_id"], *_upper(A)[1:]])
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is None
    assert found.error is not None
    assert found.error.code == "partial_source"
    assert found.error.missing == ("org_id",)
    assert _codes(found) == ["dotenv_name_not_read"]
    assert "Org_Id" in found.warnings[0].message


def test_upper_case_names_give_no_warning(tmp_path: Path) -> None:
    _dotenv(tmp_path, _upper(A))
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert _codes(found) == []
    assert found.notices == []


def test_no_warning_when_the_environment_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in A.items():
        monkeypatch.setenv(name.upper(), value)
    _dotenv(tmp_path, [f"{name}={value}" for name, value in B.items()])
    found = credentials.lookup(working_dir=tmp_path, scan_all=True)
    assert found.used is not None
    assert found.used.kind == "environment"
    assert _codes(found) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows reads environment names in any case")
def test_lower_case_names_in_the_environment_are_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in A.items():
        monkeypatch.setenv(name, value)
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is None
    assert found.error is not None
    assert found.error.code == "no_credential"


def test_the_config_check_lists_the_warning_and_prints_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(work)
    _dotenv(work, [*_upper(A), f"secret={B['secret']}"])
    capsys.readouterr()
    code = run(["--quiet", "--config-status", "--format", "json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["notices"] == []
    assert [w["code"] for w in report["warnings"]] == ["dotenv_name_not_read"]
    line = f"warning: {report['warnings'][0]['message']}"
    assert captured.err.splitlines().count(line) == 1
    for cred in (A, B):
        assert cred["secret"] not in captured.out + captured.err
