"""Laws that hold for a diff of any two snapshots.

The documents are generated from the component dataclasses, so a new family or
a new field is covered at once. Each generated pair comes with the list of the
changes that were made, and every place that counts changes must agree with it."""

from __future__ import annotations

import copy
import dataclasses
import inspect
import json
import random
import re
import typing
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aa_auto_sdr.api import models
from aa_auto_sdr.cli.commands.diff import render_report, report_exit_code
from aa_auto_sdr.output.trending_renderers.console import render_console as trending_console
from aa_auto_sdr.output.trending_renderers.markdown import render_markdown as trending_markdown
from aa_auto_sdr.pipeline.watch import _diff_summary, _total_changes
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES, FetchOutcomeMeta, SdrDocument
from aa_auto_sdr.sdr.rebuild import document_from_payload
from aa_auto_sdr.snapshot import comparator, schema
from aa_auto_sdr.snapshot.comparator import compare
from aa_auto_sdr.snapshot.diff_coverage import LIMITATION_LEGACY_CAPTURE_FIELDS, diff_coverage
from aa_auto_sdr.snapshot.git import generate_commit_message
from aa_auto_sdr.snapshot.models import DiffReport
from aa_auto_sdr.snapshot.store import load_snapshot, save_snapshot
from aa_auto_sdr.snapshot.trending import WindowSpec, compute_trending
from tests.contracts._harness import RSID, Workspace

START = datetime(2026, 1, 1, tzinfo=UTC)
TEXT_FORMATS = ("console", "markdown", "pr-comment")


# --- Documents made from the dataclasses ------------------------------------


def family_models() -> dict[str, type]:
    """The row dataclass of each family, read from the fields of `SdrDocument`."""
    hints = typing.get_type_hints(SdrDocument)
    return {family: typing.get_args(hints[family])[0] for family in COMPONENT_FAMILIES}


def value_for(hint: Any, n: int) -> Any:
    """A value of the annotated type. Two numbers next to each other give two different values."""
    options = (
        [h for h in typing.get_args(hint) if h is not type(None)] if type(None) in typing.get_args(hint) else [hint]
    )
    kind = typing.get_origin(options[0]) or options[0]
    if kind is bool:
        return n % 2 == 0
    values = {str: f"text {n}", int: n, float: n / 2, list: [f"item {n}"], dict: {"func": f"value {n}"}}
    assert kind in values, f"value_for has no sample for the type {hint}: add one"
    return values[kind]


def row(model: type, ident: str, n: int = 0) -> Any:
    hints = typing.get_type_hints(model)
    values = {f.name: value_for(hints[f.name], n) for f in dataclasses.fields(model)}
    return model(**{**values, "id": ident})


def changed(item: Any, field: str) -> Any:
    hint = typing.get_type_hints(type(item))[field]
    new = next(v for n in range(1, 4) if (v := value_for(hint, n)) != getattr(item, field))
    return dataclasses.replace(item, **{field: new})


def document(families: dict[str, list[Any]] | None = None, *, step: int = 0, **more: Any) -> SdrDocument:
    """A full healthy capture `step` hours after START, with two rows for each family not given."""
    hints = typing.get_type_hints(models.ReportSuite)
    suite = {f.name: value_for(hints[f.name], 0) for f in dataclasses.fields(models.ReportSuite)}
    rows = {family: [row(model, f"{family}/{n}") for n in (1, 2)] for family, model in family_models().items()}
    return dataclasses.replace(
        SdrDocument(
            report_suite=models.ReportSuite(**{**suite, "rsid": RSID}),
            captured_at=START + timedelta(hours=step),
            tool_version="99.0.0",
            collected_components=COMPONENT_FAMILIES,
            **{**rows, **(families or {})},
        ),
        **more,
    )


def envelope(doc: SdrDocument, tool_version: str = "99.0.0") -> dict[str, Any]:
    """The snapshot as a reader gets it: through JSON and through the check of the schema."""
    env = json.loads(json.dumps(schema.document_to_envelope(doc)))
    return schema.validate_envelope({**env, "tool_version": tool_version})


def total(report: DiffReport) -> int:
    return sum(len(c.added) + len(c.removed) + len(c.modified) for c in report.components)


def field_cases() -> list[tuple[str, str]]:
    """(family, field) for each field a diff can compare. `id` pairs the rows and `rsid` names the suite."""
    cases = [(fam, f.name) for fam, model in family_models().items() for f in dataclasses.fields(model)]
    assert len(cases) > 40
    return [(fam, name) for fam, name in cases if name not in ("id", "rsid")]


# --- The laws ----------------------------------------------------------------


def test_a_saved_snapshot_equals_its_document(tmp_path: Path) -> None:
    """Save, load and compare gives no change, also when the rows come in another order."""
    doc = document()
    saved = load_snapshot(save_snapshot(doc, snapshot_dir=tmp_path))
    assert saved == envelope(doc)
    backwards = copy.deepcopy(saved)
    for family in COMPONENT_FAMILIES:
        backwards["components"][family].reverse()
    for other in (saved, backwards):
        report = compare(saved, other, extended_fields=True)
        assert (total(report), report.settings_changes) == (0, 0)
        assert {c.component_type for c in report.components} == set(COMPONENT_FAMILIES)
        assert all(c.unchanged_count == 2 and not c.suppressed for c in report.components)


def test_a_changed_field_is_reported_exactly_when_coverage_lists_it() -> None:
    """For each field, set of options and age of the capture: `coverage` lists the field when a change
    of it is reported, and names a limitation when a family that has the field is left out."""
    problems = []
    for tool_version in ("99.0.0", "1.21.0"):
        before = envelope(document(), tool_version=tool_version)
        for field in sorted({name for _family, name in field_cases()}):
            only = {"extended_fields": True, "ignore_fields": frozenset({field})}
            for options in ({}, {"extended_fields": True}, only):
                owners, reported = [family for family, name in field_cases() if name == field], []
                for family in owners:
                    model = family_models()[family]
                    rows = [row(model, f"{family}/1"), changed(row(model, f"{family}/2"), field)]
                    report = compare(before, envelope(document({family: rows})), **options)
                    deltas = [
                        (c.component_type, item.id, d.field.split(".")[0])
                        for c in report.components
                        for item in c.modified
                        for d in item.deltas
                    ]
                    if deltas:
                        reported.append(family)
                        assert deltas == [(family, f"{family}/2", field)]
                coverage = diff_coverage(report, **options)
                listed = field in coverage["compare_fields"]
                ignored = field in coverage["ignored_fields"]
                left_out = not ignored and reported != owners
                limited = LIMITATION_LEGACY_CAPTURE_FIELDS in coverage["limitations"]
                if listed != bool(reported) or (ignored and reported) or (left_out and not limited):
                    where = f"{field}, {options}, capture by {tool_version}"
                    problems.append(f"{where}: listed={listed} ignored={ignored} limited={limited} reported={reported}")
    assert not problems, "the diff and its coverage block disagree:\n" + "\n".join(problems)


def test_a_changed_setting_is_reported_exactly_when_coverage_lists_it() -> None:
    names = [f.name for f in dataclasses.fields(models.ReportSuite) if f.name != "rsid"]
    assert names
    for name in names:
        doc = document()
        new = envelope(dataclasses.replace(doc, report_suite=changed(doc.report_suite, name)))
        for ignored in (frozenset(), frozenset({name})):
            report = compare(envelope(doc), new, ignore_fields=ignored)
            listed = name in diff_coverage(report, ignore_fields=ignored)["settings_fields"]
            assert listed is not bool(ignored)
            assert [d.field for d in report.report_suite_deltas] == ([name] if listed else [])
            assert (report.settings_changes, total(report)) == (int(listed), 0), "a setting is no component change"


def deep(hint: Any, names: list[str]) -> Any:
    """For a field that holds JSON: objects in objects and lists, with every field name as a key at each depth."""
    kind = typing.get_origin(hint) or hint
    if kind not in (dict, list):
        return value_for(hint, 1)
    inner = {name: f"text of {name}" for name in names}
    tree = {**inner, "flag": True, "number": 0, "inner": {**inner, "inner": inner, "items": [inner, "text", ["text"]]}}
    return tree if kind is dict else [tree]


def leaves(node: Any, at: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else None
    if items is None:
        yield at
    for key, value in items or ():
        yield from leaves(value, (*at, key))


def test_a_change_of_any_single_value_is_reported() -> None:
    """At any depth, and with the path of the value. Only a key in the set of ignored fields hides what is below it."""
    names = sorted({"rsid", *(name for _family, name in field_cases()), "id"})
    rows = {}
    for family, model in family_models().items():
        hints = typing.get_type_hints(model)
        rows[family] = [model(**{**{f: deep(hints[f], names) for f in hints}, "id": f"{family}/1"})]
    text = json.dumps(envelope(document(rows)))
    before = json.loads(text)
    checked, problems = 0, []
    for ignored in (frozenset(), comparator._EXTENDED_FIELDS_DEFAULT_IGNORE, frozenset({"id", "definition"})):
        options = {"extended_fields": True, "ignore_fields": ignored}
        same = compare(before, json.loads(text), **options)
        assert (total(same), same.settings_changes) == (0, 0)
        for family, *path in leaves(before["components"], ()):
            after = json.loads(text)
            parent = after["components"][family]
            for key in path[:-1]:
                parent = parent[key]
            old = parent[path[-1]]
            parent[path[-1]] = (
                f"{old} changed" if isinstance(old, str) else not old if old in (True, False) else old + 1
            )
            report = compare(before, after, **options)
            found = [d.field for d in report.report_suite_deltas]
            found += [d.field for c in report.components for item in c.modified for d in item.deltas]
            fields = path if family == "report_suite" else path[1:]
            if fields == ["id"]:  # the row of another component
                found, wanted = [i.id for c in report.components for i in (*c.removed, *c.added)], [old, parent["id"]]
            else:
                # A list is one value: the diff shows all of it.
                depth = next((n for n, key in enumerate(fields) if isinstance(key, int)), len(fields))
                hidden = ignored & set(fields[:depth]) or fields == ["rsid"]  # the snapshot itself names the suite
                wanted = [] if hidden else [".".join(fields[:depth])]
            checked += bool(wanted)
            if found != wanted:
                problems.append(f"{family} {path}, ignoring {sorted(ignored)}: reported {found}, not {wanted}")
    assert checked > 1000
    assert not problems, f"{len(problems)} changes are lost or misplaced:\n" + "\n".join(problems[:10])


def test_a_new_order_is_a_change_except_where_order_has_no_meaning() -> None:
    """Adobe sends some lists in another order on each call. The clauses of a definition do have an order."""
    lists = {"plain": ["b", "a"], "nested": {"rows": [{"keys": ["d", "c"]}, {"keys": ["e"]}]}}
    checked, problems = {True: 0, False: 0}, []
    for family, model in family_models().items():
        hints = typing.get_type_hints(model)
        kinds = {f: typing.get_origin(hint) or hint for f, hint in hints.items()}
        values: dict[str, Any] = {f: ["b", "a"] for f, kind in kinds.items() if kind is list}
        values |= {f: lists for f, kind in kinds.items() if kind is dict}
        if "extra" in values:  # fields that the model does not name, as Adobe sent them
            values["extra"] = {**lists, "compatibility": lists}
        item = dataclasses.replace(row(model, f"{family}/1"), **values)
        before = envelope(document({family: [item]}))
        found = {path[:-1] for path in leaves(before["components"][family][0], ()) if isinstance(path[-1], int)}
        found |= {path[: path.index("rows") + 1] for path in found if "rows" in path}
        for path in found:
            after = copy.deepcopy(before)
            target = after["components"][family][0]
            for key in path:
                target = target[key]
            if len(target) < 2:
                continue
            target.reverse()
            free = bool({"tags", "categories", "compatibility"} & set(path))
            checked[free] += 1
            if (total(compare(before, after, extended_fields=True)) == 0) != free:
                problems.append(f"{family} {path}: a new order must {'not ' if free else ''}be a change")
    assert min(checked.values()) >= 10, checked
    assert not problems, "\n".join(sorted(problems))


@dataclasses.dataclass
class Pair:
    """Two captures, and what was changed between them: {family: {"added": ids, ...}}."""

    old: SdrDocument
    new: SdrDocument
    changes: dict[str, dict[str, list[str]]]
    hidden: set[str]  # families whose fetch was degraded

    def counts(self, family: str) -> tuple[int, int, int]:
        made = self.changes[family]
        return len(made["added"]), len(made["removed"]), len(made["modified"])

    @property
    def totals(self) -> tuple[int, ...]:
        shown = [self.counts(f) for f in COMPONENT_FAMILIES if f not in self.hidden]
        return tuple(sum(column) for column in zip(*shown, strict=True))


def generated_pairs(number: int = 25) -> list[Pair]:
    """Random pairs of captures, the same ones on every run."""
    rng = random.Random(7)  # noqa: S311 - fixed test data
    pairs = []
    for _ in range(number):
        sides: tuple[dict[str, list[Any]], dict[str, list[Any]]] = ({}, {})
        changes: dict[str, dict[str, list[str]]] = {}
        for family, model in family_models().items():
            fields = [f for fam, f in field_cases() if fam == family]
            fields = [f for f in fields if f not in comparator._EXTENDED_FIELDS_DEFAULT_IGNORE]
            made: dict[str, list[str]] = {"added": [], "removed": [], "modified": [], "same": []}
            sides[0][family], sides[1][family] = [], []
            for n in range(rng.randrange(7)):
                item = row(model, f"{family}/{n}")
                what = rng.choice(list(made))
                made[what].append(item.id)
                if what != "added":
                    sides[0][family].append(item)
                if what != "removed":
                    sides[1][family].append(changed(item, rng.choice(fields)) if what == "modified" else item)
            changes[family] = made
            for side in sides:
                if side[family] and rng.random() < 0.3:
                    # Older releases could write an id twice. Every reader uses the first row.
                    side[family].append(changed(side[family][0], fields[0]))
        hidden = set(rng.sample(COMPONENT_FAMILIES, rng.choice((0, 0, 1))))
        status = {family: FetchOutcomeMeta(status="degraded", expansion_level=None) for family in hidden}
        pairs.append(Pair(document(sides[0]), document(sides[1], step=1, fetch_status=status), changes, hidden))
    assert {bool(p.hidden) for p in pairs} == {True, False}
    return pairs


def test_a_diff_lists_the_changes_that_were_made_and_reverses() -> None:
    for pair in generated_pairs():
        there, back = (
            compare(envelope(a), envelope(b), extended_fields=True)
            for a, b in ((pair.old, pair.new), (pair.new, pair.old))
        )
        for one, other in zip(there.components, back.components, strict=True):
            made = pair.changes[one.component_type]
            assert [i.id for i in one.added] == [i.id for i in other.removed] == made["added"]
            assert [i.id for i in one.removed] == [i.id for i in other.added] == made["removed"]
            assert [i.id for i in one.modified] == [i.id for i in other.modified] == made["modified"]
            assert one.unchanged_count == other.unchanged_count == len(made["same"])
            assert one.suppressed == other.suppressed == (one.component_type in pair.hidden)
            deltas, turned = ([d for i in c.modified for d in i.deltas] for c in (one, other))
            assert [(d.field, d.before, d.after) for d in deltas] == [(d.field, d.after, d.before) for d in turned]


def _counts_in(text: str) -> dict[str, tuple[int, ...]]:
    """The numbers next to each family name in a report, whatever the format: added, removed, modified."""
    found = {}
    for line in text.splitlines():
        match = re.match(r"^(?:## |\| )?([A-Za-z][A-Za-z_ ]*?)(?::\s+| \(| \| )(.*\d.*)$", line)
        family = match[1].lower().replace(" ", "_") if match else ""
        if match and family in COMPONENT_FAMILIES:
            found[family] = tuple(int(n) for n in re.findall(r"\d+", match[2]))
    return found


def test_every_count_agrees_with_the_changes(tmp_path: Path) -> None:
    """Text reports, watch events, commit messages, the exit code and the trending rollup count alike."""
    problems = []
    for number, pair in enumerate(generated_pairs()):
        report = compare(envelope(pair.old), envelope(pair.new))
        visible = [f for f in COMPONENT_FAMILIES if f not in pair.hidden]
        texts = {
            f"{fmt} {options}": render_report(report, fmt=fmt, **options)
            for fmt in TEXT_FORMATS
            for options in ({}, {"summary": True}, {"quiet": True}, {"summary": True, "quiet": True})
        }
        watched = _diff_summary(report)
        texts["commit message"] = generate_commit_message(rsid=RSID, captured_at="t", change_summary=watched)
        for label, text in texts.items():
            counts = _counts_in(text)
            problems += [f"{label}: numbers for {f}, which was not compared" for f in pair.hidden if f in counts]
            problems += [
                f"{label}: no reason for {f}" for f in pair.hidden if not re.search(r"suppressed|not comp", text)
            ]
            problems += [
                f"{label}: {family} shows {counts.get(family)}, made {pair.counts(family)}"
                for family in visible
                if counts.get(family, (0, 0, 0))[:3] != pair.counts(family)
            ]
            problems += [
                f"{label}: {family} shows {counts[family][3]} unchanged"
                for family in visible
                if len(counts.get(family, ())) > 3 and counts[family][3] != len(pair.changes[family]["same"])
            ]
        total_line = re.search(r"^Total: (.*)", texts["console {}"], re.MULTILINE)
        top_line = re.search(r"\*\*Added:\*\*.*", texts["pr-comment {}"])
        for label, line in (("console total", total_line), ("pr-comment total", top_line)):
            assert line, f"the {label} line is gone"
            if tuple(int(n) for n in re.findall(r"\d+", line[0])[:3]) != pair.totals:
                problems.append(f"{label}: {line[0]}, made {pair.totals}")

        everything = sum(pair.totals)
        assert (watched["added"], watched["removed"], watched["modified"]) == pair.totals
        assert _total_changes(report) == everything
        assert report_exit_code(report, everything) == 3
        assert report_exit_code(report, everything + 1) == 0

        folder = tmp_path / str(number)
        for doc in (pair.old, pair.new):
            save_snapshot(doc, snapshot_dir=folder)
        window = WindowSpec("1w", START - timedelta(days=1), START + timedelta(days=1))
        trend = compute_trending(snapshot_dir=folder, rsid=RSID, window=window)
        first, last = trend.series
        assert trend.drift is not None
        assert trend.drift.total_changes == everything
        assert last.delta_by_type is not None
        for family in visible:
            delta = last.delta_by_type[family]
            assert (delta.added, delta.removed, delta.modified) == pair.counts(family)
            grown = getattr(last.counts, family) - getattr(first.counts, family)
            assert grown == delta.added - delta.removed, f"trending count of {family} against its changes"
        numbers = [*dataclasses.astuple(last.counts), *pair.totals, 0]
        for render in (trending_console, trending_markdown):
            shown = next(line for line in render([trend]).splitlines() if last.captured_at.strftime("%dT%H:%M") in line)
            assert [int(n) for n in re.findall(r"\d+", shown.partition(":00")[2])] == numbers, shown
    assert not problems, "a report counts wrong:\n" + "\n".join(problems[:20])


# --- Snapshots of older releases ---------------------------------------------


def _with_nan(env: dict[str, Any]) -> None:
    for item in [env["components"]["report_suite"], *(r for f in COMPONENT_FAMILIES for r in env["components"][f])]:
        item.update({k: "nan" for k, v in item.items() if v is None or (v == "" and k == "parent")})


def _without_metadata(env: dict[str, Any]) -> None:
    for family in ("dimensions", "metrics"):
        for item in env["components"][family]:
            item.update({k: type(v)() if v is not None else None for k, v in item.items() if k in ("tags", "extra")})
            item.pop("data_group", None)


def _with_repeats(env: dict[str, Any]) -> None:
    for family, model in family_models().items():
        again = dataclasses.asdict(row(model, f"{family}/1", 3))
        env["components"][family].append({**again, "name": "a later row with the same id"})


# What an older release wrote for the same suite: (last version that did, change to the file).
# A version constant in snapshot/ that starts a special case needs an entry.
OLD_CAPTURES: dict[str, tuple[tuple[int, int, int], Callable[[dict[str, Any]], None]]] = {
    "LEGACY_NAN_FIXED_IN": ((1, 21, 4), _with_nan),
    "_LEGACY_FIELDS_COLLECTED_IN": ((1, 21, 24), _without_metadata),
    "repeated ids": ((1, 21, 25), _with_repeats),
    "no scope": ((1, 21, 25), lambda env: env.pop("collected_components")),
}


@pytest.mark.parametrize("epoch", OLD_CAPTURES)
def test_a_snapshot_of_an_older_release_shows_no_change(epoch: str) -> None:
    """The same suite, captured by an old release and by this one, is unchanged for every reader."""
    version, age = OLD_CAPTURES[epoch]
    empty = {
        family: [
            # Optional fields are empty, which is what the old releases wrote in their own way.
            dataclasses.replace(
                row(model, f"{family}/1"),
                **{
                    name: None
                    for name, hint in typing.get_type_hints(model).items()
                    if type(None) in typing.get_args(hint)
                },
                **({"parent": ""} if "parent" in typing.get_type_hints(model) else {}),
            ),
            row(model, f"{family}/2"),
        ]
        for family, model in family_models().items()
    }
    doc = document(empty)
    current = envelope(doc)
    raw = json.loads(json.dumps(schema.document_to_envelope(doc)))
    raw["tool_version"] = ".".join(map(str, version))
    age(raw)
    assert raw["components"] != current["components"] or "collected_components" not in raw
    old = schema.validate_envelope(raw)
    for extended in (False, True):
        for a, b in ((old, current), (current, old)):
            report = compare(a, b, extended_fields=extended)
            changes = [(c.component_type, c.added, c.removed, c.modified) for c in report.components]
            assert total(report) == 0, f"an old snapshot ({epoch}) shows a false change: {changes}"
            assert sum(c.unchanged_count for c in report.components) == 2 * len(COMPONENT_FAMILIES)
    if epoch != "repeated ids":  # --render-from refuses those on purpose
        document_from_payload(raw, rendered_at=START, rendering_tool_version="1")


def test_every_version_boundary_has_an_old_capture() -> None:
    """A constant such as `(1, 21, 5)` in the snapshot code marks older files that need special care."""
    found = {
        name: value
        for module in (comparator, schema)
        for name, value in vars(module).items()
        if isinstance(value, tuple) and len(value) == 3 and all(isinstance(part, int) for part in value)
    }
    assert found, "no version boundary found: update this test"
    missing = [n for n, fixed_in in found.items() if n not in OLD_CAPTURES or OLD_CAPTURES[n][0] >= fixed_in]
    assert not missing, f"add an entry to OLD_CAPTURES, with a version before the boundary, for {missing}"


# --- Options of a report -------------------------------------------------------

_FULL_LISTS = ("added", "removed", "modified")


def _law_summary(full: dict[str, Any]) -> None:
    full["report_suite_deltas"] = []
    for component in full["components"]:
        for item in component["modified"]:
            item["deltas"] = []


def _law_changes_only(full: dict[str, Any]) -> None:
    full["components"] = [c for c in full["components"] if c["suppressed"] or any(c[k] for k in _FULL_LISTS)]


def _law_show_only(full: dict[str, Any]) -> None:
    full["components"] = [c for c in full["components"] if c["component_type"] in ("metrics", "segments")]
    full["coverage"]["show_only"] = ["metrics", "segments"]
    full["coverage"]["limitations"].insert(-1, "show_only_does_not_narrow_warn_threshold")


def _law_max_issues(full: dict[str, Any]) -> None:
    for component in full["components"]:
        component.update({key: component[key][:1] for key in _FULL_LISTS})


# Per parameter of `render_report`: a value, and the only thing it changes in the JSON report.
REPORT_OPTIONS: dict[str, tuple[Any, Callable[[dict[str, Any]], None]]] = {
    "side_by_side": (True, lambda _full: None),
    "quiet": (True, lambda _full: None),
    "summary": (True, _law_summary),
    "labels": (("old", "new"), lambda full: full.update(a_label="old", b_label="new")),
    "changes_only": (True, _law_changes_only),
    "show_only": (frozenset({"segments", "metrics"}), _law_show_only),
    "max_issues": (1, _law_max_issues),
    "baseline_by_time": (True, lambda full: full["coverage"]["limitations"].insert(1, "baseline_chosen_by_time")),
}
NOT_PRESENTATION = {
    "full_report": "the input",
    "fmt": "the test loops over the formats",
    "ignore_fields": "a compare option; the coverage test covers it",
    "extended_fields": "a compare option; the coverage test covers it",
}


def _sorted_limitations(payload: dict[str, Any]) -> dict[str, Any]:
    payload["coverage"]["limitations"].sort()
    return payload


def _ids_in(text: str) -> set[str]:
    return set(re.findall(rf"\b(?:{'|'.join(COMPONENT_FAMILIES)})/\d+", text))


def test_a_report_option_changes_only_what_it_says() -> None:
    """The JSON report changes as listed in REPORT_OPTIONS, and the text reports show the same items."""
    parameters = set(inspect.signature(render_report).parameters)
    assert parameters - set(NOT_PRESENTATION) == set(REPORT_OPTIONS), "add the new parameter to REPORT_OPTIONS"
    for pair in generated_pairs(12):
        settings = dataclasses.replace(pair.new, report_suite=changed(pair.new.report_suite, "currency"))
        report = compare(envelope(pair.old), envelope(settings))
        untouched = copy.deepcopy(report)
        for name, (value, law) in REPORT_OPTIONS.items():
            expected = json.loads(render_report(report, fmt="json"))
            law(expected)
            got = json.loads(render_report(report, fmt="json", **{name: value}))
            assert _sorted_limitations(got) == _sorted_limitations(expected), f"{name} changes more than it says"
            listed = {
                item["id"]
                for c in expected["components"]
                if not c["suppressed"]
                for key in _FULL_LISTS
                for item in c[key]
            }
            for fmt in TEXT_FORMATS:
                text = render_report(report, fmt=fmt, **{name: value})
                assert _ids_in(text) == (set() if name == "summary" else listed), f"{fmt} with {name}: wrong items"
                assert "currency" in text, f"{fmt} with {name} does not show the changed setting"
        assert report == untouched, "a renderer changed the report"


def test_the_report_options_reach_the_command_and_leave_the_exit_code(ws: Workspace) -> None:
    """--diff with each option prints what `render_report` gives, and --warn-threshold ignores all of them."""
    flags = {
        "side_by_side": ["--side-by-side"],
        "quiet": ["--quiet-diff"],
        "summary": ["--summary"],
        "labels": ["--diff-labels", "A=old", "B=new"],
        "changes_only": ["--changes-only"],
        "show_only": ["--show-only", "metrics,segments"],
        "max_issues": ["--max-issues", "1"],
    }
    assert set(REPORT_OPTIONS) - set(flags) == {"baseline_by_time"}  # chosen by the kind of token
    report = compare(*(load_snapshot(Path(ws.files[name])) for name in ("snap_old", "snap_new")))
    assert total(report) == 1
    for fmt in ("json", *TEXT_FORMATS):
        for name, argv in flags.items():
            result = ws.action("diff", "--format", fmt, *argv, "--warn-threshold", "1")
            assert result.code == 3, result
            expected = render_report(report, fmt=fmt, **{name: REPORT_OPTIONS[name][0]})
            assert result.out.strip() == expected.strip(), f"--diff --format {fmt} {argv}"


def test_the_count_reader_reports_a_planted_fault() -> None:
    """`_counts_in` reads the numbers of each format, and gives nothing for a name that runs into its number."""
    good = "Metrics: +1 added, -2 removed, ~3 modified\n## Segments (+4 / -5 / ~6)\n| Dimensions | 7 | 8 | 9 |"
    assert _counts_in(good) == {"metrics": (1, 2, 3), "segments": (4, 5, 6), "dimensions": (7, 8, 9)}
    assert _counts_in("calculated_metrics:+1 -0 ~0") == {}
