"""Rule L1.4 for a profile folder that already exists under a name that breaks the rule.

The tool refuses every read and every write of such a folder. The error
gives the command that renames the folder.

Every test uses a temporary home folder. The credential lookup and the SDK
are replaced, so nothing here signs in or calls Adobe.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from typing import Any

import pytest

from aa_auto_sdr.api import client as api_client
from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core import credentials, notices, profiles
from aa_auto_sdr.core.exceptions import ConfigError
from aa_auto_sdr.core.exit_codes import ExitCode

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

# Plain folder names that break the rule: a space, a first character that is
# not a letter or a digit, and a name of 65 characters.
OLD_NAMES = ["my prod", "_x", "a" * 65]
SUGGESTED = {"my prod": "my-prod", "_x": "x", "a" * 65: "a" * 64}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary home folder. Returns the profiles folder `<home>/.aa`."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AA_PROFILE", raising=False)
    monkeypatch.chdir(work)
    notices.reset()
    return tmp_path / "home" / ".aa"


@pytest.fixture
def no_sign_in(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every credential lookup and every attempt to build a client."""
    calls: list[str] = []

    def resolve(*args: Any, **kwargs: Any) -> Any:
        calls.append("resolve")
        raise AssertionError("the credential lookup ran")

    def from_credentials(cls: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append("from_credentials")
        raise AssertionError("the tool tried to sign in")

    monkeypatch.setattr(credentials, "resolve", resolve)
    monkeypatch.setattr(api_client.AaClient, "from_credentials", classmethod(from_credentials))
    return calls


def _old_profile(base: Path, name: str) -> Path:
    """A profile folder with a config.json and one snapshot, as an older release made it."""
    folder = base / "orgs" / name
    snapshot = folder / "snapshots" / "rs1" / "2026-01-01T00-00-00+00-00.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text('{"schema": "aa-sdr-snapshot/v4"}', encoding="utf-8")
    (folder / "config.json").write_text(json.dumps(A), encoding="utf-8")
    return folder


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = run(["--quiet", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _rename(base: Path, name: str, new: str) -> str:
    """The rename command that the tool prints on this system, for paths with no shell characters."""
    orgs = base / "orgs"
    if os.name == "nt":
        return f"Move-Item -LiteralPath '{orgs / name}' -Destination '{orgs / new}'"
    return f'mv "{orgs / name}" "{orgs / new}"'


# --- writes are refused ----------------------------------------------------

WRITE_COMMANDS = [
    ["rs1", "--snapshot"],
    ["rs1", "--auto-snapshot"],
    ["rs1", "--snapshot", "--dry-run"],
    ["rs1", "--git-commit"],
    ["--batch", "rs1", "rs2", "--auto-snapshot"],
    ["rs1", "rs2", "--snapshot"],
    ["rs1", "--watch", "--interval", "1h"],
    ["--prune-snapshots", "--keep-last", "1", "--yes"],
    ["--prune-snapshots", "--keep-last", "1", "--dry-run"],
]


@pytest.mark.parametrize("name", OLD_NAMES, ids=["space", "underscore-first", "65-characters"])
@pytest.mark.parametrize("command", WRITE_COMMANDS, ids=" ".join)
def test_a_write_into_an_old_profile_folder_is_refused_before_sign_in(
    home: Path,
    no_sign_in: list[str],
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    name: str,
) -> None:
    _old_profile(home, name)
    before = _tree(home.parent)
    code, out, err = _cli([*command, "--profile", name], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert err.startswith(f"Error [invalid_profile_name]: invalid profile name '{name}': ")
    assert err.count("\n") == 1
    assert _rename(home, name, SUGGESTED[name]) in err
    assert "keeps the credential and the snapshots" in err
    assert no_sign_in == []
    assert _tree(home.parent) == before, "a file was written or deleted"


def test_a_refused_write_under_agent_mode_is_a_json_error(
    home: Path, no_sign_in: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    _old_profile(home, "my prod")
    code, out, err = _cli(["rs1", "--snapshot", "--agent-mode", "--profile", "my prod"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    envelope = json.loads(err.splitlines()[-1])
    assert envelope["error"]["message"].startswith("invalid profile name 'my prod': ")
    assert no_sign_in == []


def test_profile_import_with_overwrite_does_not_rewrite_an_old_profile(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _old_profile(home, "my prod")
    source = tmp_path / "new.json"
    source.write_text(json.dumps(B), encoding="utf-8")
    before = _tree(home.parent)
    code, out, err = _cli(["--profile-import", "my prod", str(source), "--profile-overwrite"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert err.startswith("Error [invalid_profile_name]: invalid profile name 'my prod': ")
    assert _rename(home, "my prod", "my-prod") in err
    assert _tree(home.parent) == before
    assert json.loads((folder / "config.json").read_text(encoding="utf-8")) == A


def test_profile_import_into_an_old_snapshot_folder_is_refused(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = home / "orgs" / "my prod" / "snapshots"
    store.mkdir(parents=True)
    source = tmp_path / "new.json"
    source.write_text(json.dumps(B), encoding="utf-8")
    code, _, err = _cli(["--profile-import", "my prod", str(source)], capsys)
    assert code == ExitCode.CONFIG.value
    assert err.startswith("Error [invalid_profile_name]: invalid profile name 'my prod': ")
    assert not (home / "orgs" / "my prod" / "config.json").exists()


def test_profile_add_for_an_old_profile_is_refused_before_it_asks(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _old_profile(home, "my prod")

    def ask(prompt: str = "") -> str:
        raise AssertionError("the tool asked for a field")

    monkeypatch.setattr("builtins.input", ask)
    code, out, err = _cli(["--profile-add", "my prod"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert err.startswith("Error [invalid_profile_name]: invalid profile name 'my prod': ")
    assert json.loads((folder / "config.json").read_text(encoding="utf-8")) == A


def test_write_profile_refuses_an_old_profile(home: Path) -> None:
    folder = _old_profile(home, "my prod")
    with pytest.raises(ConfigError) as caught:
        profiles.write_profile("my prod", B, base=home)
    assert caught.value.code == "invalid_profile_name"
    assert json.loads((folder / "config.json").read_text(encoding="utf-8")) == A


def test_snapshot_dir_refuses_an_old_profile(home: Path) -> None:
    _old_profile(home, "my prod")
    with pytest.raises(ConfigError) as caught:
        profiles.snapshot_dir("my prod", base=home)
    assert caught.value.code == "invalid_profile_name"
    # A name that keeps the rule is fine.
    assert profiles.snapshot_dir("my-prod", base=home) == home / "orgs" / "my-prod" / "snapshots"


def test_prune_run_refuses_an_old_profile_when_called_directly(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from aa_auto_sdr.cli.commands import snapshots

    _old_profile(home, "my prod")
    before = _tree(home.parent)
    code = snapshots.prune_run(profile="my prod", rsid=None, keep_last=1, keep_since=None, dry_run=False)
    assert code == ExitCode.CONFIG.value
    assert "Error [invalid_profile_name]: invalid profile name 'my prod': " in capsys.readouterr().err
    assert _tree(home.parent) == before


def test_watch_refuses_an_old_profile_when_called_directly(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from aa_auto_sdr.cli.commands._shared import resolve_snapshot_dir

    _old_profile(home, "my prod")
    ns = argparse.Namespace(snapshot_dir=None, profile="my prod")
    with pytest.raises(ConfigError, match="invalid profile name 'my prod'"):
        resolve_snapshot_dir(ns)


# --- reads are refused too -------------------------------------------------

READ_COMMANDS = [
    ["--profile-show", "NAME"],
    ["--list-snapshots", "--profile", "NAME"],
    ["rs1", "--profile", "NAME"],
    ["rs1", "--snapshot", "--snapshot-dir", "SNAPS", "--profile", "NAME"],
    ["--list-reportsuites", "--profile", "NAME"],
]


@pytest.mark.parametrize("name", OLD_NAMES, ids=["space", "underscore-first", "65-characters"])
@pytest.mark.parametrize("command", READ_COMMANDS, ids=" ".join)
def test_a_read_of_an_old_profile_folder_is_refused_before_sign_in(
    home: Path,
    tmp_path: Path,
    no_sign_in: list[str],
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    name: str,
) -> None:
    _old_profile(home, name)
    swap = {"NAME": name, "SNAPS": str(tmp_path / "snaps")}
    before = _tree(home.parent)
    code, out, err = _cli([swap.get(part, part) for part in command], capsys)
    assert code == ExitCode.CONFIG.value
    assert out == ""
    assert err.startswith(f"Error [invalid_profile_name]: invalid profile name '{name}': ")
    assert err.count("\n") == 1
    assert _rename(home, name, SUGGESTED[name]) in err
    assert no_sign_in == []
    assert _tree(home.parent) == before


def test_profile_test_refuses_an_old_profile_before_sign_in(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from aa_auto_sdr.cli.commands import profiles as profiles_cmd

    def request_token(creds: Any) -> Any:
        raise AssertionError("the tool tried to sign in")

    _old_profile(home, "my prod")
    monkeypatch.setattr(profiles_cmd, "request_token", request_token)
    code, out, _ = _cli(["--profile-test", "my prod"], capsys)
    assert code == ExitCode.CONFIG.value
    assert out.startswith("FAIL [config]: invalid profile name 'my prod': ")
    assert _rename(home, "my prod", "my-prod") in out


@pytest.mark.parametrize("flag", ["--show-config", "--config-status"])
def test_the_config_check_reports_an_old_profile_as_an_invalid_name(
    home: Path, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    _old_profile(home, "my prod")
    code, out, _ = _cli([flag, "--format", "json", "--profile", "my prod"], capsys)
    assert code == ExitCode.CONFIG.value
    report = json.loads(out)
    assert [p["code"] for p in report["problems"]] == ["invalid_profile_name"]
    assert _rename(home, "my prod", "my-prod") in report["problems"][0]["message"]
    assert report["warnings"] == []
    assert A["secret"] not in out


def test_the_profile_variable_with_an_old_name_is_refused(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _old_profile(home, "my prod")
    monkeypatch.setenv("AA_PROFILE", "my prod")
    with pytest.raises(ConfigError) as caught:
        credentials.resolve()
    assert caught.value.code == "invalid_profile_name"
    assert _rename(home, "my prod", "my-prod") in str(caught.value)


# --- the texts -------------------------------------------------------------


def test_the_error_text(home: Path) -> None:
    _old_profile(home, "my prod")
    with pytest.raises(ConfigError) as caught:
        profiles.check_profile_name("my prod", base=home)
    assert str(caught.value) == (
        "invalid profile name 'my prod': the name can hold letters, digits, dots, underscores and hyphens only. "
        "A profile folder with this name exists, and the tool does not read it or write into it. "
        "Renaming the folder keeps the credential and the snapshots, and you then use the profile name "
        f"'my-prod'. To rename it, run: {_rename(home, 'my prod', 'my-prod')}"
    )
    assert caught.value.code == "invalid_profile_name"


def test_the_error_text_for_a_name_with_no_folder(home: Path) -> None:
    with pytest.raises(ConfigError) as caught:
        profiles.check_profile_name("my prod", base=home)
    assert str(caught.value) == (
        "invalid profile name 'my prod': the name can hold letters, digits, dots, underscores and hyphens only"
    )


def test_the_windows_form_of_the_rename_command(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profiles, "_windows_shell", lambda: True)
    _old_profile(home, "it's prod")
    orgs = home / "orgs"
    old = str(orgs / "it's prod").replace("'", "''")
    with pytest.raises(ConfigError) as caught:
        profiles.check_profile_name("it's prod", base=home)
    assert str(caught.value).endswith(
        f"To rename it, run: Move-Item -LiteralPath '{old}' -Destination '{orgs / 'it-s-prod'}'"
    )


@pytest.mark.skipif(os.name == "nt", reason="these characters cannot be in a Windows folder name")
def test_a_name_with_shell_characters_is_quoted_safely(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profiles, "_windows_shell", lambda: False)
    name = 'a$b"c'
    _old_profile(home, name)
    orgs = home / "orgs"
    with pytest.raises(ConfigError) as caught:
        profiles.check_profile_name(name, base=home)
    expected = f"mv {shlex.quote(str(orgs / name))} {shlex.quote(str(orgs / 'a-b-c'))}"
    assert str(caught.value).endswith(f"To rename it, run: {expected}")


@pytest.mark.parametrize(
    ("name", "suggested"),
    [
        ("my prod", "my-prod"),
        ("  my   prod  ", "my-prod"),
        ("_x", "x"),
        ("-.x", "x"),
        ("kunde-münchen", "kunde-m-nchen"),
        ("a" * 65, "a" * 64),
        ("___", "profile"),
        (".hidden", "hidden"),
    ],
)
def test_the_suggested_name_keeps_the_rule(home: Path, name: str, suggested: str) -> None:
    assert profiles.suggest_profile_name(name, base=home) == suggested
    profiles.validate_profile_name(suggested)


def test_the_suggested_name_is_a_folder_that_does_not_exist(home: Path) -> None:
    (home / "orgs" / "my-prod").mkdir(parents=True)
    (home / "orgs" / "my-prod-2").mkdir()
    assert profiles.suggest_profile_name("my prod", base=home) == "my-prod-3"
    (home / "orgs" / ("b" * 64)).mkdir()
    assert profiles.suggest_profile_name("b" * 65, base=home) == "b" * 62 + "-2"


def test_known_differences_no_longer_lists_the_profile_name_rule() -> None:
    root = Path(__file__).resolve().parents[2]
    data = json.loads((root / "known-differences.json").read_text(encoding="utf-8"))
    assert [d for d in data["differences"] if d["rule"] == "L1.4"] == []
