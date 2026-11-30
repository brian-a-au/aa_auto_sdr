"""Names in `.env` that are not upper case, and the notice `variable_name_case`.

This release reads the credential names in `.env` in any case, e.g. `secret`
for `SECRET`. Release 1.27.0 will read only ORG_ID, CLIENT_ID, SECRET and
SCOPES. Until then the result stays the same, and the tool prints the notice
when a name that is not upper case gave or replaced a credential field.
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
    return [notice.code for notice in found.notices]


def test_a_later_lower_case_line_replaces_the_secret_with_a_notice(tmp_path: Path) -> None:
    _dotenv(tmp_path, [*_upper(A), f"secret={B['secret']}"])
    found = credentials.lookup(working_dir=tmp_path)
    # The value the tool uses does not change in this release.
    assert found.creds is not None
    assert found.creds.secret == B["secret"]
    assert found.used is not None
    assert found.used.kind == "dotenv"
    assert _codes(found) == ["variable_name_case"]
    message = found.notices[0].message
    assert "secret" in message
    assert "1.27.0" in message
    for cred in (A, B):
        assert cred["secret"] not in message


def test_lower_case_names_win_over_a_different_config_json_with_a_notice(tmp_path: Path) -> None:
    _dotenv(tmp_path, [f"{name}={value}" for name, value in B.items()])
    _config_json(tmp_path, A)
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert found.used is not None
    assert found.used.kind == "dotenv"
    assert {name: getattr(found.creds, name) for name in B} == B
    assert "variable_name_case" in _codes(found)
    message = next(n.message for n in found.notices if n.code == "variable_name_case")
    assert "with org_id, client_id, secret, scopes, names that are not upper case, and this release reads them." in (
        message
    )
    for value in B.values():
        assert value not in message


def test_mixed_case_names_are_named_as_written(tmp_path: Path) -> None:
    _dotenv(tmp_path, ["Org_Id=" + A["org_id"], *_upper(A)[1:]])
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert found.creds.org_id == A["org_id"]
    assert _codes(found) == ["variable_name_case"]
    assert "Org_Id" in found.notices[0].message


def test_upper_case_names_give_no_notice(tmp_path: Path) -> None:
    _dotenv(tmp_path, _upper(A))
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert _codes(found) == []


def test_a_lower_case_name_with_the_same_value_gives_no_notice(tmp_path: Path) -> None:
    # Release 1.27.0 gives the same result, so there is nothing to tell.
    _dotenv(tmp_path, [*_upper(A), f"secret={A['secret']}"])
    found = credentials.lookup(working_dir=tmp_path)
    assert found.creds is not None
    assert _codes(found) == []


def test_no_notice_when_the_environment_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_the_config_check_lists_the_notice_and_prints_it_once(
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
    assert [n["code"] for n in report["notices"]] == ["variable_name_case"]
    line = f"notice: {report['notices'][0]['message']}"
    assert captured.err.splitlines().count(line) == 1
    for cred in (A, B):
        assert cred["secret"] not in captured.out + captured.err
