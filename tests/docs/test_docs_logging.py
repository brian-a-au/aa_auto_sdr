"""The log events in the docs are the events in the code: name, level, place and extras."""

from __future__ import annotations

import ast
import functools
import re
from dataclasses import dataclass, field
from pathlib import Path

from tests.docs._markdown import ROOT, read, rel, table_rows

LOG_STYLE = ROOT / "docs" / "LOGGING_STYLE.md"
PAGES = [LOG_STYLE, ROOT / "docs" / "LOGGING.md", ROOT / "docs" / "TEMPLATE_WORKFLOW.md"]
_LEVELS = {"debug", "info", "warning", "error", "critical", "exception"}


@dataclass
class Event:
    """All places that log one event."""

    levels: set[str] = field(default_factory=set)
    extras: set[str] = field(default_factory=set)
    places: set[str] = field(default_factory=set)  # path::function


def _keys(extra: ast.expr | None, function: ast.AST) -> set[str]:
    """The keys of `extra=`: a dict there, or a variable that the function fills."""
    if isinstance(extra, ast.Dict):
        return {k.value for k in extra.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    keys = set[str]()
    if isinstance(extra, ast.Name):
        for node in ast.walk(function):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                if ast.unparse(target) == extra.id:
                    keys |= _keys(node.value, function) if isinstance(node.value, ast.Dict) else set()
                elif isinstance(target, ast.Subscript) and ast.unparse(target.value) == extra.id:
                    keys |= {ast.literal_eval(target.slice)}
    return keys


def collect(tree: ast.Module, path: str, events: dict[str, Event]) -> None:
    """Add the events that a module logs. An event is a message that starts with a name such as `run_start`."""
    for function in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for call in [n for n in ast.walk(function) if isinstance(n, ast.Call)]:
            if not (isinstance(call.func, ast.Attribute) and call.func.attr in _LEVELS and call.args):
                continue
            message = call.args[0]
            if "logger" not in ast.unparse(call.func.value).lower() or not isinstance(message, ast.Constant):
                continue
            name = re.match(r"[a-z]+(?:_[a-z]+)+(?=\s|$)", str(message.value))
            # A trace line starts with the name of its function. Those are not events.
            if name is None or name[0] in (function.name, "aa_auto_sdr"):
                continue
            event = events.setdefault(name[0], Event())
            event.levels.add("error" if call.func.attr == "exception" else call.func.attr)
            event.extras |= _keys(next((k.value for k in call.keywords if k.arg == "extra"), None), function)
            event.places.add(f"{path}::{function.name}")


@functools.cache
def events() -> dict[str, Event]:
    found: dict[str, Event] = {}
    for path in sorted((ROOT / "src").rglob("*.py")):
        collect(ast.parse(read(path)), rel(path), found)
    return found


def entries(path: Path, known: dict[str, Event]) -> list[tuple[int, str, str]]:
    """The list items and table rows that describe an event: line, event, text."""
    found, heading = [], ""
    for number, line in enumerate(read(path).split("\n"), 1):
        if line.startswith("#"):
            heading = line
        marks = r"-|\|" if path == LOG_STYLE else r"\|"  # other pages have the full facts in tables only
        entry = re.match(rf"\s*(?:{marks})\s*`([a-z]+(?:_[a-z]+)+)[` ]", line)
        if entry and entry[1] in known and not re.search(r"Appendix|vocabulary", heading):
            found.append((number, entry[1], line))
    return found


def entry_problems(event: Event, text: str, fields: set[str]) -> list[str]:
    problems = []
    named = set(re.findall(r"`(\w+)(?:=[^`]*)?`", text)) & fields
    if missing := event.extras - named:
        problems.append(f"does not name the extras {sorted(missing)}")
    if wrong := named - event.extras:
        problems.append(f"names {sorted(wrong)}, which the code does not send")
    level = re.search(r"\b(DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL)\b", text)
    if level and {"WARN": "warning"}.get(level[1], level[1].lower()) not in event.levels:
        problems.append(f"has the level {level[1]}, the code has {sorted(event.levels)}")
    # The first file that an entry names is its place. `file.py::function` is always a place.
    named_places = re.findall(r"`(?:src/aa_auto_sdr/)?([\w/]+\.py)(?:::([\w.]+))?`", text)
    for file, function in named_places[:1] + [place for place in named_places[1:] if place[1]]:
        place = f"/{file}::{function.split('.')[-1]}"
        if not any(place in f"/{p}" if function else f"/{file}::" in f"/{p}" for p in event.places):
            problems.append(f"names {file}::{function}, the code logs it in {sorted(event.places)}")
    return problems


def _fields() -> set[str]:
    return set().union(*(event.extras for event in events().values()))


def test_every_event_is_documented_as_it_is() -> None:
    assert len(events()) > 40, "the events were not found in src/"
    problems = []
    for path in PAGES:
        for number, name, text in entries(path, events()):
            problems += [
                f"{rel(path)}:{number}: `{name}` {problem}"
                for problem in entry_problems(events()[name], text.replace(f"`{name}`", "", 1), _fields())
            ]
    undocumented = sorted(set(events()) - {name for _, name, _ in entries(LOG_STYLE, events())})
    problems += [f"{rel(LOG_STYLE)}: no entry for `{name}` in the lists of events" for name in undocumented]
    assert not problems, "Correct these log events in the docs:\n" + "\n".join(problems)


def test_the_field_table_has_every_extra() -> None:
    table = read(LOG_STYLE).split("| Field | Type | When |")[1].split("\n\n")[0].strip().split("\n")
    documented = {row[0].strip("`") for row in table_rows(["| Field |", *table])}
    # All extras, also of records that are not events.
    used = set[str]()
    for path in sorted((ROOT / "src").rglob("*.py")):
        tree = ast.parse(read(path))
        for function in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for keyword in [n for n in ast.walk(function) if isinstance(n, ast.keyword) and n.arg == "extra"]:
                used |= _keys(keyword.value, function)
    assert len(used) > 40
    assert documented >= used, f"add to the field table of docs/LOGGING_STYLE.md: {sorted(used - documented)}"
    assert used >= documented, f"no record has these fields of docs/LOGGING_STYLE.md: {sorted(documented - used)}"


def test_the_number_in_a_heading_is_the_length_of_its_list() -> None:
    sections = re.findall(r"^### [^\n]*\((\d+)\)\n(.*?)(?=^#|\Z)", read(LOG_STYLE), re.MULTILINE | re.DOTALL)
    assert len(sections) > 5
    for number, body in sections:
        assert int(number) == len(re.findall(r"^- ", body, re.MULTILINE)), f"count the list again:\n{body[:200]}"


def test_a_wrong_entry_is_reported() -> None:
    found: dict[str, Event] = {}
    collect(ast.parse('def f():\n    logger.info("disk_full", extra={"path": 1, "count": 2})'), "src/a/x.py", found)
    event, fields = found["disk_full"], {"path", "count", "rsid"}
    assert not entry_problems(event, "INFO. `x.py::f`. Carries `path` and `count`.", fields)
    assert entry_problems(event, "INFO. Carries `path`.", fields)
    assert entry_problems(event, "INFO. Carries `path`, `count` and `rsid`.", fields)
    assert entry_problems(event, "DEBUG. Carries `path` and `count`.", fields)
    assert entry_problems(event, "INFO. `x.py::g`. Carries `path` and `count`.", fields)
