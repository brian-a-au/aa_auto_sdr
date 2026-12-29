"""Laws for a history of captures.

A history is a generated series of captures: healthy, with one family that
failed or came without its details, filtered (`--metrics-only`), or not fetched at all. New
components appear at any step. Whatever the series, each reader of the history
must report every change, and must not report it again and again."""

from __future__ import annotations

import dataclasses
import itertools
import os
import random
from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aa_auto_sdr.cli.commands.watch import _SnapshotStoreAdapter
from aa_auto_sdr.core.exceptions import ApiError
from aa_auto_sdr.pipeline import watch
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES, FetchOutcomeMeta, SdrDocument
from aa_auto_sdr.snapshot.comparator import compare
from aa_auto_sdr.snapshot.models import DiffReport
from aa_auto_sdr.snapshot.resolver import resolve_covering_pair, resolve_snapshot
from aa_auto_sdr.snapshot.retention import RetentionPolicy, select_for_deletion
from aa_auto_sdr.snapshot.store import load_snapshot, save_snapshot
from aa_auto_sdr.snapshot.trending import WindowSpec, compute_trending
from tests.contracts._harness import RSID
from tests.contracts.test_diff_laws import START, document, family_models, row

KINDS = ("healthy", "healthy", "degraded", "degraded", "partial", "filtered", "error")
IMPAIRED = "segments"  # the family that fails in a degraded or partial capture
FILTERED = "metrics"  # the only family of a filtered capture
CHANGES = ((), (), ("metrics",), ("segments",), ("metrics", "metrics"), ("segments", "metrics"), ("setting",))
THRESHOLDS = (0, 1, 2, 3)
# Files that a person put into the snapshot folder. None of the names is a time.
UNDATED = ("zz-by-hand.json", "2026-99-99T00-00-00+00-00.json")


@dataclasses.dataclass(frozen=True)
class Step:
    kind: str
    new: tuple[str, ...]  # one name for each family that gets a new component here


def histories(number: int = 60, length: int = 11) -> list[tuple[Step, ...]]:
    """The same random histories on every run. The first and the last capture are healthy."""
    rng = random.Random(11)  # noqa: S311 - fixed test data
    first, last = Step("healthy", ()), Step("healthy", ("metrics", "segments"))
    made = [
        (first, *(Step(rng.choice(KINDS), rng.choice(CHANGES)) for _ in range(length)), last) for _ in range(number)
    ]
    pairs = {(a.kind, b.kind) for steps in made for a, b in itertools.pairwise(steps)}
    assert len(pairs) == len(set(KINDS)) ** 2, "some kind of capture never follows some other"
    return made


def components(steps: tuple[Step, ...], after: int, until: int) -> list[str]:
    """The ids that appeared in the steps after `after`, up to and including `until`."""
    return [
        f"{family}/{n}.{i}"
        for n, step in enumerate(steps[: until + 1])
        for i, family in enumerate(step.new)
        if n > after and family != "setting"
    ]


def capture(steps: tuple[Step, ...], n: int) -> SdrDocument:
    kind = steps[n].kind
    rows: dict[str, list[Any]] = {family: [] for family in COMPONENT_FAMILIES}
    for ident in ["segments/a", "metrics/a", *components(steps, 0, n)]:
        family = ident.partition("/")[0]
        rows[family].append(row(family_models()[family], ident))
    more: dict[str, Any] = {}
    if kind in ("degraded", "partial"):
        level = "minimal" if kind == "partial" else None
        more["fetch_status"] = {IMPAIRED: FetchOutcomeMeta(status=kind, expansion_level=level)}  # type: ignore[arg-type]
        partial = [dataclasses.replace(r, definition={}, tags=[]) for r in rows[IMPAIRED]]
        rows[IMPAIRED] = partial if kind == "partial" else []
    if kind == "filtered":
        rows = {family: rows[family] if family == FILTERED else [] for family in COMPONENT_FAMILIES}
        more["collected_components"] = (FILTERED,)
    doc = document(rows, step=n, **more)
    settings = sum("setting" in step.new for step in steps[: n + 1])
    return dataclasses.replace(doc, report_suite=dataclasses.replace(doc.report_suite, currency=f"C{settings}"))


def reported(report: DiffReport) -> list[str]:
    return [item.id for c in report.components if not c.suppressed for item in (*c.added, *c.removed, *c.modified)]


@dataclasses.dataclass
class Event:
    step: int
    name: str
    ids: list[str]
    settings: int


def run_watch(
    steps: tuple[Step, ...],
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    threshold: int,
    after_step: Callable[[int], None] = lambda _n: None,
    publish: Callable[[Path], None] | None = None,
) -> list[Event]:
    """The real loop over the real snapshot folder. A filtered capture is written by another process."""
    events: list[Event] = []
    reports: list[DiffReport] = []
    at = -1

    def begin_cycle() -> None:
        nonlocal at
        if at >= 0:
            after_step(at)
        at += 1
        while steps[at].kind == "filtered":
            save_snapshot(capture(steps, at), snapshot_dir=folder)
            after_step(at)
            at += 1

    def fetch(_rsid: str) -> SdrDocument:
        if steps[at].kind == "error":
            raise ApiError("no")
        return capture(steps, at)

    def record(*args: Any, **kwargs: Any) -> DiffReport:
        reports.append(compare(*args, **kwargs))
        return reports[-1]

    def emit(payload: dict[str, Any]) -> None:
        last = reports[-1] if payload["event"] == "change" else None
        events.append(Event(at, payload["event"], reported(last) if last else [], last.settings_changes if last else 0))

    monkeypatch.setattr(watch, "compare", record)
    context = watch.WatchContext(
        fetcher=SimpleNamespace(begin_cycle=begin_cycle, fetch_snapshot=fetch),  # type: ignore[arg-type]
        snapshot_store=_SnapshotStoreAdapter(folder),
        clock=SimpleNamespace(utcnow=lambda: START),
        sleeper=SimpleNamespace(sleep=lambda _s: None),
        emitter=SimpleNamespace(emit=emit),
        notion_publisher=SimpleNamespace(publish=lambda *, snapshot_path, **_kw: publish(snapshot_path))  # type: ignore[arg-type]
        if publish
        else None,
    )
    watch.run_watch_loop(
        ctx=context,
        rsids=[RSID],
        interval=timedelta(0),
        threshold=threshold,
        stop=watch.StopToken(),
        max_cycles=sum(step.kind != "filtered" for step in steps),
    )
    after_step(at)
    return events


def watch_problems(steps: tuple[Step, ...], events: list[Event], threshold: int) -> list[str]:
    """What the events do wrong for this history."""
    problems = []
    seen: Counter[str] = Counter()
    seen_healthy: Counter[str] = Counter()
    for n, step in enumerate(steps):
        for event in (e for e in events if e.step == n):
            if (event.name == "error") != (step.kind == "error"):
                problems.append(f"step {n}: event {event.name} for a capture of kind {step.kind}")
            if event.name == "change" and len(event.ids) < threshold and not event.settings:
                problems.append(f"step {n}: an event with fewer changes than the threshold")
            (seen_healthy if step.kind == "healthy" else seen).update(event.ids)
        if step.kind == "healthy":
            lost = [i for i in components(steps, 0, n) if i not in seen and i not in seen_healthy]
            if len(lost) >= max(threshold, 1):
                problems.append(f"step {n}: {lost} never reported")
    # The first healthy capture after a degraded one may repeat what the degraded one reported.
    for name, counts in (("healthy", seen_healthy), ("degraded", seen)):
        again = [i for i, count in counts.items() if count > 1]
        if again:
            problems.append(f"{again} reported again by {name} captures")
    return problems


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "fsync", lambda _fd: None)


def put_undated(folder: Path) -> None:
    """Add old captures under names that are no time. No reader may take one for the newest."""
    target = save_snapshot(document(step=-1000), snapshot_dir=folder)
    for name in UNDATED:
        target.with_name(name).write_bytes(target.read_bytes())
    target.unlink()


@pytest.mark.usefixtures("quick")
def test_every_change_is_reported_once_by_every_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--watch at each threshold, --compare-with-prev after each capture, and --trending-window at the end."""
    problems = []
    for number, steps in enumerate(histories()):
        folder, threshold = tmp_path / str(number), THRESHOLDS[number % len(THRESHOLDS)]
        found: list[str] = []
        put_undated(folder)

        def compare_with_prev(n: int, _case: Any = (steps, folder, found)) -> None:
            steps, folder, found = _case
            before = [i for i in range(n) if steps[i].kind == "healthy"]
            if steps[n].kind != "healthy" or not before:
                return
            pair = resolve_covering_pair(RSID, snapshot_dir=folder)
            ids, expected = reported(compare(pair.baseline, pair.target)), components(steps, before[-1], n)
            if sorted(ids) != sorted(expected):
                found.append(f"--compare-with-prev at step {n}: {ids} instead of {expected}")

        events = run_watch(steps, folder, monkeypatch, threshold=threshold, after_step=compare_with_prev)
        found += [f"--watch-threshold {threshold}, {p}" for p in watch_problems(steps, events, threshold)]

        window = WindowSpec("1w", START - timedelta(days=1), START + timedelta(days=7))
        drift = compute_trending(snapshot_dir=folder, rsid=RSID, window=window).drift
        assert drift is not None
        made = Counter(i.partition("/")[0] for i in components(steps, 0, len(steps)))
        if Counter(drift.churn_by_component_type) != made or drift.total_changes != made.total():
            found.append(f"--trending-window: {drift.churn_by_component_type} instead of {dict(made)}")

        captured = [document(step=n).captured_at.isoformat() for n, s in enumerate(steps) if s.kind != "error"]
        tokens = {"latest": captured[-1], "previous": captured[-2]}
        found += [
            f"{RSID}@{token} is not the capture of {time}"
            for token, time in tokens.items()
            if resolve_snapshot(f"{RSID}@{token}", profile_snapshot_dir=folder, repo_root=None)["captured_at"] != time
        ]
        if found:
            problems.append("\n   ".join([" ".join(f"{s.kind}{list(s.new)}" for s in steps), *found]))
    assert not problems, "a reader of the history loses or repeats a change:\n" + "\n".join(problems[:5])


@pytest.mark.usefixtures("quick")
def test_a_failed_publish_is_made_good(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Once --push-to-notion works again, the page shows every change that --watch has reported."""
    rng = random.Random(5)  # noqa: S311 - fixed test data
    for number, steps in enumerate(histories()[:16]):
        broken = [rng.random() < 0.5 for _ in steps]
        done: list[tuple[int, set[str]]] = []
        tries: list[int] = []

        def publish(path: Path, _case: Any = (broken, done, tries)) -> None:
            broken, done, tries = _case
            tries.append(0)
            if broken[len(tries) % len(broken)]:
                raise ApiError("no")
            rows = load_snapshot(path)["components"]
            done.append((len(tries), {r["id"] for family in COMPONENT_FAMILIES for r in rows[family]}))

        threshold = THRESHOLDS[number % len(THRESHOLDS)]
        shown: dict[int, int] = {}

        def after_step(n: int, _case: Any = (shown, done, tries)) -> None:
            shown, done, tries = _case
            shown[n] = len(done) if done and done[-1][0] == len(tries) else -1

        events = run_watch(
            steps, tmp_path / str(number), monkeypatch, threshold=threshold, after_step=after_step, publish=publish
        )
        assert done, "nothing was published"
        reported_so_far: set[str] = set()
        for n, step in enumerate(steps):
            reported_so_far |= {i for e in events if e.step == n and step.kind == "healthy" for i in e.ids}
            if step.kind == "healthy" and shown[n] > 0:
                missing = reported_so_far - done[shown[n] - 1][1]
                assert not missing, f"step {n} of {steps}: {missing} reported, not on the page, and no retry is due"


def test_the_watch_check_reports_a_planted_fault() -> None:
    steps = (Step("healthy", ()), Step("healthy", ("metrics",)), Step("healthy", ()))
    good = [Event(0, "baseline", [], 0), Event(1, "change", ["metrics/1.0"], 0)]
    assert watch_problems(steps, good, 1) == []
    assert len(watch_problems(steps, good[:1], 1)) == 2  # lost at step 1, and still at step 2
    assert watch_problems(steps, good[:1], 2) == []
    assert len(watch_problems(steps, [*good, Event(2, "change", ["metrics/1.0"], 0)], 1)) == 1
    assert len(watch_problems(steps, good, 2)) == 1


# A policy for each field of `RetentionPolicy`.
POLICIES: dict[str, Any] = {"keep_last": 2, "keep_since": timedelta(hours=3)}


def test_a_file_without_a_time_name_is_never_deleted_or_counted(tmp_path: Path) -> None:
    fields = {f.name for f in dataclasses.fields(RetentionPolicy)}
    assert fields == set(POLICIES), "add the new retention field to POLICIES"
    for name, value in POLICIES.items():
        policy = RetentionPolicy(**{**dict.fromkeys(fields), name: value})
        left = []
        for undated in (False, True):
            folder = tmp_path / f"{name}{undated}"
            if undated:
                put_undated(folder)
            for step in range(6):
                save_snapshot(document(step=step), snapshot_dir=folder)
            files = list((folder / RSID).iterdir())
            gone = select_for_deletion(files, policy, now=START + timedelta(hours=6))
            left.append({path.name for path in files if path not in gone})
        assert left[1] == left[0] | set(UNDATED), f"{name}: a file without a time name changes what is deleted"
        assert 0 < len(left[0]) < 6
