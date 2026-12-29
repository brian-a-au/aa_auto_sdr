"""Tests for NotionWriter, credential resolution, and API layer."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from aa_auto_sdr.api import models
from aa_auto_sdr.core.exceptions import OutputError
from aa_auto_sdr.output import registry
from aa_auto_sdr.output.notion_client_guard import resolve_notion_credentials, resolve_notion_token
from aa_auto_sdr.output.notion_registry import REGISTRY_FILENAME, collect_superseded, load_registry
from aa_auto_sdr.output.writers import notion as notion_writer_mod
from aa_auto_sdr.sdr.document import SdrDocument


def _make_doc() -> SdrDocument:
    rs = models.ReportSuite(
        rsid="examplersid1",
        name="Example RS",
        timezone="UTC",
        currency="USD",
        parent_rsid=None,
    )
    return SdrDocument(
        report_suite=rs,
        dimensions=[],
        metrics=[],
        segments=[],
        calculated_metrics=[],
        virtual_report_suites=[],
        classifications=[],
        captured_at=datetime(2026, 5, 14, 10, 0, 0, tzinfo=UTC),
        tool_version="1.18.0",
    )


@pytest.fixture(autouse=True)
def _reset_notion_singleton():
    """Reset the NotionWriter singleton's per-run attrs after each test.

    Tests that set force_new / database_id / disable_registry on the
    registered singleton must not leak that state to later tests (here or in
    other files). pipeline/single.py sets these per-run in production, so a
    clean default after each test matches real behavior.
    """
    yield
    registry.bootstrap()
    nw = registry.get_writer("notion")
    nw.force_new = False
    nw.database_id = None
    nw.disable_registry = False
    nw.company = ""


def test_resolve_notion_credentials_reads_env(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "secret-token")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent-page-id")
    assert resolve_notion_credentials() == ("secret-token", "parent-page-id")


def test_resolve_notion_credentials_missing_token_exits(monkeypatch):
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.delenv("NOTION_PARENT_PAGE_ID", raising=False)
    with pytest.raises(SystemExit) as exc:
        resolve_notion_credentials()
    assert exc.value.code == 1


def test_resolve_notion_credentials_missing_parent_exits(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "secret-token")
    monkeypatch.delenv("NOTION_PARENT_PAGE_ID", raising=False)
    with pytest.raises(SystemExit) as exc:
        resolve_notion_credentials()
    assert exc.value.code == 1


def test_resolve_notion_token_returns_token_without_parent_page(monkeypatch):
    """resolve_notion_token succeeds when only NOTION_TOKEN is set (no NOTION_PARENT_PAGE_ID)."""
    monkeypatch.setenv("NOTION_TOKEN", "token-only")
    monkeypatch.delenv("NOTION_PARENT_PAGE_ID", raising=False)
    assert resolve_notion_token() == "token-only"


def test_resolve_notion_token_missing_token_exits(monkeypatch):
    """resolve_notion_token exits 1 when NOTION_TOKEN is absent."""
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.delenv("NOTION_PARENT_PAGE_ID", raising=False)
    with pytest.raises(SystemExit) as exc:
        resolve_notion_token()
    assert exc.value.code == 1


# --- API layer (clear / append / create-or-update) ---


def test_clear_page_blocks_deletes_all_children():
    client = MagicMock()
    client.blocks.children.list.return_value = {
        "results": [{"id": "b1"}, {"id": "b2"}],
        "has_more": False,
    }
    notion_writer_mod._clear_page_blocks(client, "page-id")
    assert client.blocks.delete.call_count == 2


def test_clear_page_blocks_paginates():
    client = MagicMock()
    page1 = {"results": [{"id": "a"}], "has_more": True, "next_cursor": "c1"}
    page2 = {"results": [{"id": "b"}], "has_more": False}
    client.blocks.children.list.side_effect = [page1, page2]
    notion_writer_mod._clear_page_blocks(client, "page-id")
    assert client.blocks.children.list.call_count == 2
    assert client.blocks.delete.call_count == 2


def test_append_blocks_batches_at_100():
    client = MagicMock()
    blocks = [{"type": "paragraph", "paragraph": {}} for _ in range(250)]
    notion_writer_mod._append_blocks(client, "page-id", blocks, batch_size=100)
    assert client.blocks.children.append.call_count == 3


def _sent(client) -> list[list[dict]]:
    """The `children` list of each append request, in call order."""
    return [c.kwargs["children"] for c in client.blocks.children.append.call_args_list]


def test_append_blocks_keeps_each_request_within_1000_elements():
    from aa_auto_sdr.output.notion_blocks import _table_block

    table = _table_block([["a", "b"]] * 99, ["c1", "c2"])  # 1 table + 100 rows = 101 elements
    blocks = [table] * 12
    client = MagicMock()
    notion_writer_mod._append_blocks(client, "page-id", blocks)
    sent = _sent(client)
    assert len(sent) >= 2
    assert all(sum(notion_writer_mod._block_elements(b) for b in req) <= 1000 for req in sent)
    assert [b for req in sent for b in req] == blocks


def test_append_blocks_keeps_each_request_under_byte_budget():
    # 90 blocks stay under the 100-block cap, so only the byte budget can split them (about 540 KB).
    blocks = [{"type": "paragraph", "paragraph": {"rich_text": [{"text": {"content": "x" * 6000}}]}}] * 90
    client = MagicMock()
    notion_writer_mod._append_blocks(client, "page-id", blocks)
    sent = _sent(client)
    assert len(sent) >= 2
    assert all(len(json.dumps({"children": req})) <= 450_000 for req in sent)
    assert [b for req in sent for b in req] == blocks


def test_append_blocks_sends_oversized_block_alone():
    small = {"type": "divider", "divider": {}}
    big = {"type": "paragraph", "paragraph": {"rich_text": [{"text": {"content": "y" * 500_000}}]}}
    blocks = [small, big, small]
    client = MagicMock()
    notion_writer_mod._append_blocks(client, "page-id", blocks)
    assert _sent(client) == [[small], [big], [small]]


def test_create_or_update_page_creates_new_when_not_in_registry(tmp_path):
    client = MagicMock()
    client.pages.create.return_value = {"id": "new-page-id"}
    registry_path = tmp_path / REGISTRY_FILENAME

    page_id = notion_writer_mod._create_or_update_page(
        client,
        "parent-id",
        "Title",
        "examplersid1",
        [{"type": "paragraph"}],
        registry_path,
        force_new=False,
    )
    assert page_id == "new-page-id"
    client.pages.create.assert_called_once()
    # registry now holds the new id in object shape
    entry = json.loads(registry_path.read_text())["examplersid1"]
    assert entry["current"] == "new-page-id"
    assert entry["superseded"] == []

    # The Notion API expects the title to arrive as a fully-shaped title
    # property object (not a bare rich-text array). Guard the wire shape
    # against accidental regression.
    create_kwargs = client.pages.create.call_args.kwargs
    title_property = create_kwargs["properties"]["title"]
    assert "title" in title_property, "title must be wrapped in a title property object"
    assert title_property["title"][0]["text"]["content"] == "Title"


@pytest.mark.parametrize("registry_fails", [False, True])
def test_partial_append_retries_same_page(tmp_path, monkeypatch, registry_fails):
    client = MagicMock()
    client.pages.create.return_value = {"id": "created-once"}
    client.blocks.children.list.return_value = {"results": [{"id": "partial-block"}], "has_more": False}
    client.blocks.children.append.side_effect = [RuntimeError("append failed"), RuntimeError("append failed"), None]
    registry_path = tmp_path / REGISTRY_FILENAME
    known_pages: dict[str, str] = {}
    if registry_fails:
        real_store = notion_writer_mod.store_page_id
        failures = [True]

        def flaky_store(*args):
            if failures:
                failures.pop()
                raise OSError("registry unavailable")
            real_store(*args)

        monkeypatch.setattr(notion_writer_mod, "store_page_id", flaky_store)

    for _ in range(2 + int(registry_fails)):
        with pytest.raises((RuntimeError, OutputError)):
            notion_writer_mod._create_or_update_page(
                client,
                "parent",
                "Title",
                "rsid",
                [{"type": "paragraph"}],
                registry_path,
                force_new=False,
                known_pages=known_pages,
            )
    assert (
        notion_writer_mod._create_or_update_page(
            client,
            "parent",
            "Title",
            "rsid",
            [{"type": "paragraph"}],
            registry_path,
            force_new=False,
            known_pages=known_pages,
        )
        == "created-once"
    )
    client.pages.create.assert_called_once()
    assert all(call.kwargs["block_id"] == "created-once" for call in client.blocks.children.append.call_args_list)
    assert client.blocks.delete.call_count >= 1
    assert known_pages == {"rsid": "created-once"}


def test_pending_watch_retry_respects_standalone_force_new_page(tmp_path):
    client = MagicMock()
    client.pages.create.side_effect = [{"id": "A"}, {"id": "B"}]
    client.blocks.children.list.return_value = {"results": [], "has_more": False}
    client.blocks.children.append.side_effect = [RuntimeError("append failed"), None, None]
    registry_path = tmp_path / REGISTRY_FILENAME
    known_pages: dict[str, str] = {}
    args = (client, "parent", "Title", "rsid", [{"type": "paragraph"}], registry_path)

    with pytest.raises(RuntimeError, match="append failed"):
        notion_writer_mod._create_or_update_page(*args, force_new=False, known_pages=known_pages)
    assert known_pages == {"rsid": "A"}

    assert notion_writer_mod._create_or_update_page(*args, force_new=True) == "B"
    assert notion_writer_mod._create_or_update_page(*args, force_new=False, known_pages=known_pages) == "B"

    registry = load_registry(registry_path)
    assert known_pages == {"rsid": "B"}
    assert registry["rsid"] == {"current": "B", "superseded": ["A"]}
    assert collect_superseded(registry) == [("rsid", "A")]
    assert [call.kwargs["block_id"] for call in client.blocks.children.append.call_args_list] == ["A", "B", "B"]
    assert client.pages.create.call_count == 2


def test_ambiguous_create_failure_remains_observable(tmp_path):
    client = MagicMock()
    client.pages.create.side_effect = TimeoutError("creation outcome unknown")
    known_pages: dict[str, str] = {}
    with pytest.raises(TimeoutError, match="unknown"):
        notion_writer_mod._create_or_update_page(
            client,
            "parent",
            "Title",
            "rsid",
            [],
            tmp_path / REGISTRY_FILENAME,
            force_new=False,
            known_pages=known_pages,
        )
    assert known_pages == {}


def test_create_or_update_page_updates_existing_when_in_registry(tmp_path):
    registry_path = tmp_path / REGISTRY_FILENAME
    registry_path.write_text(json.dumps({"examplersid1": "existing-page"}))

    client = MagicMock()
    client.blocks.children.list.return_value = {
        "results": [{"id": "old-block"}],
        "has_more": False,
    }

    page_id = notion_writer_mod._create_or_update_page(
        client,
        "parent-id",
        "Title",
        "examplersid1",
        [{"type": "paragraph"}],
        registry_path,
        force_new=False,
    )
    assert page_id == "existing-page"
    client.pages.create.assert_not_called()
    client.blocks.delete.assert_called_once_with(block_id="old-block")
    client.blocks.children.append.assert_called_once()


def test_create_or_update_page_force_new_ignores_registry(tmp_path):
    registry_path = tmp_path / REGISTRY_FILENAME
    registry_path.write_text(json.dumps({"examplersid1": "existing-page"}))

    client = MagicMock()
    client.pages.create.return_value = {"id": "brand-new-page"}

    page_id = notion_writer_mod._create_or_update_page(
        client,
        "parent-id",
        "Title",
        "examplersid1",
        [{"type": "paragraph"}],
        registry_path,
        force_new=True,
    )
    assert page_id == "brand-new-page"
    client.pages.create.assert_called_once()
    # registry entry replaced; old id tombstoned in superseded
    entry = json.loads(registry_path.read_text())["examplersid1"]
    assert entry["current"] == "brand-new-page"
    assert entry["superseded"] == ["existing-page"]


# --- NotionWriter end-to-end ---


def test_notion_writer_register_in_registry():
    registry.bootstrap()
    writer = registry.get_writer("notion")
    assert writer.__class__.__name__ == "NotionWriter"


def test_notion_writer_write_returns_registry_path(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")
    doc = _make_doc()
    output_path = tmp_path / f"{doc.report_suite.rsid}.notion"

    mock_client = MagicMock()
    mock_client.pages.create.return_value = {"id": "page-xyz"}

    Client_factory = MagicMock(return_value=mock_client)
    with patch.object(notion_writer_mod, "_require_notion_client", return_value=Client_factory):
        writer = notion_writer_mod.NotionWriter()
        writer.force_new = False
        result = writer.write(doc, output_path)

    assert result == [tmp_path / REGISTRY_FILENAME]
    mock_client.pages.create.assert_called_once()


def test_notion_writer_wraps_request_error_as_output_error(tmp_path, monkeypatch):
    from notion_client.errors import RequestTimeoutError

    from aa_auto_sdr.core.exceptions import OutputError

    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")
    doc = _make_doc()
    mock_client = MagicMock()
    mock_client.pages.create.side_effect = RequestTimeoutError()
    Client_factory = MagicMock(return_value=mock_client)
    with patch.object(notion_writer_mod, "_require_notion_client", return_value=Client_factory):
        writer = notion_writer_mod.NotionWriter()
        writer.force_new = False
        with pytest.raises(OutputError, match="notion publish failed for rsid="):
            writer.write(doc, tmp_path / f"{doc.report_suite.rsid}.notion")


def test_notion_writer_force_new_creates_fresh_page(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")
    doc = _make_doc()
    # Pre-existing registry entry
    (tmp_path / REGISTRY_FILENAME).write_text(json.dumps({"examplersid1": "old-page"}))
    output_path = tmp_path / f"{doc.report_suite.rsid}.notion"

    mock_client = MagicMock()
    mock_client.pages.create.return_value = {"id": "fresh-page"}
    Client_factory = MagicMock(return_value=mock_client)

    with patch.object(notion_writer_mod, "_require_notion_client", return_value=Client_factory):
        writer = notion_writer_mod.NotionWriter()
        writer.force_new = True
        writer.write(doc, output_path)

    mock_client.pages.create.assert_called_once()
    # old page id moved to superseded; current points to fresh page
    entry = json.loads((tmp_path / REGISTRY_FILENAME).read_text())["examplersid1"]
    assert entry["current"] == "fresh-page"
    assert entry["superseded"] == ["old-page"]


def test_notion_writer_emits_structured_log(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")
    doc = _make_doc()
    output_path = tmp_path / f"{doc.report_suite.rsid}.notion"

    mock_client = MagicMock()
    mock_client.pages.create.return_value = {"id": "page-xyz"}
    Client_factory = MagicMock(return_value=mock_client)

    with (
        patch.object(notion_writer_mod, "_require_notion_client", return_value=Client_factory),
        caplog.at_level("INFO", logger=notion_writer_mod.logger.name),
    ):
        writer = notion_writer_mod.NotionWriter()
        writer.write(doc, output_path)

    assert any("format=notion" in r.message for r in caplog.records)


# --- v1.19.0: registry database-ID resolver ---


def test_resolve_notion_database_id_returns_none_when_unset(monkeypatch):
    from aa_auto_sdr.output.notion_client_guard import resolve_notion_database_id

    monkeypatch.delenv("NOTION_REGISTRY_DATABASE_ID", raising=False)
    assert resolve_notion_database_id(cli_override=None, disabled=False) is None


def test_resolve_notion_database_id_uses_env(monkeypatch):
    from aa_auto_sdr.output.notion_client_guard import resolve_notion_database_id

    monkeypatch.setenv("NOTION_REGISTRY_DATABASE_ID", "env-db-id")
    assert resolve_notion_database_id(cli_override=None, disabled=False) == "env-db-id"


def test_resolve_notion_database_id_cli_override_wins(monkeypatch):
    from aa_auto_sdr.output.notion_client_guard import resolve_notion_database_id

    monkeypatch.setenv("NOTION_REGISTRY_DATABASE_ID", "env-db-id")
    assert resolve_notion_database_id(cli_override="flag-db-id", disabled=False) == "flag-db-id"


def test_resolve_notion_database_id_disabled_short_circuits(monkeypatch):
    from aa_auto_sdr.output.notion_client_guard import resolve_notion_database_id

    monkeypatch.setenv("NOTION_REGISTRY_DATABASE_ID", "env-db-id")
    assert resolve_notion_database_id(cli_override="flag-db-id", disabled=True) is None


def test_notion_writer_has_database_id_and_disable_registry_attrs():
    """NotionWriter exposes the per-run knobs pipeline/single.py mutates.

    Mirrors the v1.18.0 force_new pattern: pipeline reaches the registered
    singleton via `registry.get_writer("notion")` and sets the attributes
    before `write()` runs.
    """
    from aa_auto_sdr.output import registry as out_registry

    out_registry.bootstrap()
    nw = out_registry.get_writer("notion")

    assert nw.database_id is None
    assert nw.disable_registry is False

    nw.database_id = "db-from-pipeline"
    nw.disable_registry = True

    assert out_registry.get_writer("notion") is nw  # singleton identity
    assert nw.database_id == "db-from-pipeline"
    assert nw.disable_registry is True

    # Restore for downstream tests
    nw.database_id = None
    nw.disable_registry = False


# --- v1.19.0: writer wires the database upsert ---


def test_writer_skips_database_when_id_is_none(monkeypatch, tmp_path):
    """Behavior is byte-identical to v1.18.0 when database_id is None."""
    registry.bootstrap()
    writer = registry.get_writer("notion")
    writer.database_id = None
    writer.disable_registry = False
    writer.force_new = False

    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")
    monkeypatch.delenv("NOTION_REGISTRY_DATABASE_ID", raising=False)

    fake_client = MagicMock()
    fake_client.pages.create.return_value = {"id": "page-1"}
    fake_client.blocks.children.list.return_value = {"results": [], "has_more": False}

    monkeypatch.setattr(
        notion_writer_mod,
        "_require_notion_client",
        lambda: MagicMock(return_value=fake_client),
    )

    paths = writer.write(_make_doc(), tmp_path / "examplersid1.notion")

    assert paths == [tmp_path / REGISTRY_FILENAME]
    fake_client.databases.retrieve.assert_not_called()
    fake_client.data_sources.query.assert_not_called()


def test_writer_upserts_row_when_database_id_set(monkeypatch, tmp_path):
    registry.bootstrap()
    writer = registry.get_writer("notion")
    writer.database_id = "db-id"
    writer.disable_registry = False
    writer.force_new = False

    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")

    fake_client = MagicMock()
    fake_client.blocks.children.list.return_value = {"results": [], "has_more": False}
    fake_client.databases.retrieve.return_value = {"data_sources": [{"id": "ds-1", "name": "ds"}]}
    fake_client.data_sources.retrieve.return_value = {
        "properties": {
            p: {"type": "x"}
            for p in (
                "Name",
                "RSID",
                "Last Updated",
                "Tool Version",
                "Dimensions",
                "Metrics",
                "Segments",
                "Calculated Metrics",
                "Virtual Report Suites",
                "Classifications",
            )
        },
    }
    fake_client.data_sources.query.return_value = {"results": []}
    fake_client.pages.create.side_effect = [
        {"id": "page-1"},  # detail page
        {"id": "row-1"},  # database row
    ]

    monkeypatch.setattr(
        notion_writer_mod,
        "_require_notion_client",
        lambda: MagicMock(return_value=fake_client),
    )

    writer.write(_make_doc(), tmp_path / "examplersid1.notion")

    fake_client.databases.retrieve.assert_called_once_with(database_id="db-id")
    fake_client.data_sources.query.assert_called_once()


def test_writer_logs_registry_skipped_when_no_db(monkeypatch, tmp_path, caplog):
    """notion_registry_skipped is emitted at DEBUG when database_id resolves to None."""
    import logging

    registry.bootstrap()
    writer = registry.get_writer("notion")
    writer.database_id = None
    writer.disable_registry = False
    writer.force_new = False

    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")
    monkeypatch.delenv("NOTION_REGISTRY_DATABASE_ID", raising=False)

    fake_client = MagicMock()
    fake_client.pages.create.return_value = {"id": "page-1"}
    fake_client.blocks.children.list.return_value = {"results": [], "has_more": False}

    monkeypatch.setattr(
        notion_writer_mod,
        "_require_notion_client",
        lambda: MagicMock(return_value=fake_client),
    )

    with caplog.at_level(logging.DEBUG, logger="aa_auto_sdr.output.writers.notion"):
        writer.write(_make_doc(), tmp_path / "examplersid1.notion")

    assert any("notion_registry_skipped" in r.message for r in caplog.records)


def test_writer_continues_when_database_upsert_fails(monkeypatch, tmp_path, caplog):
    """Detail page is the primary artifact — DB errors WARN and continue."""
    import logging

    registry.bootstrap()
    writer = registry.get_writer("notion")
    writer.database_id = "db-id"
    writer.disable_registry = False
    writer.force_new = False

    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")

    fake_client = MagicMock()
    fake_client.pages.create.return_value = {"id": "page-1"}
    fake_client.blocks.children.list.return_value = {"results": [], "has_more": False}
    fake_client.databases.retrieve.side_effect = Exception("simulated 401")

    monkeypatch.setattr(
        notion_writer_mod,
        "_require_notion_client",
        lambda: MagicMock(return_value=fake_client),
    )

    with caplog.at_level(logging.WARNING, logger="aa_auto_sdr.output.writers.notion"):
        paths = writer.write(_make_doc(), tmp_path / "examplersid1.notion")

    assert paths == [tmp_path / REGISTRY_FILENAME]
    assert any("notion_registry_unavailable" in r.message for r in caplog.records)


# --- v1.20.0: company threading through the writer ---


def test_writer_threads_company_to_upsert(monkeypatch, tmp_path):
    """writer.company is forwarded as company= kwarg to upsert_row."""
    captured: dict = {}

    def fake_upsert(client, **kwargs):
        captured.update(kwargs)
        return "row1"

    monkeypatch.setattr("aa_auto_sdr.output.writers.notion.upsert_row", fake_upsert)
    monkeypatch.setattr(
        "aa_auto_sdr.output.writers.notion.resolve_notion_database_id",
        lambda **_kwargs: "db1",
    )
    monkeypatch.setenv("NOTION_TOKEN", "tok")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "parent")

    fake_client = MagicMock()
    fake_client.pages.create.return_value = {"id": "page-1"}
    fake_client.blocks.children.list.return_value = {"results": [], "has_more": False}

    monkeypatch.setattr(
        notion_writer_mod,
        "_require_notion_client",
        lambda: MagicMock(return_value=fake_client),
    )

    registry.bootstrap()
    writer = registry.get_writer("notion")
    writer.database_id = "db1"
    writer.disable_registry = False
    writer.force_new = False
    writer.company = "acme"

    writer.write(_make_doc(), tmp_path / "examplersid1.notion")

    assert captured.get("company") == "acme"


def test_writer_company_attr_defaults_to_empty_string():
    """NotionWriter exposes company as a class attribute defaulting to empty string."""
    from aa_auto_sdr.output import registry as out_registry

    out_registry.bootstrap()
    nw = out_registry.get_writer("notion")
    assert nw.company == ""


def test_partial_upload_retry_reuses_persisted_page_without_memory(tmp_path):
    client = MagicMock()
    client.pages.create.return_value = {"id": "persisted-page"}
    client.blocks.children.append.side_effect = [RuntimeError("partial upload"), None]
    client.blocks.children.list.return_value = {
        "results": [{"id": "partial-block"}],
        "has_more": False,
    }
    registry_path = tmp_path / REGISTRY_FILENAME
    args = (client, "parent", "Title", "rsid", [{"type": "paragraph"}], registry_path)
    with pytest.raises(RuntimeError, match="partial upload"):
        notion_writer_mod._create_or_update_page(*args, force_new=False)
    assert json.loads(registry_path.read_text())["rsid"]["current"] == "persisted-page"
    assert notion_writer_mod._create_or_update_page(*args, force_new=False) == "persisted-page"
    client.pages.create.assert_called_once()
    client.blocks.delete.assert_called_once_with(block_id="partial-block")
    assert [call.kwargs["block_id"] for call in client.blocks.children.append.call_args_list] == [
        "persisted-page",
        "persisted-page",
    ]
