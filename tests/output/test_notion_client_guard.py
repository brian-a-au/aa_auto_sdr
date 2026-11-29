"""Tests for notion_client_guard — credential resolution + company resolver."""

from __future__ import annotations

from aa_auto_sdr.output.notion_client_guard import resolve_notion_company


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


def test_unreadable_dotenv_is_skipped_with_one_warning(tmp_path, monkeypatch, capsys):
    import dotenv.main

    bad = tmp_path / ".env"
    bad.write_bytes(b"NOTION_REGISTRY_COMPANY=\xff\xfe\n")
    monkeypatch.setattr(dotenv.main, "find_dotenv", lambda *_a, **_k: str(bad))
    monkeypatch.delenv("NOTION_REGISTRY_COMPANY", raising=False)
    assert resolve_notion_company(None, "aaco") == "aaco"
    assert resolve_notion_company(None, "aaco") == "aaco"
    err = capsys.readouterr().err
    assert err == (
        "warning: .env: could not read the file for the Notion variables: "
        "the file is not valid UTF-8. The file was skipped.\n"
    )


def test_dotenv_that_raises_an_os_error_is_skipped_with_a_warning(monkeypatch, capsys):
    import dotenv

    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(dotenv, "load_dotenv", refuse)
    monkeypatch.delenv("NOTION_REGISTRY_COMPANY", raising=False)
    assert resolve_notion_company(None, None) == ""
    assert "could not read the file for the Notion variables: Permission denied." in capsys.readouterr().err
