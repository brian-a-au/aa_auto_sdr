"""--profile-list / --profile-test / --profile-show / --profile-import handlers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aa_auto_sdr.api.sign_in import StepResult
from aa_auto_sdr.cli.commands import profiles as cmd
from aa_auto_sdr.core.exceptions import AuthError
from aa_auto_sdr.core.exit_codes import ExitCode


@pytest.fixture
def aa_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / ".aa"
    (base / "orgs").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    return base


def _seed_profile(base: Path, name: str, **fields: str) -> None:
    pdir = base / "orgs" / name
    pdir.mkdir(parents=True)
    data = {
        "org_id": "abc@AdobeOrg",
        "client_id": "abcdefgh12345678",
        "secret": "supersecret",
        "scopes": "openid",
        **fields,
    }
    (pdir / "config.json").write_text(json.dumps(data))


class TestProfileList:
    def test_empty(self, aa_base: Path, capsys: pytest.CaptureFixture[str]) -> None:
        rc = cmd.list_run(format_name="json", base=aa_base)
        assert rc == ExitCode.OK.value
        assert json.loads(capsys.readouterr().out) == []

    def test_table_with_two_profiles(
        self,
        aa_base: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _seed_profile(aa_base, "prod")
        _seed_profile(aa_base, "stage")
        rc = cmd.list_run(format_name="table", base=aa_base)
        assert rc == ExitCode.OK.value
        out = capsys.readouterr().out
        assert "prod" in out
        assert "stage" in out

    def test_bad_format(self, aa_base: Path, capsys: pytest.CaptureFixture[str]) -> None:
        rc = cmd.list_run(format_name="yaml", base=aa_base)
        assert rc == ExitCode.OUTPUT.value

    def test_table_empty(self, aa_base: Path, capsys: pytest.CaptureFixture[str]) -> None:
        rc = cmd.list_run(format_name="table", base=aa_base)
        assert rc == ExitCode.OK.value
        assert "(no profiles)" in capsys.readouterr().out


class TestProfileShow:
    def test_show_masks_client_id(
        self,
        aa_base: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _seed_profile(aa_base, "prod")
        rc = cmd.show_run("prod", base=aa_base)
        assert rc == ExitCode.OK.value
        out = capsys.readouterr().out
        assert "abcd****5678" in out
        assert "secret:     ****\n" in out
        assert "supersecret" not in out
        assert "sandbox" not in out.lower()  # v1.2.2: sandbox printer line dropped

    @pytest.mark.parametrize(("client_id", "shown"), [(None, "client_id:  \n"), (12345678901, "1234****8901")])
    def test_show_tolerates_non_string_client_id(
        self,
        aa_base: Path,
        capsys: pytest.CaptureFixture[str],
        client_id: object,
        shown: str,
    ) -> None:
        # A hand-written or imported config.json can hold null or a number.
        pdir = aa_base / "orgs" / "odd"
        pdir.mkdir(parents=True)
        (pdir / "config.json").write_text(
            json.dumps({"org_id": "o@AdobeOrg", "client_id": client_id, "secret": "s", "scopes": "openid"})
        )
        rc = cmd.show_run("odd", base=aa_base)
        assert rc == ExitCode.OK.value
        assert shown in capsys.readouterr().out

    def test_missing_profile(
        self,
        aa_base: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        rc = cmd.show_run("nope", base=aa_base)
        assert rc == ExitCode.CONFIG.value


class TestProfileImport:
    def test_round_trip(self, aa_base: Path, tmp_path: Path) -> None:
        src = tmp_path / "creds.json"
        src.write_text(
            json.dumps(
                {
                    "org_id": "x@AdobeOrg",
                    "client_id": "12345678abcdefgh",
                    "secret": "topsecret",
                    "scopes": "openid",
                }
            )
        )
        rc = cmd.import_run("imported", str(src), base=aa_base)
        assert rc == ExitCode.OK.value
        assert (aa_base / "orgs" / "imported" / "config.json").exists()

    def test_import_accepts_utf8_bom(self, aa_base: Path, tmp_path: Path) -> None:
        src = tmp_path / "bom.json"
        body = {"org_id": "o@AdobeOrg", "client_id": "c", "secret": "s", "scopes": "openid"}
        src.write_bytes(b"\xef\xbb\xbf" + json.dumps(body).encode())
        rc = cmd.import_run("bom", str(src), base=aa_base)
        assert rc == ExitCode.OK.value
        assert json.loads((aa_base / "orgs" / "bom" / "config.json").read_text()) == body

    def test_missing_required_fields(
        self,
        aa_base: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        src = tmp_path / "bad.json"
        src.write_text(json.dumps({"org_id": "x"}))
        rc = cmd.import_run("bad", str(src), base=aa_base)
        assert rc == ExitCode.CONFIG.value
        assert "missing required" in capsys.readouterr().err

    def test_file_not_found(
        self,
        aa_base: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        rc = cmd.import_run("x", "/no/such/path.json", base=aa_base)
        assert rc == ExitCode.CONFIG.value

    def test_invalid_json(
        self,
        aa_base: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        src = tmp_path / "broken.json"
        src.write_text("{not valid json")
        rc = cmd.import_run("broken", str(src), base=aa_base)
        assert rc == ExitCode.CONFIG.value
        assert "could not read" in capsys.readouterr().err

    def test_file_that_is_not_utf8(
        self,
        aa_base: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        src = tmp_path / "utf16.json"
        src.write_bytes(b"\xff\xfe{}")
        rc = cmd.import_run("utf16", str(src), base=aa_base)
        assert rc == ExitCode.CONFIG.value
        assert "could not read" in capsys.readouterr().err

    @pytest.mark.parametrize("content", ["[]", '"text"', "null"])
    def test_json_that_is_not_an_object(
        self,
        aa_base: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        content: str,
    ) -> None:
        src = tmp_path / "list.json"
        src.write_text(content)
        rc = cmd.import_run("listed", str(src), base=aa_base)
        assert rc == ExitCode.CONFIG.value
        assert "JSON object" in capsys.readouterr().err
        assert not (aa_base / "orgs" / "listed").exists()


class TestProfileTest:
    def test_pass(
        self,
        aa_base: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _seed_profile(aa_base, "prod")
        monkeypatch.setattr(cmd, "request_token", lambda _creds: StepResult(ok=True))
        from aa_auto_sdr.api import client as api_client

        class _StubClient:
            company_id = "TEST_COMPANY"

        def _stub_from_credentials(cls, creds, *, company_id=None, retry_policy=None, read_discovery_status=False):
            return _StubClient()

        monkeypatch.setattr(
            api_client.AaClient,
            "from_credentials",
            classmethod(_stub_from_credentials),
        )
        rc = cmd.test_run("prod", base=aa_base)
        assert rc == ExitCode.OK.value
        assert "PASS" in capsys.readouterr().out

    def test_auth_failure(
        self,
        aa_base: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _seed_profile(aa_base, "prod")
        monkeypatch.setattr(cmd, "request_token", lambda _creds: StepResult(ok=True))
        from aa_auto_sdr.api import client as api_client

        def _raise(cls, creds, *, company_id=None, retry_policy=None, read_discovery_status=False):
            raise AuthError("bad creds")

        monkeypatch.setattr(
            api_client.AaClient,
            "from_credentials",
            classmethod(_raise),
        )
        rc = cmd.test_run("prod", base=aa_base)
        assert rc == ExitCode.AUTH.value
        assert "FAIL" in capsys.readouterr().out

    def test_config_failure(
        self,
        aa_base: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        rc = cmd.test_run("missing-profile", base=aa_base)
        assert rc == ExitCode.CONFIG.value
