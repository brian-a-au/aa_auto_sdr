"""HTML writer — single self-contained file with embedded CSS.

Self-registers with the registry on import. Returns a single Path."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from aa_auto_sdr.api import models
from aa_auto_sdr.core.atomic_io import atomic_write_text
from aa_auto_sdr.output._helpers import (
    REFERENCE_HEADINGS,
    component_headers,
    component_values,
    escape_html,
    reference_display_rows,
    render_provenance_line,
    render_provenance_pairs,
    stringify_cell,
)
from aa_auto_sdr.output.coverage import (
    QUALITY_FINDING_HEADERS,
    CoverageRow,
    CoverageState,
    coverage_rows,
    quality_finding_rows,
    quality_status,
    quality_status_line,
)
from aa_auto_sdr.output.registry import register_writer
from aa_auto_sdr.sdr.document import SdrDocument

logger = logging.getLogger(__name__)

_CSS = """\
* { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  max-width: 1280px;
  margin: 2rem auto;
  padding: 0 1.5rem;
  color: #222;
  line-height: 1.4;
}
header { border-bottom: 1px solid #ddd; padding-bottom: 1rem; margin-bottom: 1.5rem; }
h1 { font-size: 1.5rem; margin: 0 0 0.25rem 0; }
.meta { color: #666; font-size: 0.9rem; margin: 0; }
section { margin: 2rem 0; }
h2 { font-size: 1.2rem; border-bottom: 1px solid #eee; padding-bottom: 0.25rem; }
h2 .count { color: #888; font-size: 0.9rem; font-weight: normal; margin-left: 0.5rem; }
table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
th, td { text-align: left; padding: 0.4rem 0.6rem; border-bottom: 1px solid #eee; vertical-align: top; }
th { position: sticky; top: 0; background: #fafafa; }
tbody tr:nth-child(even) { background: #fafafa; }
code { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 0.8rem;
       background: #f5f5f5; padding: 0.05rem 0.25rem; border-radius: 2px; }
p.state { color: #555; }
td.long { max-width: 24rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
"""


_COMPONENT_SECTIONS: list[tuple[str, str, str]] = [
    # (heading, doc-attribute, model-class-name)
    ("Dimensions", "dimensions", "Dimension"),
    ("Metrics", "metrics", "Metric"),
    ("Segments", "segments", "Segment"),
    ("Calculated Metrics", "calculated_metrics", "CalculatedMetric"),
    ("Virtual Report Suites", "virtual_report_suites", "VirtualReportSuite"),
    ("Classifications", "classifications", "ClassificationDataset"),
]


def _summary_pairs(doc: SdrDocument) -> list[tuple[str, str]]:
    return [
        ("RSID", doc.report_suite.rsid),
        ("Name", doc.report_suite.name),
        ("Timezone", doc.report_suite.timezone or ""),
        ("Currency", doc.report_suite.currency or ""),
        ("Captured at", doc.captured_at.isoformat()),
        ("Tool version", doc.tool_version),
        *render_provenance_pairs(doc),
    ]


def _table_html(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{escape_html(h)}</th>" for h in headers)
    body_rows: list[str] = []
    for r in rows:
        escaped = [escape_html(c) for c in r]
        cells = "".join(f'<td class="long" title="{e}">{e}</td>' for e in escaped)
        body_rows.append(f"<tr>{cells}</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"


def _section_html(heading: str, attr: str, items: list[Any], cls_name: str, coverage: CoverageRow) -> str:
    headers = component_headers(attr, getattr(models, cls_name))
    state = f'<p class="state"><em>{escape_html(coverage.label)}</em></p>'
    if not items:
        return f'<section><h2>{escape_html(heading)} <span class="count">0</span></h2>{state}</section>'
    rows = [[stringify_cell(v) for v in component_values(attr, item)] for item in items]
    note = "" if coverage.state is CoverageState.COLLECTED else state
    return (
        f'<section><h2>{escape_html(heading)} <span class="count">{len(items)}</span></h2>'
        f"{note}{_table_html(headers, rows)}</section>"
    )


def _references_section_html(doc: SdrDocument) -> str:
    rows = reference_display_rows(doc)
    if not rows:
        return '<section><h2>References</h2><p class="state"><em>No references found.</em></p></section>'
    return f"<section><h2>References</h2>{_table_html(list(REFERENCE_HEADINGS), rows)}</section>"


def _coverage_section_html(rows: list[CoverageRow]) -> str:
    body = [[r.heading, r.label, str(r.count), r.expansion_level or ""] for r in rows]
    return f"<section><h2>Coverage</h2>{_table_html(['Family', 'State', 'Count', 'Expansion level'], body)}</section>"


def _quality_section_html(doc: SdrDocument) -> str:
    status = quality_status(doc.quality)
    line = quality_status_line(status)
    rows = quality_finding_rows(status)
    table = _table_html(QUALITY_FINDING_HEADERS, rows) if rows else ""
    return f"<section><h2>Quality</h2><p>{escape_html(line)}</p>{table}</section>"


def _summary_section_html(doc: SdrDocument) -> str:
    pairs = _summary_pairs(doc)
    rows = [[k, v] for k, v in pairs]
    return f"<section><h2>Summary</h2>{_table_html(['Field', 'Value'], rows)}</section>"


def _render_note_html(doc: SdrDocument) -> str:
    line = render_provenance_line(doc)
    return "" if line is None else f'<p class="meta">{escape_html(line)}</p>'


def _document_html(doc: SdrDocument) -> str:
    rs = doc.report_suite
    title = f"SDR — {rs.name} ({rs.rsid})"
    coverage = coverage_rows(doc)
    coverage_by_family = {r.family: r for r in coverage}
    sections = [_coverage_section_html(coverage), _quality_section_html(doc), _summary_section_html(doc)]
    components_map: dict[str, list[Any]] = {
        "dimensions": doc.dimensions,
        "metrics": doc.metrics,
        "segments": doc.segments,
        "calculated_metrics": doc.calculated_metrics,
        "virtual_report_suites": doc.virtual_report_suites,
        "classifications": doc.classifications,
    }
    for heading, attr, cls_name in _COMPONENT_SECTIONS:
        sections.append(_section_html(heading, attr, components_map[attr], cls_name, coverage_by_family[attr]))
    sections.append(_references_section_html(doc))
    body_inner = (
        f"<header><h1>{escape_html(rs.name)}</h1>"
        f'<p class="meta">RSID <code>{escape_html(rs.rsid)}</code> · '
        f"captured {escape_html(doc.captured_at.isoformat())} · "
        f"tool {escape_html(doc.tool_version)}</p>{_render_note_html(doc)}</header>" + "".join(sections)
    )
    return (
        f"<!doctype html>\n"
        f'<html lang="en">\n'
        f"  <head>\n"
        f'    <meta charset="utf-8">\n'
        f"    <title>{escape_html(title)}</title>\n"
        f"    <style>{_CSS}</style>\n"
        f"  </head>\n"
        f"  <body>{body_inner}</body>\n"
        f"</html>\n"
    )


class HtmlWriter:
    extension = ".html"

    def write(self, doc: SdrDocument, output_path: Path) -> list[Path]:
        started = time.monotonic()
        target = output_path if output_path.suffix == self.extension else output_path.with_suffix(self.extension)
        target.parent.mkdir(parents=True, exist_ok=True)
        # newline="": a line break inside a name must reach the file as it is, also on Windows.
        atomic_write_text(target, _document_html(doc), encoding="utf-8", newline="")
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "output_write format=html output_path=%s count=1 duration_ms=%s",
            str(target),
            duration_ms,
            extra={
                "format": "html",
                "output_path": str(target),
                "count": 1,
                "duration_ms": duration_ms,
                "rsid": doc.report_suite.rsid,
            },
        )
        return [target]


register_writer("html", HtmlWriter())
