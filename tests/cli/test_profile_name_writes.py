"""Rule L1.4 for a profile folder that already exists under a name that breaks the rule.

This release refuses every write into such a folder and still reads it, with
one warning. Both messages give the command that renames the folder.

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
from aa_auto_sdr.core.exceptions import AuthError, ConfigError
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
    assert err.startswith(f"error: invalid profile name '{name}': ")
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
    assert err.startswith("error: invalid profile name 'my prod': ")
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
    assert err.startswith("error: invalid profile name 'my prod': ")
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
    assert err.startswith("error: invalid profile name 'my prod': ")
    assert json.loads((folder / "config.json").read_text(encoding="utf-8")) == A


def test_write_profile_refuses_an_old_profile(home: Path) -> None:
    folder = _old_profile(home, "my prod")
    with pytest.raises(ConfigError) as caught:
        profiles.write_profile("my prod", B, base=home)
    assert caught.value.code == "invalid_profile_name"
    assert json.loads((folder / "config.json").read_text(encoding="utf-8")) == A


def test_snapshot_dir_for_writing_refuses_an_old_profile(home: Path) -> None:
    _old_profile(home, "my prod")
    with pytest.raises(ConfigError) as caught:
        profiles.snapshot_dir("my prod", base=home, write=True)
    assert caught.value.code == "invalid_profile_name"
    # A name that keeps the rule is fine for writing.
    assert profiles.snapshot_dir("my-prod", base=home, write=True) == home / "orgs" / "my-prod" / "snapshots"


def test_prune_run_refuses_an_old_profile_when_called_directly(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from aa_auto_sdr.cli.commands import snapshots

    _old_profile(home, "my prod")
    before = _tree(home.parent)
    code = snapshots.prune_run(profile="my prod", rsid=None, keep_last=1, keep_since=None, dry_run=False)
    assert code == ExitCode.CONFIG.value
    assert "error: invalid profile name 'my prod': " in capsys.readouterr().err
    assert _tree(home.parent) == before


def test_watch_refuses_an_old_profile_when_called_directly(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from aa_auto_sdr.cli.commands._shared import resolve_snapshot_dir

    _old_profile(home, "my prod")
    ns = argparse.Namespace(snapshot_dir=None, profile="my prod")
    with pytest.raises(ConfigError, match="invalid profile name 'my prod'"):
        resolve_snapshot_dir(ns, write=True)
    assert resolve_snapshot_dir(ns) == home / "orgs" / "my prod" / "snapshots"


# --- reads still work ------------------------------------------------------


def _one_warning(err: str, name: str) -> None:
    assert err.startswith(f"warning: profile name '{name}' breaks the profile name rule")
    assert err.count(f"warning: profile name '{name}'") == 1


def test_profile_show_still_reads_an_old_profile(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _old_profile(home, "my prod")
    code, out, err = _cli(["--profile-show", "my prod"], capsys)
    assert code == ExitCode.OK.value
    assert "profile:    my prod" in out
    assert "snapshots:  1" in out
    _one_warning(err, "my prod")


def test_list_snapshots_still_reads_an_old_profile(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _old_profile(home, "my prod")
    code, out, err = _cli(["--list-snapshots", "--profile", "my prod"], capsys)
    assert code == ExitCode.OK.value
    assert "rs1" in out
    _one_warning(err, "my prod")


def test_the_credential_lookup_still_reads_an_old_profile(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _old_profile(home, "my prod")
    code, out, err = _cli(["--show-config", "--profile", "my prod"], capsys)
    assert code == ExitCode.OK.value
    assert "source:    profile:my prod" in out
    _one_warning(err, "my prod")


def test_profile_test_still_reads_an_old_profile(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from aa_auto_sdr.api.sign_in import StepResult
    from aa_auto_sdr.cli.commands import profiles as profiles_cmd

    _old_profile(home, "my prod")
    seen: list[Any] = []

    def fake_request_token(creds: Any) -> StepResult:
        seen.append(creds.client_id)
        return StepResult(ok=False, code="bad_secret", message="stub answer")

    monkeypatch.setattr(profiles_cmd, "request_token", fake_request_token)
    code, _, err = _cli(["--profile-test", "my prod"], capsys)
    assert code == ExitCode.AUTH.value
    assert seen == [A["client_id"]]
    _one_warning(err, "my prod")


@pytest.mark.parametrize("command", [["rs1"], ["rs1", "--snapshot", "--snapshot-dir", "SNAPS"]], ids=" ".join)
def test_a_run_that_does_not_write_into_the_profile_folder_still_works(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    # A plain report run with a profile writes nothing into the profile folder,
    # and --snapshot-dir moves the snapshots out of it. Both get to sign-in,
    # which the stub refuses, so nothing is fetched.
    _old_profile(home, "my prod")
    signed_in: list[str] = []

    def from_credentials(cls: Any, creds: Any, **kwargs: Any) -> Any:
        signed_in.append(creds.client_id)
        raise AuthError("stub sign-in refused")

    monkeypatch.setattr(api_client.AaClient, "from_credentials", classmethod(from_credentials))
    argv = [str(tmp_path / "snaps") if part == "SNAPS" else part for part in command]
    before = _tree(home.parent)
    code, _, err = _cli([*argv, "--profile", "my prod"], capsys)
    assert code == ExitCode.AUTH.value
    assert signed_in == [A["client_id"]]
    _one_warning(err, "my prod")
    assert _tree(home.parent) == before


# --- the texts -------------------------------------------------------------


def test_the_warning_text(home: Path) -> None:
    _old_profile(home, "my prod")
    assert profiles.profile_name_warning("my prod", base=home) == (
        "profile name 'my prod' breaks the profile name rule (letters, digits, dots, underscores and hyphens, "
        "starting with a letter or a digit, 64 characters or fewer). This release still reads the profile, "
        "but it does not write into the profile folder. "
        f"Release {profiles.STRICT_PROFILE_NAME_RELEASE} will refuse to read it too. "
        "Renaming the folder keeps the credential and the snapshots, and you then use the profile name "
        f"'my-prod'. To rename it, run: {_rename(home, 'my prod', 'my-prod')}"
    )


def test_the_error_text(home: Path) -> None:
    _old_profile(home, "my prod")
    with pytest.raises(ConfigError) as caught:
        profiles.check_profile_name("my prod", base=home, write=True)
    assert str(caught.value) == (
        "invalid profile name 'my prod': the name can hold letters, digits, dots, underscores and hyphens only. "
        "The tool does not write into a profile folder with this name. It still reads the profile until "
        f"release {profiles.STRICT_PROFILE_NAME_RELEASE}. "
        "Renaming the folder keeps the credential and the snapshots, and you then use the profile name "
        f"'my-prod'. To rename it, run: {_rename(home, 'my prod', 'my-prod')}"
    )
    assert caught.value.code == "invalid_profile_name"


def test_the_windows_form_of_the_rename_command(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profiles, "_windows_shell", lambda: True)
    _old_profile(home, "it's prod")
    orgs = home / "orgs"
    old = str(orgs / "it's prod").replace("'", "''")
    warning = profiles.profile_name_warning("it's prod", base=home)
    assert warning is not None
    assert warning.endswith(f"To rename it, run: Move-Item -LiteralPath '{old}' -Destination '{orgs / 'it-s-prod'}'")


@pytest.mark.skipif(os.name == "nt", reason="these characters cannot be in a Windows folder name")
def test_a_name_with_shell_characters_is_quoted_safely(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profiles, "_windows_shell", lambda: False)
    name = 'a$b"c'
    _old_profile(home, name)
    orgs = home / "orgs"
    warning = profiles.profile_name_warning(name, base=home)
    assert warning is not None
    expected = f"mv {shlex.quote(str(orgs / name))} {shlex.quote(str(orgs / 'a-b-c'))}"
    assert warning.endswith(f"To rename it, run: {expected}")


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


def test_known_differences_names_the_release_that_refuses_reads() -> None:
    root = Path(__file__).resolve().parents[2]
    data = json.loads((root / "known-differences.json").read_text(encoding="utf-8"))
    (entry,) = [d for d in data["differences"] if d["rule"] == "L1.4"]
    assert entry["planned"] == profiles.STRICT_PROFILE_NAME_RELEASE
