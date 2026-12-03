"""Tests for notion_client_guard — credential resolution + company resolver."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from aa_auto_sdr.output.notion_client_guard import (
    resolve_notion_company,
    resolve_notion_credentials,
    resolve_notion_database_id,
    resolve_notion_token,
)


def test_company_flag_wins(monkeypatch):
    monkeypatch.setenv("NOTION_REGISTRY_COMPANY", "envco")
    assert resolve_notion_company("flagco", "aaco") == "flagco"


def test_company_env_over_aa(monkeypatch):
    monkeypatch.setenv("NOTION_REGISTRY_COMPANY", "envco")
    assert resolve_notion_company(None, "aaco") == "envco"


def test_company_falls_back_to_aa(monkeypatch):
    monkeypatch.delenv("NOTION_REGISTRY_COMPANY", raising=False)
    assert resolve_notion_company(None, "aaco") == "aaco"


def test_company_empty_when_nothing(monkeypatch):
    monkeypatch.delenv("NOTION_REGISTRY_COMPANY", raising=False)
    assert resolve_notion_company(None, None) == ""


_NOTION = ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID", "NOTION_REGISTRY_DATABASE_ID", "NOTION_REGISTRY_COMPANY")


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working folder inside a parent folder, with no Notion variable set."""
    for name in (*_NOTION, "ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "OTHER"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "parent" / "work"
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)
    return folder


def _dotenv(folder: Path, text: str) -> None:
    (folder / ".env").write_text(text, encoding="utf-8")


def test_the_settings_come_from_dotenv_in_the_working_folder(work: Path) -> None:
    _dotenv(
        work,
        "NOTION_TOKEN=tok\nNOTION_PARENT_PAGE_ID=page\nNOTION_REGISTRY_DATABASE_ID=db\nNOTION_REGISTRY_COMPANY=co\n",
    )
    assert resolve_notion_credentials() == ("tok", "page")
    assert resolve_notion_database_id(cli_override=None, disabled=False) == "db"
    assert resolve_notion_company(None, "aaco") == "co"


def test_the_environment_wins_over_dotenv(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dotenv(work, "NOTION_TOKEN=from-file\n")
    monkeypatch.setenv("NOTION_TOKEN", "from-env")
    assert resolve_notion_token() == "from-env"


def test_dotenv_in_a_parent_folder_is_not_read(work: Path) -> None:
    _dotenv(work.parent, "NOTION_REGISTRY_DATABASE_ID=from-parent\nNOTION_REGISTRY_COMPANY=from-parent\n")
    assert resolve_notion_database_id(cli_override=None, disabled=False) is None
    assert resolve_notion_company(None, "aaco") == "aaco"


def test_dotenv_is_not_loaded_into_the_environment(work: Path) -> None:
    _dotenv(work, "NOTION_TOKEN=tok\nORG_ID=x@AdobeOrg\nSECRET=not-a-secret-0001\nOTHER=1\n")
    assert resolve_notion_token() == "tok"
    for name in ("NOTION_TOKEN", "ORG_ID", "SECRET", "OTHER"):
        assert name not in os.environ, name


def test_a_dotenv_value_is_read_as_written(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PART", "x")
    _dotenv(work, 'NOTION_REGISTRY_COMPANY="Acme ${PART}"\n')
    assert resolve_notion_company(None, None) == "Acme ${PART}"


def test_a_lower_case_name_in_dotenv_is_not_read(work: Path) -> None:
    _dotenv(work, "notion_registry_company=co\n")
    assert resolve_notion_company(None, "aaco") == "aaco"


def test_unreadable_dotenv_is_skipped_with_one_warning(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (work / ".env").write_bytes(b"NOTION_REGISTRY_COMPANY=\xff\xfe\n")
    assert resolve_notion_company(None, "aaco") == "aaco"
    assert resolve_notion_company(None, "aaco") == "aaco"
    err = capsys.readouterr().err
    assert err == (
        "warning: .env: could not read the file for the Notion variables: "
        "the file is not valid UTF-8. The file was skipped.\n"
    )


def test_dotenv_that_raises_an_os_error_is_skipped_with_a_warning(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import dotenv

    def refuse(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    _dotenv(work, "NOTION_REGISTRY_COMPANY=co\n")
    monkeypatch.setattr(dotenv, "dotenv_values", refuse)
    assert resolve_notion_company(None, None) == ""
    assert "could not read the file for the Notion variables: Permission denied." in capsys.readouterr().err
