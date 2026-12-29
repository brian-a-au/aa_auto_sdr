"""Saved captures: damaged ones, ones from older releases, and stray files in the store.

The two golden captures (an SDR JSON file and a snapshot envelope) are made by
the tool, so they always have the current shape."""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import re
import shutil
from collections import defaultdict
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import MagicMock

import pytest

from aa_auto_sdr.cli.commands import diff as diff_cmd
from aa_auto_sdr.cli.commands import push_to_notion, render_from, trending
from aa_auto_sdr.cli.commands.watch import _SnapshotStoreAdapter
from aa_auto_sdr.core.exceptions import ConfigError, OutputError, SdrPayloadError, SnapshotError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output import notion_registry, registry
from aa_auto_sdr.output.notion_database import build_row_properties_from_dict
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES
from aa_auto_sdr.sdr.quality import KNOWN_RULE_IDS
from aa_auto_sdr.sdr.quality_policy import load_policy
from aa_auto_sdr.sdr.rebuild import _FAMILY_MODELS, document_from_payload
from aa_auto_sdr.snapshot import comparator, retention, schema, store
from aa_auto_sdr.snapshot._duration import parse_duration
from aa_auto_sdr.snapshot.comparator import compare
from aa_auto_sdr.snapshot.resolver import _looks_like_path, is_time_relative_token, resolve_snapshot
from aa_auto_sdr.snapshot.schema import validate_envelope
from tests.contracts._harness import CREDENTIALS, RSID, Workspace, fake_handle, raw_suite
from tests.output.writers.conftest import _build_template

Json = Any
_NOW = datetime(2026, 6, 1, tzinfo=UTC)
_FIRST, _LAST = "2026-05-05T05-05-05+00-00", "2026-05-06T05-05-05+00-00"
# A value for an optional field that the fixture leaves empty, by the type in api/models.py.
_FILLED: dict[str, Json] = {
    "str": "text",
    "str | None": "text",
    "int | None": 7,
    "bool": True,
    "int": 7,
    "list[str]": ["text"],
    "list[Any]": [{"id": "x"}],
    "dict[str, Any]": {"key": {"inner": ["text"]}},
}


def _fill(components: dict[str, Json]) -> None:
    """Keep one row per family, and give a value to every field that is empty."""
    for family, model in _FAMILY_MODELS.items():
        components[family] = components[family][:1]
        (row,) = components[family]
        for field in dataclasses.fields(model):
            if row[field.name] in (None, "", [], {}):
                row[field.name] = copy.deepcopy(_FILLED[str(field.type)])
        assert set(row) >= {f.name for f in dataclasses.fields(model)}


@pytest.fixture
def golden(ws: Workspace, tmp_path: Path) -> dict[str, dict[str, Json]]:
    """A saved SDR and a snapshot of one suite, with every field set and an audit that found something."""
    suite = raw_suite()
    for metric in suite["metrics"][:2]:
        metric["name"] = "Orders (deprecated)"  # stale and a duplicate
    ws.handle.getMetrics = fake_handle([suite]).getMetrics
    out = tmp_path / "golden"
    run = ws.run(
        [
            RSID,
            "--format",
            "json",
            "--output-dir",
            str(out),
            "--snapshot",
            "--snapshot-dir",
            str(out),
            "--audit-naming",
            "--flag-stale",
            "--fail-on-quality",
            "CRITICAL",
        ]
    )
    assert run.code in (ExitCode.OK, ExitCode.QUALITY), run
    sdr = json.loads((out / f"{RSID}.json").read_text(encoding="utf-8"))
    (snapshot,) = (out / RSID).glob("*.json")
    envelope = json.loads(snapshot.read_text(encoding="utf-8"))
    for payload, components in ((sdr, sdr), (envelope, envelope["components"])):
        _fill(components)
        payload["captured_at"] = "2026-05-05T05:05:05+00:00"
        assert payload["quality"]["issues"], "the audit must find something, so that its rows are tested"
        payload["quality"]["issues"] = payload["quality"]["issues"][:1]
        payload["quality"]["stale_components"] = payload["quality"]["stale_components"][:1]
    sdr["fetch_status"] = {
        "metrics": {"status": "degraded", "expansion_level": None},
        "segments": {"status": "partial", "expansion_level": "minimal"},
    }
    envelope["partial_components"], envelope["degraded_components"] = {"segments": "minimal"}, ["metrics"]
    return {"sdr": sdr, "envelope": envelope}


# --- damaged captures ------------------------------------------------------

_DELETED = object()
_WRONG = {
    "deleted": _DELETED,
    "null": None,
    "number": 7,
    "text": "text",
    "empty text": "",
    "list": [7],
    "object": {"key": 7},
    "NaN": math.nan,
    "half a character": "\ud800",
    "a control character": "a\x0bb",
}
# Text that is almost right, e.g. a date with a wrong month and a good offset. A check of the shape can miss it.
_NEARLY: dict[str, Callable[[str], str]] = {
    "with a wrong first part": lambda text: re.sub(r"^\w+", "x", text),
    "with a wrong second part": lambda text: re.sub(r"^(\w+\W+)\w+", r"\1x", text),
    "with numbers out of range": lambda text: re.sub(r"\d", "9", text),
    "cut": lambda text: text[:-1],
    "without its last part": lambda text: re.sub(r"\W+\w+$", "", text),
    "with more behind it": lambda text: f"{text} x",
}
Path_ = tuple[str | int, ...]


@dataclasses.dataclass(frozen=True)
class Damage:
    """One change to a golden capture."""

    path: Path_
    kind: str
    value: object
    payload: dict[str, Json]

    def __str__(self) -> str:
        return f"{'.'.join(map(str, self.path))} {self.kind}"


def _paths(node: Json, at: Path_ = ()) -> Iterator[Path_]:
    """Each key at any depth. Of a list only the first item, since the others are alike."""
    items = node.items() if isinstance(node, dict) else enumerate(node[:1]) if isinstance(node, list) else ()
    for key, value in items:
        yield (*at, key)
        yield from _paths(value, (*at, key))


def _parent(payload: Json, path: Path_) -> Json:
    for key in path[:-1]:
        payload = payload[key]
    return payload


def _get(payload: Json, path: Path_) -> Json:
    return _parent(payload, (*path, ""))


def _set(payload: Json, path: Path_, value: object) -> None:
    if value is _DELETED:
        del _parent(payload, path)[path[-1]]
    else:
        _parent(payload, path)[path[-1]] = copy.deepcopy(value)


def damaged(payload: dict[str, Json]) -> Iterator[Damage]:
    text = json.dumps(payload)
    for path in _paths(payload):
        old, wrong = _get(payload, path), dict(_WRONG)
        if isinstance(old, str) and re.search(r"\w\W+\w", old):  # text with parts: a time, a version, an id
            wrong |= {kind: new for kind, change in _NEARLY.items() if (new := change(old)) != old}
        for kind, value in wrong.items():
            changed = json.loads(text)
            _set(changed, path, value)
            yield Damage(path, kind, value, changed)


def _report(problems: dict[str, list[str]], rule: str) -> None:
    """Fail with one entry per kind of failure, not one per damaged value."""
    lines = [f"{what}\n    {len(where)} times, e.g. {'; '.join(where[:4])}" for what, where in problems.items()]
    assert not problems, f"{rule}\n" + "\n".join(lines)


def _where(exc: BaseException) -> str:
    """The type and text of an error, and the line of src/ it came from."""
    trace, line = exc.__traceback__, ""
    while trace:
        name = trace.tb_frame.f_code.co_filename
        if "aa_auto_sdr" in Path(name).parts and "tests" not in Path(name).parts:
            line = f"{Path(name).name}:{trace.tb_lineno}"
        trace = trace.tb_next
    return re.sub(r"position \d+", "position N", f"{type(exc).__name__} at {line}: {str(exc)[:80]}")


_TYPED = (
    "A damaged capture gives a typed error (SnapshotError, SdrPayloadError), or it is read. Check the value in "
    "snapshot/schema.py or sdr/rebuild.py, where every reader passes, and not at the place that failed."
)


def test_damaged_snapshots_in_every_comparison(golden: dict[str, dict[str, Json]], tmp_path: Path) -> None:
    good = validate_envelope(golden["envelope"])
    suite = tmp_path / "store" / RSID
    suite.mkdir(parents=True)
    (suite / f"{_FIRST}.json").write_text(json.dumps(good), encoding="utf-8")
    window = trending.WindowSpec("1w", _NOW - timedelta(weeks=8), _NOW)
    problems: dict[str, list[str]] = defaultdict(list)
    read: dict[str, int] = defaultdict(int)

    def diff(payload: dict[str, Json]) -> None:
        bad = validate_envelope(copy.deepcopy(payload))
        for a, b in ((good, bad), (bad, good)):
            report = compare(a, b, extended_fields=True)
            for fmt in diff_cmd._VALID_FORMATS:
                diff_cmd.render_report(report, fmt=fmt, side_by_side=True)

    # The others read the store, which holds a good capture and the damaged one.
    def trend(_payload: dict[str, Json]) -> None:
        reports = [trending.compute_trending(snapshot_dir=suite.parent, rsid=RSID, window=window)]
        for fmt in trending._VALID_FORMATS:
            trending._render(reports, fmt=fmt)

    def watch(_payload: dict[str, Json]) -> None:
        compare(_SnapshotStoreAdapter(suite.parent).latest(RSID) or good, good)

    def prune(_payload: dict[str, Json]) -> None:
        store.prune_snapshots(suite.parent, retention.RetentionPolicy(keep_last=1), dry_run=True)

    for damage in damaged(golden["envelope"]):
        (suite / f"{_LAST}.json").write_text(json.dumps(damage.payload), encoding="utf-8")
        for reader in (diff, trend, watch, prune):
            try:
                reader(damage.payload)
                read[f"{reader.__name__} {damage.kind in _NEARLY}"] += 1
            except SnapshotError:
                continue
            except Exception as exc:
                problems[_where(exc)].append(f"{reader.__name__}: {damage}")
    assert len(read) == 8
    assert min(read.values()) > 50, read
    _report(problems, _TYPED)


def _rows_at(path: Path_) -> int | None:
    """Where the row index is in the path of a damage inside a row, or None for a damage elsewhere."""
    at = next((i for i, key in enumerate(path) if isinstance(key, int)), len(path))
    return at if len(path) > at + 1 else None


def _merged(good: dict[str, Json], damages: list[Damage]) -> dict[str, Json]:
    """One capture with every damage of a group. A damaged row is added to its table as one more row."""
    if len(damages) == 1:
        return damages[0].payload
    payload = copy.deepcopy(good)
    for number, damage in enumerate(damages):
        if (rows_at := _rows_at(damage.path)) is None:
            _set(payload, damage.path, damage.value)
            continue
        table = damage.path[:rows_at]
        row = copy.deepcopy(_get(damage.payload, table)[0])
        if damage.path[-1] != "id" and "id" in row:
            row["id"] += str(number)  # ids are unique in a family
        _get(payload, table).append(row)
    return payload


def test_damaged_captures_in_every_format(golden: dict[str, dict[str, Json]], tmp_path: Path, capsys: Any) -> None:
    template = _build_template(tmp_path / "t.xlsx")
    saved = tmp_path / "damaged.json"
    problems: dict[str, list[str]] = defaultdict(list)

    def render(payload: dict[str, Json], fmt: str) -> tuple[int, str]:
        saved.write_text(json.dumps(payload), encoding="utf-8")
        try:
            code = render_from.run(
                token=str(saved),
                output_dir=tmp_path / "out",
                format_name=fmt,
                profile=None,
                snapshot_dir=None,
                template_path=template if fmt == "excel-template" else None,
            )
        except Exception as exc:
            return -1, _where(exc)
        return code, f"{fmt}: exit {code}: {capsys.readouterr().err[-200:]}"

    def check(good: dict[str, Json], damages: list[Damage], fmt: str, shape: str) -> None:
        code, problem = render(_merged(good, damages), fmt)
        # UTF-8 cannot hold half a character, so a writer may refuse it.
        if code == 0 or (code == ExitCode.OUTPUT and "half" in damages[0].kind):
            return
        if len(damages) == 1:
            problems[problem].append(f"{shape} {damages[0]}")
            return
        middle = len(damages) // 2
        check(good, damages[:middle], fmt, shape)
        check(good, damages[middle:], fmt, shape)

    seen = set()  # both shapes give the same document for most of the damage
    for shape, good in golden.items():
        # A writer takes much longer than a check, so each capture holds many damages: of one kind, and all in
        # rows or all at one depth, so that no damage is inside another. `check` splits a group that fails.
        groups: dict[tuple[str, int], list[Damage]] = defaultdict(list)
        for damage in damaged(good):
            try:
                payload = copy.deepcopy(damage.payload)
                doc = document_from_payload(payload, rendered_at=_NOW, rendering_tool_version="1.0.0")
            except (SdrPayloadError, SnapshotError):
                continue
            except Exception as exc:
                problems[_where(exc)].append(f"{shape} {damage}")
                continue
            if (key := repr(doc)) not in seen:
                seen.add(key)
                in_row = _rows_at(damage.path) is not None
                groups[(damage.kind, 0 if in_row else len(damage.path))].append(damage)
        assert len(seen) > 50
        for fmt in sorted(registry._CONCRETE - {"notion"}):  # notion has a test of its own, with a client
            for damages in groups.values():
                check(good, damages, fmt, shape)
    _report(problems, _TYPED)


def test_damaged_captures_pushed_to_notion(
    golden: dict[str, dict[str, Json]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    client = MagicMock(name="notion_client.Client()")
    client.pages.create.return_value = {"id": "page"}
    monkeypatch.setattr(push_to_notion, "_require_notion_client", lambda: lambda **_kw: client)
    monkeypatch.setattr(push_to_notion, "_create_or_update_page", lambda *_a, **_k: "page")
    monkeypatch.setenv("NOTION_TOKEN", "t")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", "p")
    saved = tmp_path / "damaged.json"
    problems: dict[str, list[str]] = defaultdict(list)
    codes = set()
    for shape, payload in golden.items():
        for damage in damaged(payload):
            saved.write_text(json.dumps(damage.payload), encoding="utf-8")
            try:
                code = push_to_notion.run_push_to_notion(str(saved), None, False, no_notion_registry=True)
                if code == 0:
                    build_row_properties_from_dict(damage.payload, "page")
            except Exception as exc:
                problems[_where(exc)].append(f"{shape} {damage}")
            else:
                codes.add(code)
    _report(problems, _TYPED)
    assert "Logging error" not in capsys.readouterr().err
    assert codes == {ExitCode.OK, ExitCode.GENERIC}


# --- damaged settings files -------------------------------------------------


def test_damaged_quality_policies(tmp_path: Path) -> None:
    policy = {
        "fail_on_quality": "HIGH",
        "quality_report": "json",
        "naming": {"metrics": {"case": "snake_case", "pattern": "^a"}},
        "exceptions": [{"rule_id": min(KNOWN_RULE_IDS), "reason": "why", "component_id": "metrics/a"}],
    }
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy), encoding="utf-8")
    assert load_policy(path).naming
    problems: dict[str, list[str]] = defaultdict(list)
    changes = list(damaged(policy))
    for text in ("(", "[", "*", "a{99999999999999999999}", "(" * 5000, "(?P<a>.)(?P<a>.)", "\\"):
        changes.append(Damage(("naming", "metrics", "pattern"), text[:30], text, copy.deepcopy(policy)))
        changes[-1].payload["naming"]["metrics"]["pattern"] = text
    for damage in changes:
        path.write_text(json.dumps(damage.payload), encoding="utf-8")
        try:
            load_policy(path)
        except ConfigError:
            continue
        except Exception as exc:
            problems[_where(exc)].append(str(damage))
    _report(problems, "A damaged policy gives ConfigError. Check the value in load_policy.")


def test_damaged_page_registries(tmp_path: Path) -> None:
    path = tmp_path / ".notion_pages.json"
    problems: dict[str, list[str]] = defaultdict(list)
    for good in ({RSID: {"current": "page", "superseded": ["old"]}}, {RSID: "page"}):
        for damage in damaged(good):
            path.write_text(json.dumps(damage.payload), encoding="utf-8")
            try:
                notion_registry.lookup_page_id(path, RSID)
                notion_registry.store_page_id(path, RSID, "new")
                notion_registry.drop_superseded(path, RSID, "old")
                assert notion_registry.lookup_page_id(path, RSID) == "new"
            except OutputError:
                continue
            except Exception as exc:
                problems[_where(exc)].append(str(damage))
    _report(problems, "A damaged page registry gives OutputError, or the good part of it is read.")


def test_damaged_credential_files(ws: Workspace, tmp_path: Path) -> None:
    """A field with a value that is not text is a missing field: exit 10, and nothing is sent to Adobe."""
    good = {name.lower(): value for name, value in CREDENTIALS.items()}
    profile = ws.home / ".aa" / "orgs" / "prod" / "config.json"
    path = tmp_path / "given.json"
    problems = []
    for damage in damaged(good):
        profile.write_text(json.dumps(damage.payload), encoding="utf-8")
        path.write_text(json.dumps(damage.payload), encoding="utf-8")
        shutil.rmtree(ws.home / ".aa" / "orgs" / "new", ignore_errors=True)
        value = damage.payload.get(damage.path[0])
        # A number is read as its text, and scopes can be a list.
        text = isinstance(value, str) and value not in ("", "\ud800")
        usable = text or value == 7 or (value == [7] and damage.path == ("scopes",))
        for argv in (("--show-config", "--config", str(path)), ("--profile-import", "new", str(path))):
            result = ws.run(list(argv))
            if result.escaped is not None or result.code != (ExitCode.OK if usable else ExitCode.CONFIG):
                problems.append(f"{damage}: {argv[0]}: exit {result.code} {result.traceback[-200:]}")
        shown = ws.action("profile_show")
        unreadable = not (value is None or isinstance(value, str) or usable) or value == "\ud800"
        if shown.escaped is not None or shown.code != (ExitCode.CONFIG if unreadable else ExitCode.OK):
            problems.append(f"{damage}: --profile-show: exit {shown.code} {shown.traceback[-200:]}")
    assert not problems, "\n".join(problems)


def test_a_profile_folder_is_listed_or_free(ws: Workspace) -> None:
    """A name that --profile-list prints can be shown. A name that it leaves out can be imported."""
    folder = ws.home / ".aa" / "orgs" / "given"
    states: dict[str, dict[str, str]] = {
        "a profile": {"config.json": Path(ws.files["creds"]).read_text(encoding="utf-8")},
        "an empty folder": {},
        "only snapshots": {"snapshots/demo/2026-05-05T05-05-05+00-00.json": "{}"},
        "only a stray file": {".DS_Store": "x"},
    }
    problems = []
    for state, content in states.items():
        folder.mkdir()
        for name, text in content.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text, encoding="utf-8")
        listed = "given" in ws.action("profile_list").out
        used = ["--profile-show", "given"] if listed else ["--profile-import", "given", ws.files["creds"]]
        result = ws.run(used)
        if result.code != 0 or listed != (state == "a profile"):
            problems.append(f"{state}: listed={listed}, {result}")
        shutil.rmtree(folder)
    assert not problems, "\n".join(problems)


# --- captures from older releases ------------------------------------------


def _write_legacy_nan(components: dict[str, Json]) -> None:
    """Releases before 1.21.5 wrote a cell with no value as the text "nan"."""
    for kind, required in schema._REQUIRED_STR_FIELDS.items():
        rows = [components[kind]] if isinstance(components[kind], dict) else components[kind]
        for row in rows:
            for key, value in row.items():
                if value is None or (value == "" and key in required):
                    row[key] = "nan"


def _drop_uncollected(components: dict[str, Json]) -> None:
    """Releases before 1.21.25 did not collect these fields, and wrote their defaults."""
    defaults = {"tags": [], "data_group": None, "extra": {}}
    assert set(defaults) == comparator._LEGACY_UNCOLLECTED_FIELDS
    for family in comparator._LEGACY_UNCOLLECTED_FAMILIES:
        for row in components[family]:
            row.update({key: copy.deepcopy(value) for key, value in defaults.items() if key in row})


# Name of the constant with the first release that was fixed -> how a release before it wrote the capture.
_EPOCHS: dict[str, Callable[[dict[str, Json]], None]] = {
    "LEGACY_NAN_FIXED_IN": _write_legacy_nan,
    "_LEGACY_FIELDS_COLLECTED_IN": _drop_uncollected,
}


def _version_constants() -> dict[str, tuple[int, ...]]:
    modules: tuple[ModuleType, ...] = (schema, comparator)
    return {
        name: value
        for module in modules
        for name, value in vars(module).items()
        if isinstance(value, tuple) and len(value) == 3 and all(isinstance(part, int) for part in value)
    }


def _as_schema(env: dict[str, Json], version: str) -> None:
    """Take out what the envelope of that schema version did not have."""
    env["schema"] = f"aa-sdr-snapshot/{version}"
    if version == "v5":  # a run that left a family out
        env["collected_components"].remove("metrics")
        env["components"]["metrics"] = []
        return
    del env["collected_components"]
    if version == "v3":
        env["quality"] = {k: v for k, v in env["quality"].items() if k in ("naming_audit", "stale_components")}
    if version in ("v1", "v2"):
        del env["quality"]
    if version == "v1":
        del env["degraded_components"], env["partial_components"]


# Each schema version, with the releases that wrote it: the first one, and one on each side of an epoch.
_RELEASES = {
    "v1": ("0.7.0",),
    "v2": ("1.7.1", "1.8.0"),
    "v3": ("1.9.0",),
    "v4": ("1.12.0", "1.21.4", "1.21.5", "1.21.24", "1.21.25"),
    "v5": ("1.22.0",),
}


@pytest.fixture
def current(golden: dict[str, dict[str, Json]]) -> dict[str, Json]:
    """A healthy current snapshot with a second row in each family that has no optional value."""
    env = golden["envelope"]
    env["degraded_components"], env["partial_components"] = [], {}
    for family, model in _FAMILY_MODELS.items():
        empty = copy.deepcopy(env["components"][family][0])
        empty["id"] += "_empty"
        for field in dataclasses.fields(model):
            if str(field.type).endswith("| None"):
                empty[field.name] = None
        env["components"][family].append(empty)
    env["components"]["dimensions"][1]["parent"] = ""
    env["components"]["report_suite"]["parent_rsid"] = None
    return env


def _old_captures(current: dict[str, Json]) -> Iterator[tuple[str, dict[str, Json]]]:
    for version, releases in _RELEASES.items():
        for release in releases:
            env = copy.deepcopy(current)
            env["tool_version"], env["captured_at"] = release, "2026-05-04T05:05:05+00:00"
            _as_schema(env, version)
            for name, before in _version_constants().items():
                if tuple(map(int, release.split("."))) < before:
                    _EPOCHS[name](env["components"])
            yield f"{version} from {release}", env
    repeated = copy.deepcopy(current)
    for family in COMPONENT_FAMILIES:
        first = repeated["components"][family][0]
        repeated["components"][family].append({**first, "name": "a second row with the id of the first"})
    yield "a capture with repeated ids", repeated


def test_the_old_captures_cover_every_schema_version_and_epoch() -> None:
    accepted = {f"v{n}" for n in range(100) if schema._SUPPORTED_SCHEMA_RE.match(f"aa-sdr-snapshot/v{n}")}
    assert accepted == set(_RELEASES), "Add the new schema version to _RELEASES and to _as_schema."
    assert set(_version_constants()) == set(_EPOCHS), (
        "A release number decides how an old capture is read. Add to _EPOCHS how a release before it wrote the capture."
    )
    releases = [tuple(map(int, r.split("."))) for group in _RELEASES.values() for r in group]
    for name, first in _version_constants().items():
        assert first in releases, f"_RELEASES needs the release that {name} names"
        assert min(releases) < first


def test_an_old_capture_is_equal_to_the_current_one_of_the_same_suite(
    ws: Workspace, current: dict[str, Json], tmp_path: Path
) -> None:
    folder = tmp_path / "history" / RSID
    folder.mkdir(parents=True)
    old_file, new_file = folder / f"{_FIRST}.json", folder / f"{_LAST}.json"
    new_file.write_text(json.dumps(current), encoding="utf-8")
    here = ("--snapshot-dir", str(folder.parent))
    comparisons = {
        "--diff": ("--diff", str(old_file), str(new_file)),
        "--diff the other way": ("--diff", str(new_file), str(old_file)),
        "--compare-with-prev": ("--compare-with-prev", RSID, *here),
    }
    others = {
        "--render-from": ("--render-from", str(old_file), "--format", "all"),
        "--list-snapshots": ("--list-snapshots", *here),
        "@previous": ("--render-from", f"{RSID}@previous", *here, "--format", "markdown"),
    }
    problems = []
    for name, env in _old_captures(current):
        old_file.write_text(json.dumps(env), encoding="utf-8")
        filtered = "metrics" not in env.get("collected_components", ["metrics"])
        for extra in ((), ("--extended-fields",)):
            for command, argv in comparisons.items():
                if filtered and command == "--compare-with-prev":
                    continue  # a filtered capture is no baseline for a full one
                result = ws.run([*argv, "--format", "json", *extra])
                changes = _changes(json.loads(result.out)) if result.code == 0 else [str(result)]
                problems += [f"{name}: {command} {' '.join(extra)}: {change}" for change in changes]
            result = ws.run([RSID, "--trending-window", "900w", "--format", "json", *here, *extra])
            report = json.loads(result.out) if result.code == 0 else {"error": str(result), "series": []}
            counts = [point["counts"] for point in report["series"]]
            if len(counts) != 2 or (counts[0] != counts[1] and not filtered) or report["drift"]["total_changes"]:
                problems.append(f"{name}: --trending-window {' '.join(extra)}: {report}")
        for command, argv in others.items():
            result = ws.run([*argv, *(("--output-dir", str(tmp_path / "out")) if "render" in argv[0] else ())])
            # --render-from makes a new document of one file, and refuses ids that repeat.
            refused = result.code == ExitCode.SNAPSHOT and "duplicate component id" in result.err
            if result.code != 0 and not (refused and "repeated" in name):
                problems.append(f"{name}: {command}: {result}")
        previous = _SnapshotStoreAdapter(folder.parent)
        new_file.rename(new_file.with_suffix(".away"))
        if not filtered and previous.latest(RSID) is None:
            problems.append(f"{name}: --watch does not use it as history")
        new_file.with_suffix(".away").rename(new_file)
    assert not problems, (
        "A difference that comes only from how an older release wrote the capture is not a change in Adobe Analytics. "
        "Handle it in snapshot/schema.py or snapshot/comparator.py.\n" + "\n".join(problems)
    )


def _changes(report: dict[str, Json]) -> list[str]:
    """Every change that a diff in JSON lists, and every family that it did not compare."""
    found = [f"report suite {delta}" for delta in report["report_suite_deltas"]]
    for family in report["components"]:
        for kind in ("added", "removed", "modified"):
            found += [f"{family['component_type']} {kind} {item}" for item in family[kind]]
        if family["suppressed"] and family["comparability"] != "excluded":
            found.append(f"{family['component_type']} not compared: {family.get('suppression_reason')}")
    return found


def test_a_diff_compares_exactly_the_fields_it_says(current: dict[str, Json]) -> None:
    """Change one model field at a time: the diff reports it if and only if `coverage` lists the field."""
    problems = []
    tables: dict[str, type] = {**_FAMILY_MODELS, "report_suite": schema._ROW_MODELS["report_suite"]}
    names = {f.name for model in tables.values() for f in dataclasses.fields(model)} - {"id", "rsid"}
    for capture, env in _old_captures(current):
        old = validate_envelope(env)
        if not old["components"]["metrics"]:
            continue  # the coverage names a family that was left out in `limitations`, and not by its fields
        for extended in (False, True):
            for listed_in, families in (
                ("compare_fields", list(_FAMILY_MODELS)),
                ("settings_fields", ["report_suite"]),
            ):
                for name in sorted(names):
                    new = copy.deepcopy(current)
                    rows = [
                        new["components"][f]
                        for f in families
                        if name in {x.name for x in dataclasses.fields(tables[f])}
                    ]
                    if not rows:
                        continue
                    for table in rows:
                        for row in table if isinstance(table, list) else [table]:
                            row[name] = {"changed": 1} if isinstance(row[name], dict) else ["changed"]
                    report = compare(old, new, extended_fields=extended)
                    rendered = json.loads(diff_cmd.render_report(report, fmt="json", extended_fields=extended))
                    reported = any(name in change for change in _changes(rendered))
                    if reported != (name in rendered["coverage"][listed_in]):
                        said = "listed and not compared" if not reported else "compared and not listed"
                        problems.append(f"{capture}, extended={extended}: {listed_in} {name}: {said}")
    assert not problems, "snapshot/diff_coverage.py and snapshot/comparator.py disagree.\n" + "\n".join(problems)


# --- stray files in the store ----------------------------------------------


def _stray_files(content: str) -> dict[str, str]:
    """Names that a person, an editor or a file system leaves in a snapshot folder, with their content."""
    return {
        # Hand-made copies. Their content is a valid capture, so only the name shows that they are not history.
        "baseline.json": content,
        "zzz.json": content,
        "2026.json": content,
        "2026-05-05T05-05-05+00-00 copy.json": content,
        "2026-05-05.json": content,
        # The right shape, and no such date or time.
        "2026-13-45T99-99-99+00-00.json": content,
        "2026-02-30T00-00-00Z.json": content,
        "2026-05-05T05-05-05+99-99.json": content,
        # Left by a write that was cut off, an editor, or macOS.
        ".2026-05-07T05-05-05+00-00.json.x7f3.tmp": content[:50],
        "2026-05-07T05-05-05+00-00.json.bak": content,
        "2026-05-07T05-05-05+00-00.json~": content,
        "._2026-05-05T05-05-05+00-00.json": "\x00\x05\x16",
        ".DS_Store": "\x00",
        "notes.txt": "hello",
        "empty.json": "",
        # Folders.
        "archive/2026-05-08T05-05-05+00-00.json": content,
        "old.json/2026-05-08T05-05-05+00-00.json": content,
        ".git/config": "",
    }


def _store_results(ws: Workspace, folder: Path) -> dict[str, str]:
    """What each command that reads the history of a suite says, without the files that it lists."""
    here = ("--snapshot-dir", str(folder.parent))
    runs = {
        "@latest and @previous": ("--diff", f"{RSID}@previous", f"{RSID}@latest", "--format", "json", *here),
        "--compare-with-prev": ("--compare-with-prev", RSID, "--format", "json", *here),
        "--prune-snapshots --keep-last": ("--prune-snapshots", "--keep-last", "1", "--dry-run", *here),
        "--prune-snapshots --keep-since": ("--prune-snapshots", "--keep-since", "1h", "--dry-run", *here),
    }
    results = {name: ws.run(list(argv)) for name, argv in runs.items()}
    said = {name: f"{r.code} {r.traceback}{r.out}" for name, r in results.items()}
    # The end of a window is now, so it is left out.
    trend = ws.run([RSID, "--trending-window", "900w", "--format", "json", *here])
    report = json.loads(trend.out) if trend.code == 0 else {}
    said["--trending-window"] = f"{trend.code} {trend.traceback} {report.get('series')} {report.get('drift')}"
    usable = _SnapshotStoreAdapter(folder.parent)._usable_history(RSID)
    said["--watch"] = str(next(usable)["captured_at"])
    return said


def test_stray_files_in_the_store_change_nothing(
    ws: Workspace, golden: dict[str, dict[str, Json]], tmp_path: Path
) -> None:
    folder = tmp_path / "history" / RSID
    folder.mkdir(parents=True)
    captures = []
    for day in (5, 6, 7):
        env = copy.deepcopy(golden["envelope"])
        env["captured_at"] = f"2026-05-0{day}T05:05:05+00:00"
        env["components"]["metrics"][0]["name"] = f"Name {day}"
        path = folder / store.captured_at_to_filename(env["captured_at"])
        path.write_text(json.dumps(env), encoding="utf-8")
        captures.append(path)
    clean = _store_results(ws, folder)
    assert all(result.startswith(("0 ", "2026-05-07")) for result in clean.values()), clean

    env["components"]["metrics"][0]["name"] = "stray"
    strays = {folder / name: text for name, text in _stray_files(json.dumps(env)).items()}
    problems = []
    for stray, text in strays.items():  # one at a time, so that the message can name it
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_text(text, encoding="utf-8")
        for command, result in _store_results(ws, folder).items():
            if result != clean[command]:
                problems.append(f"{stray.relative_to(folder)}: {command}: {result[-300:]}")
        stray.unlink()
        if stray.parent != folder:
            stray.parent.rmdir()
    for stray, text in strays.items():
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_text(text, encoding="utf-8")
    pruned = ws.run(["--prune-snapshots", "--keep-last", "1", "--yes", "--snapshot-dir", str(folder.parent)])
    gone = [p.name for p in strays if not p.exists()]
    assert not gone, f"--prune-snapshots deleted files that are not captures: {gone}"
    assert [p.exists() for p in captures] == [False, False, True], pruned
    assert not problems, (
        "Only a file whose name is a time (retention.has_time_name) is a capture. Use that check, and not a plain "
        "glob, where the history of a suite is read.\n" + "\n".join(problems)
    )


def test_a_change_behind_a_capture_with_a_gap_is_reported(
    ws: Workspace, current: dict[str, Json], tmp_path: Path
) -> None:
    """A capture that lacks a family, for whatever reason, does not hide a change that was made in the meantime."""
    folder = tmp_path / "history" / RSID
    folder.mkdir(parents=True)
    problems = []
    for family in COMPONENT_FAMILIES:
        for gap in ("degraded_components", "partial_components", "collected_components"):
            before, between, after = (copy.deepcopy(current) for _ in range(3))
            between["components"][family] = []
            if gap == "degraded_components":
                between[gap] = [family]
            elif gap == "partial_components":
                between[gap] = {family: "minimal"}
            else:
                between[gap].remove(family)
                between["schema"] = schema.FILTERED_SCHEMA_VERSION
            after["components"][family][0]["name"] = "changed in the meantime"
            for day, env in enumerate((before, between, after), start=5):
                env["captured_at"] = f"2026-05-0{day}T05:05:05+00:00"
                text = json.dumps(env)
                (folder / store.captured_at_to_filename(env["captured_at"])).write_text(text, encoding="utf-8")
            result = ws.run(["--compare-with-prev", RSID, "--format", "json", "--snapshot-dir", str(folder.parent)])
            changes = _changes(json.loads(result.out)) if result.code == 0 else []
            if not any(change.startswith(f"{family} modified") for change in changes):
                problems.append(f"{family} missing through {gap}: exit {result.code}")
    assert not problems, "The baseline must have what the newest capture has (snapshot/baseline.py): " + str(problems)


# --- text from outside -----------------------------------------------------

_ODD_TEXT = (
    "",
    " ",
    "\n",
    "@",
    "a@",
    "@latest",
    "a@b@latest",
    "a@latest\n",
    "../x@latest",
    "git:",
    "git::",
    "git:HEAD",
    "git:HEAD:",
    "git:-x:y",
    "~nobody_at_all/x",
    "x" * 5000,
    "x" * 5000 + "@latest",
    "\ud800",
    "\ud800@latest",
    "é@previous",
    "T",
    "T-",
    "TZ",
    "2026-05-05T",
    "2026-13-45T99-99-99+00-00",
    "2026-05-05T05-05-05+99-99",
    "0000-00-00T00-00-00Z",
    "9999-12-31T23-59-59-23-59",
    "0h",
    "-1d",
    "1.5h",
    "nan",
    "inf",
    "٣d",
    "9" * 400 + "w",
    "9" * 5000 + "h",
    "3000000d",
    "\x00",
)


def test_odd_text_gives_a_value_or_a_typed_error(tmp_path: Path) -> None:
    (tmp_path / "store").mkdir()
    # Every function that takes text from a command line or a file name, with the errors its callers handle.
    parsers: dict[str, tuple[Callable[[str], object], tuple[type[Exception], ...]]] = {
        "parse_duration": (parse_duration, (ValueError,)),
        "parse_policy": (lambda t: retention.parse_policy(keep_last=None, keep_since=t), (ConfigError,)),
        "restore_iso": (retention.restore_iso, ()),
        "has_time_name": (lambda t: retention.has_time_name(Path(t)), ()),
        "filename_to_captured_at": (store.filename_to_captured_at, ()),
        "resolve_snapshot": (
            lambda t: resolve_snapshot(t, profile_snapshot_dir=tmp_path / "store", repo_root=tmp_path),
            (SnapshotError,),
        ),
    }
    problems = []
    for name, (parse, typed) in parsers.items():
        for text in _ODD_TEXT:
            try:
                parse(text)
            except typed:
                continue
            except Exception as exc:
                problems.append(f"{name}({text[:30]!r}): {_where(exc)}")
    assert not problems, "\n".join(problems)


def test_odd_diff_labels(ws: Workspace) -> None:
    for a, b in (("", ""), ("A=", "B="), ("=", "="), ("x", "y"), ("A=a=b", "B=<b>|`"), ("A=\n", "B=\udcff")):
        for fmt in diff_cmd._VALID_FORMATS:
            result = ws.action("diff", "--format", fmt, "--diff-labels", a, b)
            assert result.escaped is None, result
            assert result.code in (ExitCode.OK, ExitCode.USAGE), result


@pytest.mark.parametrize(("sep", "altsep"), [("/", None), ("\\", "/")])
def test_text_with_a_folder_separator_is_a_path(monkeypatch: pytest.MonkeyPatch, sep: str, altsep: str | None) -> None:
    """On each platform, a path with an `@` in it is not read as `<rsid>@<time>`."""
    monkeypatch.setattr("os.sep", sep)
    monkeypatch.setattr("os.altsep", altsep)
    for separator in filter(None, (sep, altsep)):
        for parts in (("C:", "snaps", "user@latest"), (".", "a@latest"), ("a@b", "x@previous"), ("", "x@latest")):
            token = separator.join(parts)
            assert _looks_like_path(token), token
            assert not is_time_relative_token(token), token
