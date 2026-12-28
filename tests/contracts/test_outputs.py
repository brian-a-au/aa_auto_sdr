"""Everything the tool writes keeps its shape and its content, whatever Adobe sends.

The surfaces come from the source: the writer registry, the renderer modules, the
command lines of `ACTIONS`, the formats in `--help`, and the fields of the models."""

from __future__ import annotations

import csv
import dataclasses
import enum
import errno
import importlib
import inspect
import io
import json
import os
import pkgutil
import re
import shutil
import stat
import sys
import typing
import warnings
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from aa_auto_sdr.api import models
from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core.exceptions import OutputError
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.output import _template_report as template_report
from aa_auto_sdr.output import diff_renderers, registry, trending_renderers
from aa_auto_sdr.output._helpers import component_headers, stringify_cell
from aa_auto_sdr.output._template_anchors import ANCHORS
from aa_auto_sdr.output.coverage import FAMILY_HEADINGS
from aa_auto_sdr.output.diff_renderers.pr_comment import LENGTH_CAP
from aa_auto_sdr.output.writers.excel_template import ExcelTemplateWriter
from aa_auto_sdr.sdr import quality
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES, FetchOutcomeMeta, SdrDocument
from aa_auto_sdr.sdr.quality import Issue
from aa_auto_sdr.snapshot import trending
from aa_auto_sdr.snapshot.git import generate_commit_message
from aa_auto_sdr.snapshot.models import AddedRemovedItem, ComponentDiff, DiffReport, FieldDelta, ModifiedItem
from tests.contracts._harness import ACTIONS, RSID, RSID_2, Workspace, _save_captures, fake_handle, raw_suite

# --- hostile text -----------------------------------------------------------

HOSTILE: dict[str, str] = {
    "equals": "=1+1",
    "plus": "+1",
    "minus": "-1",
    "at": "@SUM(A1)",
    "tab": "\t=1",
    "leading CR": "\r=1",
    "error value": "#N/A",
    "other error value": "#DIV/0!",
    "line breaks": "a\nb\r\nc\rd",
    "blocks": "a\n\n# b\n</details>\n- c",
    "vertical tab": "a\x0bb\x0cc",
    "control characters": "a\x00\x07\x1b]0;t\x07b\x7f",
    "pipes": "a|b\\|c\\",
    "backtick": "a`b",
    "backtick runs": "``` a `` b `",
    "tags": "<b>&amp;</td></details><!-- <script>",
    "quotes": "\"a\",'b';c",
    "emoji": "😀 é 日本 العربية",
    "noncharacters": "a\ufffeb\uffffc",
    "separators": "a\u2028b\u2029c\x85d",
    "spaces": "  a  ",
    "blank": "   ",
    "wider than a column": "W" * 120,
    "long": "x" * 40_000,
}
SURROGATE = "a\ud800b"  # not valid Unicode: a UTF-8 file cannot hold it
PLAIN = "plain"

_MODEL_HINTS = typing.get_type_hints(SdrDocument)
MODELS: dict[str, type] = {f: typing.get_args(_MODEL_HINTS[f])[0] for f in COMPONENT_FAMILIES}
# The template writer sends a component to a sheet by the prefix of its ID.
ID_PREFIXES = {"dimensions": ("variables/evar", "variables/prop"), "metrics": ("metrics/event",)}


def value_for(hint: Any, text: str, n: int) -> Any:
    """A value of the annotated type that carries `text` wherever text can go."""
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if hint is str or (str in args and origin not in (dict, list, tuple)):
        return text
    if hint in (int, bool) or int in args:
        return True if hint is bool else n
    if origin is dict:
        return {f"key {text}": [text, {"n": text}], "n": n}
    if origin in (list, tuple):
        return origin([text, f"{text}{n}"]) if args[0] in (str, Any) else origin()
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return next(iter(hint))
    raise AssertionError(f"value_for() has no value for the type {hint!r}: add one, so that the new field is tested")


def build(cls: type, text: str, n: int, **fixed: Any) -> Any:
    hints = typing.get_type_hints(cls)
    return cls(**{f.name: value_for(hints[f.name], text, n) for f in dataclasses.fields(cls)} | fixed)


def component(family: str, text: str, n: int) -> Any:
    prefixes = ID_PREFIXES.get(family, (family[:3],))
    edge = text[:200]
    return build(MODELS[family], text, n, id=f"{edge if n % 2 else ''}{prefixes[n % len(prefixes)]}{n}{edge}")


def document(text: str, per_family: int = 2) -> SdrDocument:
    issue = build(Issue, text, 1).to_dict()
    return SdrDocument(
        report_suite=build(models.ReportSuite, text, 1),
        **{f: [component(f, text, n) for n in range(per_family)] for f in COMPONENT_FAMILIES},
        captured_at=datetime(2026, 1, 2, tzinfo=UTC),
        tool_version="1.2.3",
        fetch_status={"classifications": FetchOutcomeMeta("partial", text)},
        quality={"issues": [issue], "summary": {"total": 1, "verdict": "fail", "policy_threshold": "HIGH"}},
        collected_components=COMPONENT_FAMILIES,
    )


# --- reading each format back ------------------------------------------------

_BREAK = re.compile(r"\r\n|\r|\n")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_LOST = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ufffe\uffff]")
_TAG = re.compile(r"</?([a-zA-Z][\w-]*)[^>]*>|<!--")
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)", re.DOTALL)
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
Rows = dict[str, list[dict[str, Any]]]


def canon(value: Any) -> str:
    """Text without what a report may lose: the kind of line break, characters XML cannot hold, edge blanks."""
    return _LOST.sub("", _BREAK.sub("\n", stringify_cell(value))).strip()


def csv_rows(text: str) -> list[list[str]]:
    rows = list(csv.reader(io.StringIO(text, newline="")))
    assert len({len(r) for r in rows}) == 1, f"CSV rows of different lengths: {sorted({len(r) for r in rows})}"
    assert len(set(rows[0])) == len(rows[0]), f"a CSV column is there twice: {rows[0]}"
    for cell in (c for r in rows for c in r):
        assert not cell.startswith(FORMULA_START), f"a spreadsheet reads the CSV cell {cell[:40]!r} as a formula"
    return rows


def sheets(path: Path) -> dict[str, list[list[Any]]]:
    import openpyxl

    book = openpyxl.load_workbook(path)
    for ws in book:
        for cell in (c for row in ws.iter_rows() for c in row):
            assert cell.data_type not in ("f", "e"), f"{ws.title}!{cell.coordinate} is a live formula or an error cell"
    unescape = re.compile(r"_x([0-9A-Fa-f]{4})_")

    def text(value: Any) -> Any:
        return unescape.sub(lambda m: chr(int(m[1], 16)), value) if isinstance(value, str) else value

    return {ws.title: [[text(v) for v in row] for row in ws.iter_rows(values_only=True)] for ws in book}


def markdown_cell(cell: str) -> str:
    """What a GFM table cell shows. A code span counts only when it spans the whole cell."""
    cell = cell.strip().replace(r"\|", "|").replace("<br>", "\n")
    span = _CODE.match(cell)
    return span[2] if span and span.end() == len(cell) else cell


def markdown_tables(text: str) -> list[tuple[str, list[list[str]]]]:
    """(heading above, rows without the separator line) of each table, all rows as wide as the header."""
    tables: list[tuple[str, list[list[str]]]] = []
    heading, inside = "", False
    for line in _BREAK.split(text):
        if line.startswith("#"):
            heading = line.lstrip("# ")
        if line.startswith("|"):
            if not inside:
                tables.append((heading, []))
            tables[-1][1].append(re.split(r"(?<!\\)\|", line)[1:-1])
        inside = line.startswith("|")
    for heading, rows in tables:
        widths = {len(r) for r in rows}
        assert len(widths) == 1, f"the rows of the Markdown table under {heading!r} have {sorted(widths)} cells"
        assert all(set(c.strip()) <= set(":-") for c in rows[1]), f"no separator line under {heading!r}"
    return [(h, [[markdown_cell(c) for c in r] for r in [rows[0], *rows[2:]]]) for h, rows in tables]


class _Html(HTMLParser):
    VOID = frozenset({"meta", "br", "hr", "img", "link", "input"})

    def __init__(self, text: str) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.tags: list[str] = []
        self.sections: dict[str, list[list[str]]] = {}
        self._text = ""
        self._rows: list[list[str]] = []
        self.feed(text)
        self.close()
        assert not self.stack, f"HTML tags left open: {self.stack}"

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.tags.append(tag)
        if tag not in self.VOID:
            self.stack.append(tag)
        if tag in ("th", "td", "h2", "span"):
            self._text = ""
        if tag == "h2":
            self._rows = []
        if tag == "tr":
            self._rows.append([])

    def handle_endtag(self, tag: str) -> None:
        assert self.stack[-1:] == [tag], f"unbalanced </{tag}>"
        self.stack.pop()
        if tag in ("th", "td"):
            self._rows[-1].append(self._text)
        if tag in ("h2", "span") and self._heading_text():
            self.sections[self._heading_text()] = self._rows

    def _heading_text(self) -> str:
        return "" if self._text.isdigit() else self._text.strip()

    def handle_data(self, data: str) -> None:
        self._text += data
        if self.stack[-1:] == ["h2"] and data.strip():
            self.sections[data.strip()] = self._rows


def _by_heading(tables: dict[str, list[list[Any]]]) -> Rows:
    return {
        family: [dict(zip(tables[h][0], row, strict=True)) for row in tables[h][1:]]
        for family, h in FAMILY_HEADINGS.items()
    }


def read_json(paths: list[Path]) -> Rows:
    return json.loads(paths[0].read_text(encoding="utf-8"))


def read_csv(paths: list[Path]) -> Rows:
    out: Rows = {}
    for path in paths:
        family = path.name.split(".")[-2]
        if path.suffix == ".csv" and family in COMPONENT_FAMILIES:
            head, *body = csv_rows(path.read_bytes().decode("utf-8-sig"))
            # A quote in front of a formula character is the documented form of such a cell.
            cells = [[c[1:] if c.startswith("'") and c[1:].startswith(FORMULA_START) else c for c in r] for r in body]
            out[family] = [dict(zip(head, r, strict=True)) for r in cells]
    return out


def read_excel(paths: list[Path]) -> Rows:
    return _by_heading(sheets(paths[0]))


def read_html(paths: list[Path]) -> Rows:
    return _by_heading(_Html(paths[0].read_text(encoding="utf-8")).sections)


def read_markdown(paths: list[Path]) -> Rows:
    return _by_heading(dict(markdown_tables(paths[0].read_bytes().decode("utf-8"))))


def read_ossie(paths: list[Path]) -> Rows:
    model, _report = (json.loads(p.read_text(encoding="utf-8")) for p in paths)
    data = model["nonportable_extensions"][0]["data"]
    data["classifications"] = data.pop("classification_datasets")
    dataset = model["datasets"][0]

    def row(entry: dict[str, Any], **more: Any) -> dict[str, Any]:
        own = entry["nonportable_extensions"][0]["data"]
        name = entry["ai_context"]["synonyms"][0]  # the ID stands in for a blank name
        return {
            **own,
            "name": "" if canon(name) == canon(own["id"]) else name,
            "description": entry.get("description"),
            **more,
        }

    def definition(entry: dict[str, Any]) -> Any:
        return json.loads(entry["expression"]["nonportable_dialects"][0]["expression"])

    rows: Rows = {
        **{f: data[f] for f in ("segments", "virtual_report_suites", "classifications")},
        "dimensions": [row(e) for e in dataset["fields"]],
        "metrics": [row(e) for e in dataset["metrics"]],
        "calculated_metrics": [row(e, definition=definition(e)) for e in model["metrics"]],
    }
    for calculated in rows["calculated_metrics"]:
        calculated["type"] = calculated.pop("format", None)
    for segment in rows["segments"]:
        segment["definition"] = json.loads(segment["definition"])
    return rows


READERS: dict[str, Callable[[list[Path]], Rows]] = {
    "json": read_json,
    "csv": read_csv,
    "excel": read_excel,
    "html": read_html,
    "markdown": read_markdown,
    "ossie": read_ossie,
}
OTHER_WRITERS = {
    "excel-template": "test_template_fill_loses_no_component, below",
    "notion": "test_notion.py",
}
KEEP_EXACT_TEXT = frozenset({"json", "csv", "ossie"})

# "<format>: <family>.<field>" -> why this format leaves the field out.
_SUITE = "the Summary table leaves it out; the JSON and CSV files have it"
NOT_SHOWN: dict[str, str] = {
    "excel: report_suite.currency": _SUITE,
    "excel: report_suite.parent_rsid": _SUITE,
    "html: report_suite.parent_rsid": _SUITE,
    "markdown: report_suite.parent_rsid": _SUITE,
}
# Formats that leave out the derived definition columns.
NO_DERIVED_COLUMNS = {"ossie": "a reader derives them from the definition, which is there"}


def write(fmt: str, doc: SdrDocument, folder: Path) -> list[Path]:
    writer = registry.get_writer(fmt)
    return writer.write(doc, folder / f"suite{writer.extension}")


def all_text(paths: list[Path]) -> str:
    parts = [
        "\n".join(str(v) for rows in sheets(p).values() for r in rows for v in r)
        if p.suffix == ".xlsx"
        else p.read_text(encoding="utf-8")
        for p in paths
    ]
    return "\n".join(parts)


@pytest.fixture(autouse=True)
def _writers() -> None:
    registry.bootstrap()


def report(failures: list[str], rule: str) -> None:
    if failures:
        lines = [f"  {ascii(f)[1:300]}" for f in failures[:25]]
        pytest.fail("\n".join([rule, *lines, f"({len(failures)} in all)"]), pytrace=False)


# --- the writers --------------------------------------------------------------


def test_every_writer_has_a_reader() -> None:
    assert set(registry._WRITERS) == registry._CONCRETE == {*READERS, *OTHER_WRITERS}, (
        "A writer has no reader in READERS. Add one that turns its files back into rows, so these rules cover it."
    )


def compare_with_document(fmt: str, doc: SdrDocument, rows: Rows) -> Iterator[str]:
    """What the rows read back from a file lack, against the document."""
    same: Callable[[Any], str] = stringify_cell if fmt in KEEP_EXACT_TEXT else canon
    for family in COMPONENT_FAMILIES:
        items = getattr(doc, family)
        found = {same(row.get("id")): row for row in rows.get(family, [])}
        if len(rows.get(family, [])) != len(items):
            yield f"{fmt}: {family} has {len(rows.get(family, []))} rows for {len(items)} components"
        for item in items:
            row = found.get(same(item.id))
            if row is None:
                yield f"{fmt}: {family} has no row with the ID {item.id[:60]!r}"
                continue
            for field in dataclasses.fields(item):
                want, have = canon(getattr(item, field.name)), canon(row.get(field.name))
                if have != (want[:32767] if fmt == "excel" else want):
                    yield f"{fmt}: {family}.{field.name} is {have[:60]!r}, not {want[:60]!r}"


NO_CUT_WARNING = "[long] a value was cut to fit the cell of a workbook, and no warning says so"


@pytest.mark.parametrize("fmt", READERS)
def test_a_written_file_gives_back_every_value(fmt: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _open_with(monkeypatch, tmp_path, windows=True)
    failures: list[str] = []
    for label, text in HOSTILE.items():
        doc = document(text)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                rows = READERS[fmt](write(fmt, doc, tmp_path))
                failures += [f"[{label}] {f}" for f in compare_with_document(fmt, doc, rows)]
            except Exception as exc:
                failures.append(f"[{label}] {fmt}: {type(exc).__name__}: {exc}")
        if fmt == "excel" and label == "long" and not caught:
            failures.append(NO_CUT_WARNING)
    report(failures, "Each component keeps its row, its ID and its values in every format. Escape, do not drop or cut.")


def shape(text: str) -> tuple[list[str], list[str]]:
    """The first character of every line, and the tags outside code spans: what a value must not change."""
    lines = _BREAK.split(text)
    # Markdown reads code spans per block, and a table cell or a list item is a block.
    blocks = [b for line in lines for b in (re.split(r"(?<!\\)\|", line) if line.startswith("|") else [line])]
    return [line[:1] for line in lines], [
        m[0] for b in blocks for m in _TAG.finditer(_CODE.sub("", b)) if m[0] != "<br>"
    ]


def test_a_value_cannot_change_the_structure_of_a_text_report(tmp_path: Path) -> None:
    failures: list[str] = []
    plain = write("markdown", document(PLAIN), tmp_path)[0].read_text(encoding="utf-8")
    tags = _Html(write("html", document(PLAIN), tmp_path)[0].read_text(encoding="utf-8")).tags
    for label, text in HOSTILE.items():
        page = write("markdown", document(text), tmp_path)[0].read_bytes().decode("utf-8")
        if shape(page)[0] != shape(plain)[0]:
            failures.append(f"[{label}] markdown: a value starts a new line or block")
        if _Html(write("html", document(text), tmp_path)[0].read_text(encoding="utf-8")).tags != tags:
            failures.append(f"[{label}] html: a value adds or removes a tag")
    report(
        failures, "Text from Adobe is content, never markup. Pass it through the escape helpers of output/_helpers.py."
    )


@pytest.mark.parametrize("fmt", READERS)
def test_every_field_is_in_every_writer(fmt: str, tmp_path: Path) -> None:
    """A new model field, or a new family, has to reach each format or get a line in NOT_SHOWN."""
    doc = document(PLAIN)
    marks = {f.name: f"mark-{f.name}-mark" for f in dataclasses.fields(models.ReportSuite)}
    doc = dataclasses.replace(doc, report_suite=models.ReportSuite(**marks))
    paths = write(fmt, doc, tmp_path)
    rows, text = READERS[fmt](paths), all_text(paths)
    names = (
        (lambda _f, cls: [f.name for f in dataclasses.fields(cls)]) if fmt in NO_DERIVED_COLUMNS else component_headers
    )
    missing = {f"{fmt}: report_suite.{name}" for name, mark in marks.items() if mark not in text}
    for family, cls in MODELS.items():
        have = set().union(*(row.keys() for row in rows.get(family, [])))
        missing |= {f"{fmt}: {family}.{h}" for h in names(family, cls) if h not in have}
    exempt = {k for k in NOT_SHOWN if k.startswith(f"{fmt}: ")}
    assert missing == exempt, (
        f"Fields that {fmt} leaves out without a reason in NOT_SHOWN: {sorted(missing - exempt)}. "
        f"Reasons for fields that it does show, so delete them: {sorted(exempt - missing)}."
    )


def test_ossie_names_are_unique_and_the_suite_id_is_exact(tmp_path: Path) -> None:
    """Fields and metrics of a dataset share one name space, and an ID names one component."""
    text = " Suite.One "
    doc = document(text, per_family=1)
    shared = [dataclasses.replace(getattr(doc, f)[0], id=i) for f in ("dimensions", "metrics") for i in ("same/x", "x")]
    doc = dataclasses.replace(doc, dimensions=shared[:2], metrics=shared[2:])
    model, portability = (json.loads(p.read_text(encoding="utf-8")) for p in write("ossie", doc, tmp_path))
    entries = [*model["datasets"][0].get("fields", []), *model["datasets"][0].get("metrics", [])]
    names = [e["name"] for e in entries]
    ids = [e["nonportable_extensions"][0]["data"]["id"] for e in entries]
    assert len(set(names)) == len(names), f"two entries of one dataset share a name: {names}"
    assert len(set(ids)) == len(ids), f"two entries of one dataset share an ID: {ids}"
    reported = {c["component_id"] for c in portability["components"]}
    assert {i.id for i in shared} <= reported, "a component is in neither the model nor the report"
    assert model["nonportable_extensions"][0]["data"]["id"] == portability["instance_id"] == text


# --- the template writer --------------------------------------------------------


def template(path: Path, headers: dict[str, list[str]], *, seeded: str | None = None, merged: bool = False) -> Path:
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Glossary"
    for anchor in ANCHORS.values():
        ws = book.create_sheet(anchor.sheet_name)
        ws["B4"] = anchor.section_title
        for col, header in enumerate([anchor.id_marker, *headers.get(anchor.sheet_name, [])], start=2):
            ws.cell(row=6, column=col, value=header)
        if seeded:
            ws.cell(row=7, column=3, value=seeded)
        if merged:
            ws.merge_cells("D7:E7")
    book.save(path)
    return path


def fill(source: Path, doc: SdrDocument) -> dict[str, list[list[Any]]]:
    writer = ExcelTemplateWriter()
    writer.template_path = source
    return sheets(writer.write(doc, source.with_name("filled.xlsx"))[0])


def coverage_of(book: dict[str, list[list[Any]]]) -> dict[str, dict[str, Any]]:
    rows = book[template_report.COVERAGE_SHEET]
    start = next(i for i, r in enumerate(rows) if r[0] == template_report._SHEET_HEADERS[0])
    names = {a.sheet_name for a in ANCHORS.values()}
    return {r[0]: dict(zip(template_report._SHEET_HEADERS, r, strict=False)) for r in rows[start:] if r[0] in names}


def test_template_fill_loses_no_component(tmp_path: Path) -> None:
    doc = document(PLAIN, per_family=130)
    # A template with only the ID marker names every column the writer can fill.
    bare = coverage_of(fill(template(tmp_path / "bare.xlsx", {}), doc))
    columns = {name: row["Missing Columns"].split(", ") for name, row in bare.items()}
    assert all(columns.values())
    expected = sum(len(getattr(doc, f)) for f in template_report.TEMPLATE_SHEETS_BY_FAMILY)
    widest = max(map(len, columns.values()))
    subsets = [columns, {}]
    subsets += [{s: c[i : i + 1] for s, c in columns.items()} for i in range(widest)]
    subsets += [{s: c[:i] + c[i + 1 :] for s, c in columns.items()} for i in range(widest)]
    failures: list[str] = []
    for headers in subsets:
        book = fill(template(tmp_path / "t.xlsx", headers), doc)
        overflow = [r[0] for r in book.get(template_report.OVERFLOW_SHEET, [])[1:]]
        total = 0
        for sheet, row in coverage_of(book).items():
            filled = sum(any(v not in (None, "") for v in r) for r in book[sheet][6:])
            total += filled + overflow.count(sheet)
            if filled + overflow.count(sheet) != row["Components"]:
                failures.append(
                    f"{sheet} with {headers.get(sheet)}: {filled} rows and {overflow.count(sheet)} overflow"
                )
        if total != expected:
            failures.append(f"{total} of {expected} components are in the workbook with the headers {headers}")
    report(failures, "Each component is in its template sheet or in the Overflow sheet, whatever headers are left.")


def test_template_fill_keeps_hostile_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _open_with(monkeypatch, tmp_path, windows=True)
    doc = document(PLAIN)
    bare = coverage_of(fill(template(tmp_path / "bare.xlsx", {}), doc))
    columns = {name: row["Missing Columns"].split(", ") for name, row in bare.items()}
    failures: list[str] = []
    for label, text in HOSTILE.items():
        doc = document(text)
        source = template(tmp_path / "t.xlsx", columns, seeded=canon(doc.dimensions[0].id.split("/", 1)[1]))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            book = fill(source, doc)
        if label == "long" and not caught:
            failures.append(NO_CUT_WARNING)
        cells = {canon(v) for name in {**columns, "Glossary": 0} for r in book[name] for v in r if v is not None}
        if canon(text)[:32767] not in cells:
            failures.append(f"[{label}] the name is not in the workbook")
    report(failures, "The template writer stores text from Adobe as text.")
    with pytest.raises(OutputError):
        fill(template(tmp_path / "merged.xlsx", columns, merged=True, seeded="evar0plain"), document(PLAIN))


# --- file properties ------------------------------------------------------------


class _FullDisk(io.FileIO):
    """A file on a full disk: the first write stores a part, then the system refuses."""

    refused = False

    def write(self, data: Any, /) -> int:
        if self.refused:  # the clean-up after the error, e.g. of a ZIP file
            return len(data)
        self.refused = True
        super().write(bytes(data)[:7])
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), self.name)


def _open_with(
    monkeypatch: pytest.MonkeyPatch, root: Path, *, full: bool = False, windows: bool = False
) -> pytest.MonkeyPatch:
    """Change how files under `root` open for writing: on a full disk, or with the text defaults of Windows."""
    real = io.open

    def opened(
        file: Any, mode: str = "r", buffering: int = -1, encoding: Any = None, errors: Any = None, newline: Any = None,
        closefd: bool = True, opener: Any = None,
    ) -> Any:  # fmt: skip
        # A number is an open descriptor, from mkstemp().
        inside = isinstance(file, int) or os.path.realpath(file).startswith(os.path.realpath(root))
        writes = bool(set(mode) & set("wax+"))
        if windows and "b" not in mode and encoding in (None, "locale"):
            encoding = "cp1252"
        if windows and "b" not in mode and writes and newline is None:
            newline = "\r\n"
        if not (full and writes and inside):
            return real(file, mode, buffering, encoding, errors, newline, closefd, opener)
        raw = _FullDisk(file, re.sub("[bt]", "", mode), closefd=closefd)
        buffered = io.BufferedRandom(raw) if "+" in mode else io.BufferedWriter(raw)
        return buffered if "b" in mode else io.TextIOWrapper(buffered, encoding, errors, newline)

    monkeypatch.setattr(io, "open", opened)
    monkeypatch.setattr("builtins.open", opened)
    return monkeypatch


def _lock_open_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse to delete or move a file that is still open, as Windows does."""
    real_open, handles = io.open, []

    def opened(file: Any, *args: Any, **kwargs: Any) -> Any:
        handle = real_open(file, *args, **kwargs)
        if not isinstance(file, int):
            handles.append((os.path.realpath(file), handle))
        return handle

    def locked(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any, *args: Any, **kwargs: Any) -> Any:
            if any(name == os.path.realpath(path) and not handle.closed for name, handle in handles):
                raise PermissionError(errno.EACCES, "used by another process", os.fspath(path))
            return real(path, *args, **kwargs)

        return call

    monkeypatch.setattr(io, "open", opened)
    monkeypatch.setattr("builtins.open", opened)
    for name in ("unlink", "remove", "replace", "rename"):
        monkeypatch.setattr(os, name, locked(getattr(os, name)))


FILE_WRITERS = [*READERS, "excel-template"]
# What a rewrite may change: the time of the write.
_CLOCK = re.compile(rb'"generated_at": "[^"]*"')


def configured(fmt: str, folder: Path) -> str:
    if fmt == "excel-template":
        writer = registry.get_writer_as(fmt, ExcelTemplateWriter)
        writer.template_path = template(folder / "template.xlsx", {"eVars": ["Analytics Variable", "Variable Name"]})
    return fmt


def contents(folder: Path) -> dict[str, Any]:
    """Every file under `folder`, with the clock left out."""
    out: dict[str, Any] = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        if path.suffix == ".xlsx":
            with zipfile.ZipFile(path) as book:
                out[path.name] = {n: book.read(n) for n in book.namelist() if n != "docProps/core.xml"}
        else:
            out[path.name] = _CLOCK.sub(b"", path.read_bytes())
    return out


def reordered(value: Any) -> Any:
    """The same data with its dict keys in the opposite order."""
    if isinstance(value, dict):
        return {k: reordered(v) for k, v in reversed(value.items())}
    return [reordered(v) for v in value] if isinstance(value, list) else value


@pytest.mark.parametrize("fmt", FILE_WRITERS)
def test_the_same_input_gives_the_same_bytes(fmt: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    doc = document(HOSTILE["emoji"])
    write(configured(fmt, tmp_path), doc, out)
    first = contents(out)
    families = {
        f: [
            dataclasses.replace(i, **{n.name: reordered(getattr(i, n.name)) for n in dataclasses.fields(i)})
            for i in getattr(doc, f)
        ]
        for f in COMPONENT_FAMILIES
    }
    write(fmt, dataclasses.replace(doc, **families), out)
    assert contents(out) == first, f"{fmt} depends on the order of keys, or on the time. Sort the keys."


@pytest.mark.parametrize("fmt", FILE_WRITERS)
def test_a_rewrite_keeps_the_mode_of_the_file(fmt: str, tmp_path: Path) -> None:
    if os.name == "nt":
        return  # Windows has no POSIX file modes
    paths = write(configured(fmt, tmp_path), document(PLAIN), tmp_path / "out")
    for path in paths:
        path.chmod(0o640)
    write(fmt, document(PLAIN), tmp_path / "out")
    changed = {p.name: oct(stat.S_IMODE(p.stat().st_mode)) for p in paths if stat.S_IMODE(p.stat().st_mode) != 0o640}
    assert not changed, f"{fmt} gave a rewritten file a new mode: {changed}. Write it through core/atomic_io.py."


@pytest.mark.parametrize("fault", ["full disk", "no replace", "bad text"])
@pytest.mark.parametrize("fmt", FILE_WRITERS)
def test_a_failed_write_leaves_the_old_files(
    fmt: str, fault: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    write(configured(fmt, tmp_path), document(PLAIN), out)
    before = contents(out)

    def refuse(*_args: Any) -> None:
        raise PermissionError(errno.EACCES, "refused")

    with monkeypatch.context() as patch:
        doc = document("new")
        if fault == "full disk":
            _open_with(patch, out, full=True)
        elif fault == "no replace":
            patch.setattr(os, "replace", refuse)
        else:
            doc = document(SURROGATE)
        _lock_open_files(patch)
        # pipeline/single.py turns these three into exit 15. Any other type is a traceback for the user.
        try:
            paths = write(fmt, doc, out)
        except (OutputError, OSError, ValueError):
            pass
        else:
            assert fault == "bad text", f"{fmt} did not notice the fault ({fault})"
            all_text(paths)  # stored without the character that is not valid, and the file opens
            return
    after = contents(out)
    if fmt == "csv" and fault == "no replace":  # documented: no manifest means the bundle is not complete
        before.pop(next(n for n in before if n.endswith("_manifest.json")))
    assert after == before, (
        f"After a failed write ({fault}), {fmt} left other files than before: "
        f"{sorted(after.keys() ^ before.keys()) or 'changed content'}. Write to a staging file, then replace."
    )


# --- diff and trending renderers ---------------------------------------------------


def renderers(package: Any) -> dict[str, Callable[..., str]]:
    """Every public `render_*` function of a renderer package."""
    out: dict[str, Callable[..., str]] = {}
    for info in pkgutil.iter_modules(package.__path__):
        if not info.name.startswith("_"):
            module = importlib.import_module(f"{package.__name__}.{info.name}")
            found = [f for n, f in vars(module).items() if n.startswith("render_") and f.__module__ == module.__name__]
            assert len(found) == 1, f"{module.__name__} should hold one render_* function"
            out[info.name] = found[0]
    assert out
    return out


def modes(render: Callable[..., str]) -> Iterator[dict[str, bool]]:
    """The default mode, and each on/off option of the renderer by itself."""
    yield {}
    for name, parameter in inspect.signature(render).parameters.items():
        if parameter.default is False:
            yield {name: True}


def diff_report(text: str, per_family: int = 1, kinds: str = "arm") -> DiffReport:
    def ids(kind: str, family: str) -> list[str]:
        return [f"{kind}-{family}-{n}" for n in range(per_family)] if kind in kinds else []

    def deltas(cls: type, name: str, key: str = "") -> list[FieldDelta]:
        return [
            FieldDelta(f"{f.name}{key}", f"{text}old-{name}.{f.name}", f"{text}new-{name}.{f.name}")
            for f in _changing(cls)
        ]

    components = [
        ComponentDiff(
            family,
            added=[AddedRemovedItem(i, f"{text}name of {i}") for i in ids("a", family)],
            removed=[AddedRemovedItem(i, f"{text}name of {i}") for i in ids("r", family)],
            modified=[ModifiedItem(i, f"{text}name of {i}", deltas(cls, family, text)) for i in ids("m", family)],
        )
        for family, cls in MODELS.items()
    ]
    settings = deltas(models.ReportSuite, "suite")
    when = "2026-01-02T00:00:00+00:00"
    return DiffReport(
        RSID, RSID, when, when, "1", "1", settings, components, settings_changes=len(settings)
    )  # fmt: skip


def _changing(cls: type) -> list[Any]:
    return [f for f in dataclasses.fields(cls) if f.name not in ("id", "rsid")]


@pytest.mark.parametrize("name", renderers(diff_renderers))
def test_every_diff_renderer_shows_every_change(name: str) -> None:
    diff = diff_report("")
    wanted = {i for c in diff.components for k in (c.added, c.removed, c.modified) for x in k for i in (x.id, x.name)}
    changes = [*diff.report_suite_deltas, *(d for c in diff.components for m in c.modified for d in m.deltas)]
    wanted |= {v for d in changes for v in (d.field, d.before, d.after)}
    render = renderers(diff_renderers)[name]
    for mode in modes(render):
        shown = render(diff, **mode)
        lost = sorted(w for w in wanted if w not in shown)
        if mode != {"summary": True}:
            assert not lost, f"{name} {mode} leaves out {lost[:8]} ({len(lost)} in all)"
        assert all(f.name in shown for f in _changing(models.ReportSuite)), f"{name} {mode}: settings are missing"
    for family in COMPONENT_FAMILIES:
        hidden = [
            dataclasses.replace(c, suppressed=c.component_type == family, suppression_reason="because-of-this")
            for c in diff.components
        ]
        for mode in modes(render):
            shown = render(dataclasses.replace(diff, components=hidden), **mode)
            assert "because-of-this" in shown, f"{name} {mode} does not say that {family} was not compared"


def trend(text: str) -> trending.TrendingReport:
    counts = {f: 101 + n for n, f in enumerate(COMPONENT_FAMILIES)}
    deltas = {f: trending.LifecycleDelta(added=1) for f in COMPONENT_FAMILIES}
    now = datetime(2026, 1, 2, tzinfo=UTC)
    point = trending.SnapshotPoint(now, "1", trending.ComponentCounts(**counts), deltas, 1)
    drift = trending.DriftSummary(6, 0.5, "metrics", {f: 201 + n for n, f in enumerate(COMPONENT_FAMILIES)}, 1)
    return trending.TrendingReport(RSID, text, trending.WindowSpec("30d", now - timedelta(30), now), [point], drift)


@pytest.mark.parametrize("name", renderers(trending_renderers))
def test_every_trending_renderer_shows_every_family(name: str) -> None:
    shown = renderers(trending_renderers)[name]([trend(PLAIN)])
    missing = [n for base in (101, 201) for n in range(base, base + len(COMPONENT_FAMILIES)) if str(n) not in shown]
    assert not missing, f"{name} leaves out the count or the churn of a family (values {missing})"


def test_a_value_cannot_change_the_structure_of_a_rendered_diff() -> None:
    failures: list[str] = []
    cases = [(f"diff {n}", r, diff_report) for n, r in renderers(diff_renderers).items()]
    cases += [(f"trending {n}", r, lambda t: [trend(t)]) for n, r in renderers(trending_renderers).items()]
    for name, render, make in cases:
        for mode in modes(render):
            expected = render(make(PLAIN), **mode)
            for label, text in HOSTILE.items():
                shown = render(make(text), **mode)
                if name.endswith("json"):
                    json.loads(shown)
                elif name.endswith("console"):
                    if len(shown.splitlines()) != len(expected.splitlines()) or _CONTROL.search(shown):
                        failures.append(f"[{label}] {name} {mode}: a value adds a line or a control character")
                elif "truncated" in shown:
                    pass  # over the length cap: the next test covers it
                elif shape(shown)[0] != shape(expected)[0]:
                    failures.append(f"[{label}] {name} {mode}: a value starts a new line or block")
                elif "pr_comment" in name and shape(shown)[1] != shape(expected)[1]:
                    failures.append(f"[{label}] {name} {mode}: a value adds or closes an HTML tag")
                if not name.endswith(("json", "console")):
                    markdown_tables(shown)
    report(
        failures, "Text from Adobe is content, never markup. Pass it through the escape helpers of output/_helpers.py."
    )


def test_pr_comment_fits_the_cap_and_shows_a_change() -> None:
    render = renderers(diff_renderers)["pr_comment"]
    failures: list[str] = []
    for kinds in ("a", "r", "m", "ar", "arm"):
        for per_family, text in [(1, "x"), (40, "x"), (300, "x"), (3000, "x"), (1, "x" * 70_000), (30, "`<b>" * 900)]:
            shown = render(diff_report(text, per_family, kinds))
            label = f"{kinds}, {per_family} per family, names of {len(text)}: "
            if len(shown) > LENGTH_CAP:
                failures.append(f"{label}{len(shown)} characters")
            if shown.count("<details>") != shown.count("</details>"):
                failures.append(f"{label}a <details> block is left open")
            if not any(f"`{k}-{f}-0`" in shown for k in kinds for f in COMPONENT_FAMILIES):
                failures.append(f"{label}no changed component is shown")
    report(failures, f"A PR comment is at most {LENGTH_CAP} characters, closes its blocks, and shows what changed.")


def test_the_commit_message_names_every_family() -> None:
    summary = {"by_type": {f: {"added": 1, "removed": 2, "modified": 3} for f in COMPONENT_FAMILIES}}
    message = generate_commit_message(rsid="r" * 100, captured_at="2026", change_summary=summary, watch_cycle=1)
    subject, blank, *body = message.splitlines()
    assert len(subject) <= 72
    assert not blank
    for family in COMPONENT_FAMILIES:
        assert any(re.fullmatch(rf"{family}:\s+\+1 -2 ~3", line) for line in body), (
            f"no line for {family} in:\n{message}"
        )


# --- every command -----------------------------------------------------------------

FORMATS = sorted(
    {
        name
        for a in build_parser()._actions
        if a.dest == "format"
        for group in re.findall(r"[a-z-]+(?:\|[a-z-]+)+", a.help or "")
        for name in group.split("|")
    }
    | registry._CONCRETE - {"notion"}
)
CONSOLE_FORMATS = (None, "console", "table")
LISTINGS = [
    n for n, a in ACTIONS.items() if a.client and not a.generates and n not in ("watch", "interactive", "profile_test")
]
# Commands that write no text from Adobe, or that need an answer or a server.
NO_SUITE_TEXT = frozenset(n for n, a in ACTIONS.items() if a.notion or n.startswith("profile_")) | {
    "interactive", "exit_codes", "explain_exit_code", "completion", "notion_print_database_schema",
    "show_config", "config_status", "validate_config", "sample_config", "prune_snapshots",
}  # fmt: skip


class _Stream(io.TextIOWrapper):
    """A stdout with the text defaults of Windows, or a UTF-8 terminal."""

    def __init__(self, *, windows: bool, tty: bool) -> None:
        super().__init__(io.BytesIO(), encoding="cp1252" if windows else "utf-8", newline="\r\n" if windows else "")
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty

    def getvalue(self) -> str:
        self.flush()
        return self.buffer.getvalue().decode(self.encoding)


# The writers get the full length above. Here it only costs time.
SHORT_HOSTILE = [text[:500] for text in HOSTILE.values()]


def use_suites(ws: Workspace, texts: list[str], suite_names: list[str]) -> list[str]:
    """Give the stubbed Adobe client one suite per name, whose components carry `texts`. Returns the suite IDs."""

    def filled(value: Any, text: str) -> Any:
        if isinstance(value, str):
            return text
        return [filled(v, text) for v in value] if isinstance(value, list) else value

    suites = []
    for n, name in enumerate(suite_names):
        suite = raw_suite([RSID, RSID_2, "suite." + "long" * 12][n])
        suite["report_suite"]["name"] = name
        for family, rows in suite.items():
            if isinstance(rows, list):
                suite[family] = [
                    {k: v if k in ("rsid", "parentRsid", "definition") else filled(v, t) for k, v in rows[0].items()}
                    | {"id": f"{rows[0]['id']}-{i:03}-"}
                    for i, t in enumerate(texts)
                ]
        suites.append(suite)
    for name, child in fake_handle(suites)._mock_children.items():
        getattr(ws.handle, name).side_effect = child.side_effect
    shutil.rmtree(ws.home / ".aa" / "orgs" / "default", ignore_errors=True)
    _save_captures(ws, ws.root.parent / "again")
    return [s["report_suite"]["rsid"] for s in suites]


def files_under(folder: Path) -> dict[Path, int]:
    return {p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()}


def check_file(path: Path, *, private: bool) -> None:
    """The rules for a file, by its suffix."""
    if os.name != "nt":
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode == (0o600 if private else 0o644), f"the mode is {oct(mode)} under umask 022"
    if path.suffix == ".xlsx":
        sheets(path)
        return
    data = path.read_bytes()
    text = data.decode("utf-8-sig")
    assert "\x1b[" not in text, "the file holds color codes"
    if path.suffix == ".json":
        json.loads(text)
    elif path.suffix == ".csv":
        assert "\r\r" not in text, "line breaks are doubled: open a CSV file with newline=''"
        csv_rows(text)
    elif path.suffix == ".md":
        markdown_tables(text)
    elif path.suffix == ".html":
        _Html(text)
    else:
        assert path.suffix in (".log", ".txt"), "no rule for this suffix: add one to check_file()"


def check_stdout(text: str, fmt: str | None) -> None:
    if fmt == "json":
        json.loads(text)
    elif fmt == "csv":
        assert "\r\r" not in text, "line breaks are doubled on a stdout that translates them"
        csv_rows(text.replace("\r\n", "\n"))
    elif fmt in ("markdown", "pr-comment"):
        markdown_tables(text)
    else:
        assert fmt in CONSOLE_FORMATS, f"no rule for the format {fmt!r}: add one to check_stdout()"
        assert not _CONTROL.search(text.replace("\r\n", "\n")), "a control character reaches the terminal"


def command_lines(ws: Workspace, out: Path) -> Iterator[tuple[str, str | None, list[str]]]:
    """Each command that shows text from Adobe, in each format, to stdout and to a file under `out`."""
    book = template(ws.root.parent / "template.xlsx", {"eVars": ["Analytics Variable", "Variable Name"]})
    # No name follows this policy, so the quality reports show them all.
    policy = ws.root.parent / "policy.json"
    naming = {
        family: {"pattern": "no such name"} for family in COMPONENT_FAMILIES if family in quality.COMPONENT_FAMILIES
    }
    policy.write_text(json.dumps({"naming": naming}), encoding="utf-8")
    for name, action in ACTIONS.items():
        if name in NO_SUITE_TEXT:
            continue
        for fmt in [None, *FORMATS]:
            argv = ws.argv(name, *(["--format", fmt] if fmt else []))
            if action.generates:
                reports = [
                    "--quality-policy",
                    str(policy),
                    "--quality-report",
                    "json" if name == "batch" else "csv",
                    "--run-summary-json",
                    str(out / "run.json"),
                ]
                sheet = ["--template", str(book)] if fmt == "excel-template" else []
                yield name, fmt, [*argv, *reports, *sheet, "--output-dir", str(out)]
                if fmt == "json" and name == "generate":
                    yield name, fmt, [*argv, *reports[-2:], "--output", "-"]
            elif name == "render_from":
                yield name, fmt, [*argv, "--output-dir", str(out)]
            else:
                yield name, fmt, argv
                suffix = {"json": ".json", "csv": ".csv", "markdown": ".md", "pr-comment": ".md"}.get(fmt or "", ".txt")
                yield name, fmt, [*argv, "--output", str(out / f"{name}{suffix}")]


def test_every_command_writes_well_formed_output(ws: Workspace) -> None:
    """Hostile names, the text defaults of Windows, a terminal, and umask 022, all in one sweep."""
    use_suites(ws, SHORT_HOSTILE, ["=a|`</details>\r\n\x07<b>", "#N/A\n" + "W" * 60])
    _open_with(ws.monkeypatch, ws.root, windows=True)
    failures: list[str] = []
    worked: set[tuple[str, str | None]] = set()
    old_umask = os.umask(0o022)
    try:
        for name, fmt, argv in command_lines(ws, ws.root / "out"):
            before = files_under(ws.root.parent)
            to_stdout = argv[-2:-1] not in (["--output"], ["--output-dir"]) or argv[-1] == "-"
            result = ws.run(argv, stdout=_Stream(windows=True, tty=not to_stdout))
            label = f"{name} --format {fmt}{'' if to_stdout else ' to a file'}"
            if result.escaped is not None or result.code == 1:
                failures.append(f"{label}: {type(result.escaped).__name__}: {result.escaped} (exit {result.code})")
            if "codec can't" in result.out + result.err:
                failures.append(
                    f"{label}: the text encoding of the system is used: open the file with encoding='utf-8'"
                )
            if result.code != 0:
                continue  # the command does not have this format
            worked.add((name, fmt))
            try:
                if to_stdout and name != "watch":
                    check_stdout(result.out, fmt or ("json" if name == "sample_config" else None))
            except Exception as exc:
                failures.append(f"{label}: stdout: {type(exc).__name__}: {exc}")
            for path, when in files_under(ws.root.parent).items():
                if before.get(path) != when:
                    try:
                        check_file(path, private=".aa" in path.parts)
                    except Exception as exc:
                        failures.append(f"{label}: {path.name}: {type(exc).__name__}: {exc}")
    finally:
        os.umask(old_umask)
    report(failures, "What a command prints or saves parses in its own format, on every platform.")
    audits = [p.read_text(encoding="utf-8") for p in (ws.root / "out").glob("quality_report_*.csv")]
    assert any("日本" in audit for audit in audits), (
        "the quality report does not show the hostile names, so it is not tested here"
    )
    silent = {n for n in ACTIONS if n not in NO_SUITE_TEXT} - {n for n, _ in worked}
    unused = set(FORMATS) - {f for _, f in worked}
    assert not silent, f"never succeeded: the commands {sorted(silent)}"
    assert not unused, f"never succeeded: the formats {sorted(unused)}"


def test_every_listing_keeps_one_aligned_line_per_record(ws: Workspace) -> None:
    """Names of any length or content: one line per record, and equal counts end in the same column."""
    names = ["Same", "same", "a\nb\x0bc\x1b]0;" + "W" * 60]
    rsids = use_suites(ws, SHORT_HOSTILE, names)
    failures: list[str] = []
    fields = {frozenset(f.name for f in dataclasses.fields(c)) for c in vars(models).values() if inspect.isclass(c)
              and dataclasses.is_dataclass(c)}  # fmt: skip
    for name in [*LISTINGS, "list_snapshots"]:
        takes_suite = RSID in ACTIONS[name].argv
        if name in ("stats", "inventory_summary"):
            argv = [ACTIONS[name].argv[0], *rsids]
        else:  # the name matches two suites
            argv = ["Same" if t == RSID else t for t in ws.argv(name)]
        records = json.loads(ws.run([*argv, "--format", "json"]).out)
        records = records["per_rsid"] if isinstance(records, dict) else records
        assert records, name
        if name.startswith("list_") and name != "list_snapshots":
            for row in records:
                if {*row} not in fields and {*row} - {"rsid"} not in fields:
                    failures.append(f"{name}: the JSON row has the keys {sorted(row)}, which fit no model")
                    break
        table = ws.run(argv).out.splitlines()
        keys = sorted({str(r.get("id") or r["rsid"]) for r in records})
        lines = [line for line in table if any(k in line for k in keys)]
        if len(lines) != len(records):
            failures.append(f"{name}: {len(lines)} table lines for {len(records)} records")
        if len({len(line) for line in lines}) != 1 and name != "list_snapshots":
            failures.append(f"{name}: a long value pushes the next columns out of line")
        table = ws.run([*argv, "--format", "csv"])
        if table.code == 0:
            rows = csv_rows(table.out)
            total = sum(r[0] == "TOTAL" for r in rows)
            if len(rows) - 1 - total != len(records):
                failures.append(f"{name}: {len(rows) - 1 - total} CSV rows for {len(records)} records")
        assert takes_suite or len(records) >= len(rsids) or name == "list_snapshots", name
    report(failures, "Size each column to its longest value, and pass values through one_line().")


def test_text_that_is_not_unicode_is_a_typed_failure(ws: Workspace) -> None:
    use_suites(ws, [PLAIN], [PLAIN])
    # A saved file can hold the character too: JSON writes it as an escape.
    for path in {Path(p) for key, p in ws.files.items() if key.startswith(("snap", "sdr"))}:
        path.write_text(path.read_text(encoding="utf-8").replace(PLAIN, "a\\ud800b"), encoding="utf-8")
    broken = raw_suite()
    broken["metrics"][0]["name"] = broken["segments"][0]["name"] = SURROGATE
    broken["dimensions"][0]["name"] = SURROGATE
    good = raw_suite(RSID_2)
    for name, child in fake_handle([broken, good])._mock_children.items():
        getattr(ws.handle, name).side_effect = child.side_effect
    failures: list[str] = []
    out = ws.root / "out"
    for name, fmt, argv in command_lines(ws, out):
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        result = ws.run(argv, stdout=_Stream(windows=False, tty=False))
        if result.escaped is not None or result.code == 1:
            failures.append(f"{name} --format {fmt}: {type(result.escaped).__name__}: {result.escaped}")
        if name in ("batch", "auto_batch") and result.code == ExitCode.PARTIAL_SUCCESS:
            assert list(out.glob(f"{RSID_2}*")), f"{name} --format {fmt}: the good suite has no file"
    report(
        failures, "A value that a format cannot hold ends in OutputError (exit 15) for that suite, not in a traceback."
    )


def test_a_full_disk_is_a_typed_failure_that_names_the_file(ws: Workspace) -> None:
    failures: list[str] = []
    refused: set[str] = set()
    full = ws.root / "full"
    full.mkdir()
    runs = [r for r in command_lines(ws, full) if "--output" in r[2] or "--output-dir" in r[2]]
    # Then the same with only the run summary on the full disk.
    summary = ["--format", "json", "--output-dir", "good", "--run-summary-json", str(full / "run.json")]
    runs += [(f"{n}, run summary", None, ws.argv(n, *summary)) for n, a in ACTIONS.items() if a.generates]
    _open_with(ws.monkeypatch, full, full=True)
    for name, fmt, argv in runs:
        result = ws.run(argv)
        label = f"{name} --format {fmt}"
        if result.escaped is not None or result.code == 1:
            failures.append(f"{label}: {type(result.escaped).__name__}: {result.escaped} (exit {result.code})")
        elif os.strerror(errno.ENOSPC) in result.err:
            refused.add(name)
            if result.code not in (ExitCode.OUTPUT, ExitCode.PARTIAL_SUCCESS):
                failures.append(f"{label}: the write failed and the exit code is {result.code}")
            if hidden := re.search(r"[/\\]\.[^/\\\s]*\.[^/\\\s]+", result.err.replace("/.aa/", "/")):
                failures.append(f"{label}: the message names the staging file {hidden[0]}, not the file of the user")
            if str(full) not in result.err:
                failures.append(f"{label}: the message does not name the file")
        elif result.code == 0 and (not result.out or "wrote" in result.out):  # else the command has no --output
            failures.append(f"{label}: exit code 0 on a full disk")
        if left := [p.name for p in files_under(full)]:
            failures.append(f"{label}: leaves {left} behind")
            shutil.rmtree(full)
            full.mkdir()
    report(failures, "A failed write is exit 15 with the path that the user gave, and it leaves no file.")
    assert {"generate", "batch", "render_from", "diff", "trending_window", "list_metrics"} <= refused


@pytest.mark.parametrize("error", [OutputError, OSError, ValueError])
def test_an_error_of_a_writer_is_a_typed_exit_in_every_command(ws: Workspace, error: type[Exception]) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> list[Path]:
        raise error("planted")

    ws.monkeypatch.setattr(type(registry.get_writer("json")), "write", refuse)
    failures: list[str] = []
    for name in [n for n, a in ACTIONS.items() if a.generates or n == "render_from"]:
        result = ws.action(name, "--format", "json", "--output-dir", "out")
        if result.escaped is not None or result.code != ExitCode.OUTPUT or "planted" not in result.out + result.err:
            failures.append(f"{name}: exit {result.code}, {type(result.escaped).__name__} escapes")
    report(failures, "A command that calls a writer catches OutputError, OSError and ValueError, and exits 15.")


def test_run_summary_fills_every_field(ws: Workspace) -> None:
    """A field that is empty after a run that uses every feature is a field nobody sets."""
    empty_by_design = {
        "error": "the run worked",
        "profile": "no --profile",
        "sampled": "no --sample",
        "sample_size": "no --sample",
        "sample_seed": "no --sample",
        "sample_strategy": "no --sample",
        "total_available": "no --sample",
        "timings": "no --show-timings",
    }
    options = ["--format", "json", "--snapshot", "--quality-report", "json", "--fail-on-quality", "CRITICAL"]
    seen: set[str] = set()
    for name in ("generate", "batch"):
        result = ws.action(name, *options, "--run-summary-json", "run.json")
        assert result.code in (ExitCode.OK, ExitCode.QUALITY), result
        summary = json.loads((ws.root / "run.json").read_text(encoding="utf-8"))
        rows = [summary, *summary["rsids"]]
        empty = {k for row in rows for k, v in row.items() if v in (None, "", [], 0) and k != "duration_seconds"}
        assert empty <= set(empty_by_design), f"{name}: never set in the run summary: {empty - set(empty_by_design)}"
        seen |= empty
    assert seen == set(empty_by_design), f"no longer empty, so delete the reason: {set(empty_by_design) - seen}"


# --- the checks can fail --------------------------------------------------------------


def test_the_readers_report_planted_faults(tmp_path: Path) -> None:
    doc = document(PLAIN)
    rows = read_json(write("json", doc, tmp_path))
    rows["metrics"] = rows["metrics"][1:]
    del rows["segments"][0]["description"]
    found = list(compare_with_document("json", doc, rows))
    assert any("metrics has 1 rows" in f for f in found)
    assert any("segments.description" in f for f in found)
    for bad in ("a,b\r\n1\r\n", "a,a\r\n1,2\r\n", "a,b\r\n=1,2\r\n"):
        with pytest.raises(AssertionError):
            csv_rows(bad)
    for bad in ("| a | b |\n|---|---|\n| 1 |\n",):
        with pytest.raises(AssertionError):
            markdown_tables(bad)
    for bad in ("<p><b></p>", "<p>"):
        with pytest.raises(AssertionError):
            _Html(bad)
    assert markdown_cell('`{"a": "`"}`') != '{"a": "`"}'
    assert shape("a\rb") != shape("a b")
    path = tmp_path / "planted.xlsx"
    from openpyxl import Workbook

    book = Workbook()
    book.active["A1"] = "=1+1"
    book.save(path)
    with pytest.raises(AssertionError):
        sheets(path)
    assert sys.modules[__name__].NOT_SHOWN


# --- file names --------------------------------------------------------------


def bad_on_windows(name: str) -> bool:
    """Windows refuses such a name, or, for a colon, puts the text where no folder listing shows it."""
    stem = name.split(".")[0].upper()
    device = stem in {"CON", "PRN", "AUX", "NUL"} or (stem[:3] in {"COM", "LPT"} and stem[3:].isdigit())
    return device or name != name.rstrip(". ") or any(c in '<>:"/\\|?*' or c < " " for c in name)


@pytest.mark.parametrize("name", ["re:port|<suite>?*", 'a "quoted" \\ name / part', "tab\tand\nline", "NUL"])
def test_a_suite_name_gives_file_names_that_every_system_accepts(ws: Workspace, name: str) -> None:
    suite = {**raw_suite(RSID)["report_suite"], "name": name}
    ws.handle.getReportSuites.side_effect = lambda *_a, **_k: pd.DataFrame([suite])
    before = {p for p in ws.root.parent.rglob("*") if p.is_file()}
    flags = ("--format", "all", "--snapshot", "--quality-report", "json", "--run-summary-json", "summary.json")
    result = ws.run([name, *flags])
    assert result.code == 0, result
    made = {p for p in ws.root.parent.rglob("*") if p.is_file()} - before
    assert {p.suffix for p in made} >= {".log", ".json", ".xlsx", ".csv", ".html", ".md"}
    bad = [p for p in made if any(bad_on_windows(part) for part in p.relative_to(ws.root.parent).parts)]
    assert not bad, f"clean the name before it goes into a file name: {bad}"


def test_the_file_name_check_reports_bad_names() -> None:
    assert all(map(bad_on_windows, ("a:b", "NUL.log", "com1", "end.", "end ", "a\nb", "a/b")))
    assert not any(map(bad_on_windows, ("demo.prod.json", "2026-01-02T03-04-05+00-00.json", "common.log")))
