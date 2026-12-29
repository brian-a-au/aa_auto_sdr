"""Everything the tool sends to Notion fits the limits, and every failed call ends in a typed exit.

The actions come from `ACTIONS`, the failures from the Notion client and httpx, and the
calls from the run itself, so a new action, error type or request is covered at once."""

from __future__ import annotations

import errno
import inspect
import itertools
import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import notion_client
import pytest

from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output import notion_database
from aa_auto_sdr.output.notion_database import PROPERTY_SCHEMA, REQUIRED_PROPERTIES, clear_data_source_cache
from aa_auto_sdr.output.notion_registry import REGISTRY_FILENAME, collect_superseded, load_registry
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES
from tests.contracts import _notion
from tests.contracts._harness import (
    ACTIONS,
    RSID,
    RSID_2,
    Action,
    Result,
    Workspace,
    fake_handle,
    raw_suite,
    watch_cycles,
)
from tests.contracts._notion import NotionServer, broken_limit, connect, faults
from tests.contracts.test_diff_laws import document
from tests.contracts.test_outputs import HOSTILE, SURROGATE

FAULTS = faults()
_DATABASE = ("--notion-registry-database", "db1")
# Every command line that talks to Notion: the actions, and the runs with `--format notion`.
NOTION_RUNS: dict[str, Action] = {name: action for name, action in ACTIONS.items() if action.notion} | {
    f"{name} --format notion": Action((*ACTIONS[name].argv, "--format", "notion", *_DATABASE))
    for name in ("generate", "batch", "watch")
}
PUBLISHING = [n for n in NOTION_RUNS if "--format" in n or n == "push_to_notion"]
KEEPS_RUNNING = {"watch --format notion": "a failed publish waits for the next cycle, and the user stops the loop"}
SCHEMA = {name: {"type": spec["type"]} for name, spec in PROPERTY_SCHEMA.items()}
REQUIRED = {name: SCHEMA[name] for name in REQUIRED_PROPERTIES}
ORPHANS = {RSID: {"current": "page9001", "superseded": ["page9002", "page9003"]}}


def report(failures: list[str], rule: str) -> None:
    if failures:
        lines = [f"  {ascii(f)[1:300]}" for f in failures[:25]]
        pytest.fail("\n".join([rule, *lines, f"({len(failures)} in all)"]), pytrace=False)


def start(ws: Workspace, name: str) -> tuple[NotionServer, Path]:
    """A new Notion with nothing in it, and the registry file as the command expects it."""
    registry = ws.root / REGISTRY_FILENAME
    registry.unlink(missing_ok=True)
    server = NotionServer(schema={} if name == "notion_repair_database" else dict(SCHEMA))
    if name == "notion_prune_orphans":
        registry.write_text(json.dumps(ORPHANS), encoding="utf-8")
    connect(ws.monkeypatch, server)
    return server, registry


def run(ws: Workspace, name: str, *extra: str) -> Result:
    if name.startswith("watch"):  # without a snapshot, the first cycle publishes
        shutil.rmtree(ws.files["store"], ignore_errors=True)
    argv = ws.argv(NOTION_RUNS[name], *extra)
    if name in PUBLISHING:
        argv += ["--output-dir", str(ws.root)]
    if name == "push_to_notion":
        argv += _DATABASE
    return ws.run(argv)


def problems(name: str, result: Result) -> Iterator[str]:
    """What the user must never see."""
    if result.escaped is not None:
        yield f"{type(result.escaped).__name__} escapes"
    if "Traceback" in result.err:
        yield "a traceback on stderr"
    if result.code not in set(ExitCode):
        yield f"exit code {result.code} is not in ExitCode"


def lost_pages(server: NotionServer, registry: Path, result: Result) -> list[str]:
    """Pages that exist in Notion, and that neither the registry nor the message names."""
    known = [p for e in load_registry(registry).values() for p in (e["current"], *e["superseded"])]
    return [p for p in server.pages if p not in known and p not in result.err + result.out]


def test_every_run_works_and_publishes_every_component(ws: Workspace) -> None:
    for name in NOTION_RUNS:
        server, registry = start(ws, name)
        result = run(ws, name)
        assert [*problems(name, result), result.code] == [0], result
        assert server.calls, f"{name} made no Notion call"
        assert not server.refused, f"{name}: {server.refused}"
        if name in PUBLISHING:
            suites = [RSID, RSID_2] if "batch" in name else [RSID]
            assert set(load_registry(registry)) == set(suites), name
            for rsid in suites:
                cells = server.table_rows(load_registry(registry)[rsid]["current"])
                raw = raw_suite(rsid)
                ids = {row["id"] for family in raw.values() if isinstance(family, list) for row in family}
                assert len(raw) - 1 == len(COMPONENT_FAMILIES)
                assert ids <= set(cells), f"{name}: rows are missing"
            assert len(server.rows) == len(suites), f"{name}: the registry database has {len(server.rows)} rows"
    server, registry = start(ws, "notion_prune_orphans")
    run(ws, "notion_prune_orphans")
    assert server.archived == {"page9002", "page9003"}
    assert not collect_superseded(load_registry(registry))


def test_every_kind_of_failure_is_a_typed_exit(ws: Workspace) -> None:
    """Notion is down in every way it can be: each action says so, and exits with a code that is not 0."""
    failures: list[str] = []
    for name in NOTION_RUNS:
        for kind, fault in FAULTS.items():
            server, registry = start(ws, name)
            before = registry.read_bytes() if registry.exists() else None
            server.fail = lambda _n, fault=fault: fault
            result = run(ws, name)
            failures += [f"{name}, {kind}: {p}" for p in problems(name, result)]
            if name in KEEPS_RUNNING:
                if result.code != 0 or "notion_watch_publish_failed" not in result.err:
                    failures.append(f"{name}, {kind}: the loop ends, or says nothing about the failure")
                continue
            if name == "notion_prune_orphans" and kind == "object_not_found":
                continue  # a page that is gone already is what prune wants
            if result.code == 0 or not (result.err or result.out).strip():
                failures.append(f"{name}, {kind}: every call failed, and the exit code is {result.code}")
            if (registry.read_bytes() if registry.exists() else None) != before:
                failures.append(f"{name}, {kind}: the registry file changed, although nothing happened in Notion")
    report(failures, "A failed Notion call ends in a typed exit and an error line. See notion_request_errors().")


def test_a_failure_at_any_call_loses_no_page(ws: Workspace) -> None:
    """After a run that fails at call N, each page is on record, and the next run fills the same page."""
    failures: list[str] = []
    for name in PUBLISHING:
        for repeat in (False, True):  # a first publish, and an update of the page
            number, more = 0, True
            while more:
                server, registry = start(ws, name)
                if repeat:
                    run(ws, name)
                first = len(server.calls)
                server.fail = lambda n, at=first + number: FAULTS["ConnectError"] if n == at else None
                result = run(ws, name)
                more = len(server.calls) > first + number
                label = f"{name}{' again' if repeat else ''}, call {number}"
                failures += [f"{label}: {p}" for p in problems(name, result)]
                if lost := lost_pages(server, registry, result):
                    failures.append(f"{label}: nothing records the page {lost}")
                server.fail = lambda _n: None
                again = run(ws, name)
                suites = 2 if "batch" in name else 1
                if again.code != 0 or len(server.pages) != suites or len(server.rows) != suites:
                    failures.append(f"{label}: the next run leaves {len(server.pages)} pages, {len(server.rows)} rows")
                if empty := [p for p, blocks in server.pages.items() if not blocks]:
                    failures.append(f"{label}: the page {empty} stays empty")
                number += 1
            assert number > 3, f"{name} made only {number} calls"
    report(failures, "Record a new page before filling it, and use the recorded page in the next run.")


def test_a_registry_that_cannot_be_written_or_read_loses_no_page(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    failures: list[str] = []
    real = os.replace

    def refuse(source: Any, target: Any) -> None:
        if str(target).endswith(REGISTRY_FILENAME):
            raise PermissionError(errno.EACCES, "refused", str(target))
        real(source, target)

    for name in PUBLISHING:
        server, registry = start(ws, name)
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", refuse)
            result = run(ws, name)
        failures += [f"{name}, registry not writable: {p}" for p in problems(name, result)]
        if name not in KEEPS_RUNNING and result.code == 0:
            failures.append(f"{name}: the registry was not saved, and the exit code is 0")
        if lost := lost_pages(server, registry, result):
            failures.append(f"{name}, registry not writable: the error does not name the page {lost}")
    for name in [*PUBLISHING, "notion_prune_orphans"]:
        for content in (b"<<<<<<< HEAD\n{}", b"[]", b"\xff\xfe{", b"null", b"1"):
            server, registry = start(ws, name)
            registry.write_bytes(content)
            result = run(ws, name)
            failures += [f"{name}, registry {content!r}: {p}" for p in problems(name, result)]
            if registry.read_bytes() != content or server.pages:
                failures.append(f"{name}, registry {content!r}: the file was replaced, or a second page was made")
            if name not in KEEPS_RUNNING and result.code == 0:
                failures.append(f"{name}, registry {content!r}: exit code 0")
    report(failures, "The registry holds the only record of the page IDs. Do not replace it, and name a page it lacks.")


# --- The columns of the registry database, which other people can change -------------

_SDR: dict[str, Any] = {"report_suite": {"rsid": RSID, "name": "Suite", "currency": "USD"}, "captured_at": "2026-01-02"}
_ROW: dict[str, Any] = {"database_id": "db1", "rsid": RSID, "detail_page_id": "page1", "company": "Acme"}
# Every function that uses the columns, with a call of it.
SCHEMA_USERS: dict[str, Callable[[Any], Any]] = {
    "repair_database": lambda c: notion_database.repair_database(c, database_id="db1", dry_run=False),
    "upsert_row": lambda c: notion_database.upsert_row(c, doc=document(), **_ROW),
    "upsert_row_from_dict": lambda c: notion_database.upsert_row_from_dict(c, payload_dict=_SDR, **_ROW),
}
READS_ONCE = {"upsert_row", "upsert_row_from_dict"}  # a batch reads the columns once, for all of its suites
CHANGES_BY_OTHERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "nothing": lambda _schema: None,
    "a column is added": lambda schema: schema.update(Company=SCHEMA["Company"]),
    "a column is added with a wrong type": lambda schema: schema.update(Company={"type": "number"}),
    "a column is removed": lambda schema: schema.pop("Metrics", None),
}


def two_steps(first: str, change: str, then: str, *, lost: bool, forget: bool) -> tuple[Any, ...]:
    """What `then` returns and leaves in Notion. `forget` clears the cache before it, as in a new process."""
    server = NotionServer(schema=dict(REQUIRED))
    client = _notion._REAL_CLIENT(auth="x", client=httpx.Client(transport=httpx.MockTransport(server)))
    client._max_retries = 0
    clear_data_source_cache()
    server.fail = lambda _n: server.lose_answers if lost else None
    try:
        SCHEMA_USERS[first](client)
    except notion_client.errors.RequestTimeoutError:
        assert lost
    server.fail = None
    CHANGES_BY_OTHERS[change](server.schema)
    if forget:
        clear_data_source_cache()
    try:
        outcome = repr(SCHEMA_USERS[then](client))
    except (notion_database.NotionRegistryError, notion_client.errors.APIResponseError) as exc:
        outcome = repr(exc)
    return outcome, server.schema, server.rows


def test_a_step_never_uses_columns_that_changed_since() -> None:
    """Each function does the same after another one as in a new process, also when the answer to a change was lost."""
    takes = {"client", "database_id"}
    users = {
        name
        for name, function in inspect.getmembers(notion_database, inspect.isfunction)
        if not name.startswith("_") and takes <= set(inspect.signature(function).parameters)
    }
    assert users == set(SCHEMA_USERS), "add the function to SCHEMA_USERS"
    failures, stale = [], set()
    for first, then, change, lost in itertools.product(SCHEMA_USERS, SCHEMA_USERS, CHANGES_BY_OTHERS, (False, True)):
        got, expected = (two_steps(first, change, then, lost=lost, forget=forget) for forget in (False, True))
        if got == expected:
            continue
        if then in READS_ONCE and change != "nothing":
            stale.add(then)
        else:
            failures.append(f"{first}{', answer lost' * lost}, {change}, {then}: {got[0]} instead of {expected[0]}")
    assert stale == READS_ONCE, "this test sees no stale columns, or an entry of READS_ONCE is not needed"
    report(failures, "Read the columns again before a repair, and forget them after an attempt to change them.")


def test_a_watch_cycle_uses_the_columns_of_now(ws: Workspace) -> None:
    """A long run sees that the database was repaired, or lost a column."""
    name = "watch --format notion"

    def row(schema: dict[str, Any], *between: Callable[[], Any]) -> set[str]:
        server, _registry = start(ws, name)
        server.schema = schema
        watch_cycles(ws, *(lambda step=step: step(server) for step in between))
        result = run(ws, name)
        assert result.code == 0, result
        return {key for properties in server.rows.values() for key in properties}

    for before, now in ((REQUIRED, SCHEMA), (SCHEMA, REQUIRED)):

        def change(server: NotionServer, _now: dict[str, Any] = now) -> None:
            server.schema = _now
            fewer = raw_suite()
            del fewer["metrics"][0]
            ws.handle.getMetrics.side_effect = fake_handle([fewer]).getMetrics.side_effect

        ws.handle.getMetrics.side_effect = fake_handle().getMetrics.side_effect
        assert row(before, change) == row(now) != row(before), "clear the cached columns for each publish of --watch"


def many_rows(count: int, text: str) -> dict[str, Any]:
    suite = raw_suite()
    suite["report_suite"]["name"] = text
    for family, rows in suite.items():
        if isinstance(rows, list):
            suite[family] = [{**rows[0], "id": f"{family}{n}", "name": text, "description": text} for n in range(count)]
    return suite


def test_requests_fit_the_limits_at_every_size(ws: Workspace) -> None:
    failures: list[str] = []
    long = {"ASCII": "x" * 3000, "non-ASCII": "日本" * 1500, "short": "x"}
    cases = [(count, label) for count in (0, 99, 100, 101) for label in long] + [(1500, "short"), (1500, "non-ASCII")]
    for count, label in cases:
        suite = many_rows(count, long[label])
        if count == 1500:  # one family is enough to pass every limit
            suite = {k: v if k in ("report_suite", "metrics") else [] for k, v in suite.items()}
        for name, child in fake_handle([suite, raw_suite(RSID_2)])._mock_children.items():
            getattr(ws.handle, name).side_effect = child.side_effect
        server, registry = start(ws, "generate --format notion")
        result = run(ws, "generate --format notion")
        case = f"{count} rows of {label} text"
        if result.code != 0 or server.refused:
            failures.append(f"{case}: exit {result.code}, {server.refused[:2]}")
            continue
        cells = set(server.table_rows(load_registry(registry)[RSID]["current"]))
        wanted = {row["id"] for rows in suite.values() if isinstance(rows, list) for row in rows}
        if not wanted <= cells or len(server.rows) != 1:
            failures.append(f"{case}: {len(wanted - cells)} rows are missing, {len(server.rows)} database rows")
    report(
        failures, "Split requests by blocks, by children and by bytes, and cut each text. See output/notion_blocks.py."
    )


def test_hostile_text_reaches_notion(ws: Workspace) -> None:
    failures: list[str] = []
    for label, text in {**HOSTILE, "not Unicode": SURROGATE}.items():
        suite = many_rows(1, text)
        for name, child in fake_handle([suite])._mock_children.items():
            getattr(ws.handle, name).side_effect = child.side_effect
        server, _registry = start(ws, "generate --format notion")
        for name in ("generate --format notion", "push_to_notion"):
            if name == "push_to_notion":
                saved = ws.root / "saved.json"
                payload = json.loads(Path(ws.files["sdr"]).read_text(encoding="utf-8"))
                payload["report_suite"]["name"] = payload["metrics"][0]["name"] = text
                saved.write_text(json.dumps(payload), encoding="utf-8")
                ws.files["sdr"], original = str(saved), ws.files["sdr"]
            result = run(ws, name)
            if name == "push_to_notion":
                ws.files["sdr"] = original
            failures += [f"[{label}] {name}: {p}" for p in problems(name, result)]
            if result.code != 0 or server.refused or any(not blocks for blocks in server.pages.values()):
                failures.append(f"[{label}] {name}: exit {result.code}, pages {[*map(len, server.pages.values())]}")
            if len(server.rows) != 1:
                failures.append(f"[{label}] {name}: {len(server.rows)} database rows")
    report(failures, "Text from Adobe must not stop a publish half way. Cut and clean it in output/notion_blocks.py.")


def test_a_wrong_file_or_dotenv_is_a_typed_exit(ws: Workspace) -> None:
    """--push-to-notion reads a file from the user, and every action reads `.env`."""
    failures: list[str] = []
    good = json.loads(Path(ws.files["sdr"]).read_text(encoding="utf-8"))
    snapshot = json.loads(Path(ws.files["snap_new"]).read_text(encoding="utf-8"))
    wrong: list[Any] = [None, 1, "x", [], [1], ["x"], {}, {"x": 1}, [{}], [None]]
    contents = [b"\xff\xfe\x00", b"", b"{", *(json.dumps(w).encode() for w in wrong)]
    for payload in (good, snapshot):
        contents += [json.dumps({**payload, key: w}).encode() for key in payload for w in wrong]
    for key in snapshot["components"]:
        contents += [json.dumps({**snapshot, "components": {**snapshot["components"], key: w}}).encode() for w in wrong]
    saved = ws.root / "saved.json"
    ws.files["sdr"], original = str(saved), ws.files["sdr"]
    server, _ = start(ws, "push_to_notion")
    for content in contents:
        saved.write_bytes(content)
        result = run(ws, "push_to_notion")
        what = content if len(content) < 40 else _difference(json.loads(content), good, snapshot)
        failures += [f"--push-to-notion of {what}: {p}" for p in problems("push_to_notion", result)]
        if result.code != 0 and "\nerror: " not in "\n" + result.err:
            failures.append(f"--push-to-notion of {what}: exit {result.code} with no error line")
    assert server.pages
    values = {name: os.environ[name] for name in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID")}
    for name in values:
        ws.monkeypatch.delenv(name)
    ws.files["sdr"] = original
    (ws.root / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    for name in NOTION_RUNS:
        server, _ = start(ws, name)
        if run(ws, name).code != 0 or not server.calls:
            failures.append(f"{name} does not use the .env file in the working folder")
        if set(values) & set(os.environ):
            failures.append(f"{name} loads the .env file into the environment")
            for variable in values:
                ws.monkeypatch.delenv(variable)
    for name in NOTION_RUNS:
        for content in (None, b"\xff\xfe\x00", b"NOTION_TOKEN", b"NOTION_TOKEN=\n"):
            (ws.root / ".env").unlink(missing_ok=True)
            if content is not None:
                (ws.root / ".env").write_bytes(content)
            start(ws, name)
            result = run(ws, name)
            failures += [f"{name}, .env of {content!r}: {p}" for p in problems(name, result)]
            if result.code == 0 or "NOTION_TOKEN" not in result.err:
                failures.append(f"{name}, .env of {content!r}: exit {result.code}, and the token is not named")
    report(failures, "A file that the user can break ends in an error line and a typed exit.")


def _difference(payload: dict[str, Any], *originals: dict[str, Any]) -> str:
    original = next(o for o in originals if o.keys() == payload.keys())
    if original.get("components") != payload.get("components") and isinstance(payload["components"], dict):
        original, payload = original["components"], payload["components"]
    return next((f"{k}={v!r}" for k, v in payload.items() if v != original.get(k)), "the original")


# --- the stand-in can fail ---------------------------------------------------------


def test_the_stand_in_refuses_each_limit_and_knows_each_error() -> None:
    def row(text: str = "x", cells: int = 1) -> dict[str, Any]:
        return {"type": "table_row", "table_row": {"cells": [[{"text": {"content": text}}]] * cells}}

    def table(*rows: Any) -> dict[str, Any]:
        return {"type": "table", "table": {"table_width": 1, "children": list(rows)}}

    assert broken_limit({"children": [table(row())]}, 10) is None
    for children, size in [
        ([table(row())], _notion.MAX_PAYLOAD + 1),
        ([table(row())] * 101, 10),
        ([table(*[row()] * 101)], 10),
        ([table(*[row()] * 60)] * 20, 10),
        ([table(row("x" * 2001))], 10),
        ([table()], 10),
        ([table(row(cells=2))], 10),
    ]:
        assert broken_limit({"children": children}, size)
    raised: set[type] = set()
    for fault in FAULTS.values():
        server = NotionServer(fail=lambda _n, fault=fault: fault)
        client = _notion._REAL_CLIENT(auth="x", client=httpx.Client(transport=httpx.MockTransport(server)))
        client._max_retries = 0
        with pytest.raises(Exception) as caught:
            client.pages.retrieve("p")
        raised.add(type(caught.value))
    assert raised >= _notion.client_errors(), (
        f"No fault gives {_notion.client_errors() - raised}, a new error of notion_client. Add one to faults()."
    )
