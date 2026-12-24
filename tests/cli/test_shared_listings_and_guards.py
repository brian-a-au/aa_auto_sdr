"""Commands that cover several report suites reuse the listings they already
loaded, and one bad suite or an unusable flag gives a clean result."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.cli.commands import generate, inventory, stats
from aa_auto_sdr.cli.main import run
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.pipeline.batch import run_batch


class FakeHandle:
    """An offline SDK handle that counts its listing calls."""

    def __init__(self, suites: dict[str, str], *, vanished: str | None = None, bad_metric: str | None = None) -> None:
        self.suites = suites
        self.vanished = vanished
        self.bad_metric = bad_metric
        self.full_listings = 0
        self.single_lookups: list[str] = []
        self.vrs_listings = 0

    def getReportSuites(self, rsid_list: str | None = None, **_: Any) -> list[dict]:
        if rsid_list is None:
            self.full_listings += 1
            return [{"rsid": r, "name": n} for r, n in self.suites.items()]
        self.single_lookups.append(rsid_list)
        if rsid_list == self.vanished:
            return []
        return [{"rsid": rsid_list, "name": self.suites[rsid_list]}]

    def getVirtualReportSuites(self, **_: Any) -> list[dict]:
        self.vrs_listings += 1
        return [{"id": f"vrs_{r}", "name": r, "parentRsid": r} for r in self.suites]

    def getMetrics(self, rsid: str, **_: Any) -> list[dict]:
        return [{"id": "metrics/m1", "name": "bad \ud800 name" if rsid == self.bad_metric else "M"}]

    def getDimensions(self, *_: Any, **__: Any) -> list[dict]:
        return []

    getSegments = getCalculatedMetrics = getClassificationDatasets = getDimensions


def _client(handle: FakeHandle) -> AaClient:
    return AaClient(handle=handle, company_id="co", retry_policy=RetryPolicy(max_retries=0))


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch):
    def use(module, handle: FakeHandle) -> None:
        monkeypatch.setattr(module.credentials, "resolve", lambda **_: object())
        monkeypatch.setattr(module.AaClient, "from_credentials", lambda *_, **__: _client(handle))

    return use


def _rows(command, capsys) -> list[dict]:
    payload = json.loads(capsys.readouterr().out)
    return payload if command is stats else payload["per_rsid"]


@pytest.mark.parametrize("command", [stats, inventory], ids=["stats", "inventory"])
@pytest.mark.parametrize("rsids", [["a", "b"], []], ids=["named", "every-suite"])
def test_counts_use_the_listing_already_loaded(command, rsids, signed_in, capsys) -> None:
    handle = FakeHandle({"a": "Shop A", "b": "Shop B"})
    signed_in(command, handle)
    assert command.run(rsids=rsids, profile=None, format_name="json") == 0
    assert [(r["rsid"], r["name"]) for r in _rows(command, capsys)] == [("a", "Shop A"), ("b", "Shop B")]
    assert (handle.full_listings, handle.single_lookups) == (1, [])


@pytest.mark.parametrize("command", [stats, inventory], ids=["stats", "inventory"])
def test_a_suite_that_cannot_be_found_is_a_clean_error(command, signed_in, monkeypatch, capsys) -> None:
    signed_in(command, FakeHandle({"a": "Shop A"}, vanished="a"))

    def no_listing(_client) -> list:
        raise RuntimeError("listing failed")

    monkeypatch.setattr(command.fetch, "fetch_report_suites_raw", no_listing)
    monkeypatch.setattr(command.fetch, "resolve_rsid", lambda _c, ident, **_: ([ident], False))
    assert command.run(rsids=["a"], profile=None, format_name="json") == ExitCode.NOT_FOUND.value
    assert "error: Report suite 'a' not found" in capsys.readouterr().err


@pytest.mark.parametrize("pipe", [False, True], ids=["files", "pipe"])
def test_generate_for_one_name_with_many_matches_loads_vrs_once(pipe, signed_in, tmp_path: Path, capsys) -> None:
    handle = FakeHandle({"a": "Shop", "b": "shop"})
    signed_in(generate, handle)
    rc = generate.run(rsid="shop", output_dir=Path("-") if pipe else tmp_path, format_name="json", profile=None)
    assert rc == 0
    assert handle.vrs_listings == 1


def test_watch_loads_vrs_once_per_cycle(tmp_path: Path) -> None:
    from aa_auto_sdr.cli.commands.watch import _BuildSdrFetcher, _SnapshotStoreAdapter
    from aa_auto_sdr.pipeline.watch import StopToken, WatchContext, run_watch_loop

    handle = FakeHandle({"a": "Shop A", "b": "Shop B"})
    now = [datetime(2026, 12, 1, tzinfo=UTC)]
    events: list[dict] = []
    ctx = WatchContext(
        fetcher=_BuildSdrFetcher(client=_client(handle), tool_version="0"),
        snapshot_store=_SnapshotStoreAdapter(tmp_path),
        clock=SimpleNamespace(utcnow=lambda: now[0]),
        sleeper=SimpleNamespace(sleep=lambda s: now.__setitem__(0, now[0] + timedelta(seconds=s))),
        emitter=SimpleNamespace(emit=events.append),
    )
    run_watch_loop(
        ctx=ctx, rsids=["a", "b"], interval=timedelta(seconds=1), threshold=0, stop=StopToken(), max_cycles=3
    )
    assert [e["event"] for e in events] == ["baseline"] * 2 + ["change"] * 4
    # A fresh listing for each cycle, shared by the suites in it.
    assert handle.vrs_listings == 3


@pytest.mark.parametrize("workers", [1, 2])
def test_batch_continues_when_one_suite_cannot_be_written(workers: int, tmp_path: Path) -> None:
    handle = FakeHandle({"a": "A", "b": "B", "c": "C"}, bad_metric="b")
    result = run_batch(
        client=_client(handle),
        rsids=["a", "b", "c"],
        formats=["markdown"],
        output_dir=tmp_path,
        captured_at=datetime(2026, 12, 1, tzinfo=UTC),
        tool_version="0",
        workers=workers,
    )
    assert sorted(r.rsid for r in result.successes) == ["a", "c"]
    assert [(f.rsid, f.error_type) for f in result.failures] == [("b", "OutputError")]


def test_batch_continues_when_one_snapshot_cannot_be_written(tmp_path: Path) -> None:
    handle = FakeHandle({"a": "A", "b": "B"}, bad_metric="a")
    result = run_batch(
        client=_client(handle),
        rsids=["a", "b"],
        formats=[],
        output_dir=tmp_path / "out",
        snapshot_dir=tmp_path / "snaps",
        captured_at=datetime(2026, 12, 1, tzinfo=UTC),
        tool_version="0",
    )
    assert [r.rsid for r in result.successes] == ["b"]
    assert [(f.rsid, f.error_type) for f in result.failures] == [("a", "OutputError")]


@pytest.mark.parametrize(
    "action",
    [
        ["RS1", "--compare-with-prev"],
        ["RS1", "--trending-window", "30d"],
        ["--interactive"],
        ["--list-snapshots"],
        ["--prune-snapshots", "--keep-last", "1"],
    ],
    ids=lambda a: a[-1] if a[0] == "RS1" else a[0],
)
def test_quality_gate_is_rejected_where_no_audit_runs(action, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    rc = run([*action, "--snapshot-dir", str(tmp_path), "--fail-on-quality", "HIGH"])
    assert rc == ExitCode.USAGE.value
    assert "--fail-on-quality" in capsys.readouterr().err


def test_compare_with_prev_prints_console_format_in_agent_mode(tmp_path: Path, monkeypatch, capsys) -> None:
    """The same command with --diff works: only JSON inherits `--output -`."""
    monkeypatch.chdir(tmp_path)
    store = tmp_path / "RS1"
    store.mkdir()
    families = ("dimensions", "metrics", "segments", "calculated_metrics", "virtual_report_suites", "classifications")
    for day in ("01", "02"):
        envelope = {
            "schema": "aa-sdr-snapshot/v4",
            "rsid": "RS1",
            "captured_at": f"2026-12-{day}T00:00:00+00:00",
            "tool_version": "0",
            "degraded_components": [],
            "partial_components": {},
            "quality": None,
            "components": {"report_suite": {"rsid": "RS1", "name": "One"}, **{f: [] for f in families}},
        }
        (store / f"2026-12-{day}T00-00-00+00-00.json").write_text(json.dumps(envelope))
    rc = run(["RS1", "--compare-with-prev", "--agent-mode", "--format", "console", "--snapshot-dir", str(tmp_path)])
    assert rc == 0
    assert "RS1" in capsys.readouterr().out


def test_config_exit_code_text_does_not_name_a_working_command() -> None:
    from aa_auto_sdr.core.exit_codes import EXPLANATIONS

    assert "`--auto-snapshot` used without `--profile`" not in EXPLANATIONS[ExitCode.CONFIG]
