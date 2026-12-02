"""Every warning of the config check has a code, and its JSON keeps the shared shape.

The shape is `tests/standard_cases/config-check-v1.schema.json`. It needs a
string `code` in each warning. One test builds each warning that the lookup
can give and checks the JSON against the shape. Another test reads the source
and fails when a warning is added that the first test does not build, or when
a warning, notice or problem is built without a code.
"""

from __future__ import annotations

import ast
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core import notices
from tests.test_standard_cases import _shape, check_shape

_SRC = Path(__file__).resolve().parents[2] / "src" / "aa_auto_sdr"

A = {
    "org_id": "A1B2C3D4E5F6A7B8C9D0E1F2@AdobeOrg",
    "client_id": "aaaa1111bbbb2222cccc3333dddd4444",
    "secret": "fake-secret-A-not-a-credential-0001",
    "scopes": "openid,AdobeID,additional_info.projectedProductContext",
}


def _write(path: Path, data: dict[str, Any], mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary home and working folder. Returns the working folder."""
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(folder)
    return folder


# Each scenario builds one warning and returns the extra options of the run.


def _readable_by_others(work: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _write(work / "config.json", A, mode=0o644)
    return []


def _dotenv_not_utf8(work: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    (work / ".env").write_bytes(b"ORG_ID=\xff\xfe\n")
    (work / ".env").chmod(0o600)
    _write(work / "config.json", A)
    return []


def _dotenv_lower_case_name(work: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    lines = [f"{name.upper()}={value}" for name, value in A.items()]
    (work / ".env").write_text("\n".join([*lines, "secret=other"]) + "\n", encoding="utf-8")
    (work / ".env").chmod(0o600)
    return []


def _dotenv_dollar_value(work: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    lines = [f"{name.upper()}={value}" for name, value in {**A, "scopes": "openid,${EXTRA}"}.items()]
    (work / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (work / ".env").chmod(0o600)
    return []


def _empty_config(work: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _write(work / "config.json", A)
    return ["--config", ""]


_SCENARIOS: dict[str, tuple[str, Callable[[Path, pytest.MonkeyPatch], list[str]]]] = {
    "readable_by_others": ("file_readable_by_others", _readable_by_others),
    "dotenv_not_utf8": ("dotenv_unreadable", _dotenv_not_utf8),
    "dotenv_lower_case_name": ("dotenv_name_not_read", _dotenv_lower_case_name),
    "dotenv_dollar_value": ("dotenv_value_read_as_written", _dotenv_dollar_value),
    "empty_config": ("empty_config_ignored", _empty_config),
}


@pytest.mark.parametrize("scenario", sorted(_SCENARIOS))
def test_each_warning_keeps_the_shared_shape(
    scenario: str, work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, build = _SCENARIOS[scenario]
    if code == "file_readable_by_others" and os.name == "nt":
        pytest.skip("mode bits do not describe access on Windows")
    extra = build(work, monkeypatch)
    for command in ("--config-status", "--show-config"):
        notices.reset()  # each run prints its warnings once; the two runs share this process
        capsys.readouterr()
        exit_code = run(["--quiet", command, "--format", "json", *extra])
        captured = capsys.readouterr()
        report = json.loads(captured.out)
        check_shape(report, _shape("config-check-v1"))
        assert code in [warning["code"] for warning in report["warnings"]], command
        assert exit_code == 0, command
        for warning in report["warnings"]:
            assert f"warning: {warning['message']}" in captured.err.splitlines()


def _message_calls(tree: ast.AST) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Message"
    ]


def _warning_codes_in_source() -> set[str]:
    """The code of each `<lookup>.warnings.append(Message(...))` in the source."""
    codes: set[str] = set()
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "warnings"
            ):
                continue
            (arg,) = node.args
            where = f"{path.name}:{node.lineno}: a warning is added that is not built with Message(code, ...)"
            assert isinstance(arg, ast.Call), where
            assert getattr(arg.func, "id", None) == "Message", where
            codes.add(arg.args[0].value)
    return codes


def test_every_message_is_built_with_a_code() -> None:
    calls = [
        (path, call)
        for path in _SRC.rglob("*.py")
        for call in _message_calls(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert calls
    for path, call in calls:
        first = call.args[0] if call.args else None
        # `error.code or "no_credential"` has a text constant as its fall back, so it is a code too.
        if isinstance(first, ast.BoolOp) and isinstance(first.op, ast.Or):
            first = first.values[-1]
        where = f"{path.name}:{call.lineno}: Message() needs a code as a non-empty text constant"
        assert isinstance(first, ast.Constant), where
        assert isinstance(first.value, str), where
        assert first.value, where


def test_every_warning_in_the_source_has_a_scenario_above() -> None:
    assert _warning_codes_in_source() == {code for code, _ in _SCENARIOS.values()}
