"""Make docs/showcase.gif, the slideshow in the README.

Every slide shows what the tool wrote for a made-up report suite. The script starts the
real commands, but a stub answers in place of Adobe Analytics, so it needs no credential.
It needs Google Chrome and FFmpeg on this computer.

Run: uv run python scripts/make_showcase.py
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import html
import io
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import openpyxl
import pandas as pd

from aa_auto_sdr.__main__ import main as run_tool
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.output.notion_blocks import build_blocks_from_document
from aa_auto_sdr.sdr.builder import build_sdr
from aa_auto_sdr.sdr.document import SdrDocument
from aa_auto_sdr.snapshot.store import save_snapshot

ROOT = Path(__file__).resolve().parent.parent
TOOL = "aa_auto_sdr"
PRODUCT = "Solution design reference for Adobe Analytics"
OUTPUTS = ["Excel", "CSV", "JSON", "HTML", "Markdown", "Notion", "Apache Ossie", "Adobe template"]
RSID = "demo.prod"
WIDTH, HEIGHT = 1120, 720
WINDOW_WIDTH, WINDOW_HEIGHT, BAR_HEIGHT, OUTPUTS_HEIGHT = 752, 572, 36, 54
RED = "#ff5a4f"
MONO = '"SF Mono",Menlo,Consolas,monospace'
SANS = '-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif'
SERIF = 'Charter,"Iowan Old Style",Georgia,serif'

EVARS = {
    "User ID": "Hashed ID of a signed-in visitor",
    "Plan": "Subscription plan",
    "Campaign": "Tracking code of the last paid click",
    "Search Term": "Internal search keyword",
    "Product Finding Method": "How the visitor found the product",
    "Login Status": "Signed in or guest",
    "Customer Type": "New or returning customer",
    "Form Name": "Name of the submitted form",
    "Video Name": "Title of the video",
    "Store ID": "Store chosen for pickup",
    "Promo Code": "Code used at checkout",
    "Language": "Language of the page",
    "Experiment Variant": "Test and variant name",
    "Content Category": "Top level content group",
    "App Version": "Release of the mobile app",
    "Membership Tier": "Loyalty level",
}
PROPS = {
    "Page Type": "Template of the page",
    "Site Section": "First level of the site",
    "Error Message": "Text of the error shown",
    "Content Author": "Writer of the article",
    "Breadcrumb": "Path shown on the page",
    "Previous Page": "Page before this one",
}
EVENTS = {
    "Orders": "Completed orders",
    "Revenue": "Order value",
    "Product Views": "Product detail views",
    "Cart Adds": "Items added to the cart",
    "Checkouts": "Checkout started",
    "Sign-ups": "New accounts",
    "Logins": "Successful sign-ins",
    "Searches": "Internal searches",
    "Video Starts": "Videos started",
    "Downloads": "Files downloaded",
    "Form Completes": "Forms submitted",
    "Newsletter Sign-ups": "Newsletter opt-ins",
}

Suite = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class Slide:
    """One picture of the slideshow."""

    step: str
    title: str  # two lines, split at "|"
    text: str
    note: str  # two lines, split at "|"
    window: str
    page: str
    dark: bool = False
    output: str = ""  # the entry of OUTPUTS that is selected
    seconds: float = 4.25


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def terminal(command: str, output: str) -> str:
    """A command and what it printed, in the largest font that fits the window."""
    lines = [*command.split("\n"), *output.splitlines()]
    height = WINDOW_HEIGHT - BAR_HEIGHT - 50
    size = min(19.0, (WINDOW_WIDTH - 54) / ((max(map(len, lines)) + 3) * 0.605), height / (1.42 * len(lines)))
    spacing = min(1.85, height / (size * len(lines)))
    marks = {"+": "add", "-": "remove", "~": "change"}
    rows = []
    for line in output.splitlines():
        row = _escape(line)
        if mark := re.match(r"\s*(\[?([+~-])\]?) (?=[a-z]+[/_])", line):
            row = row.replace(mark[1], f'<i class="{marks[mark[2]]}">{mark[1]}</i>', 1)
        elif line.startswith("SUCCESS"):
            row = f'<i class="add">{row}</i>'
        elif re.match(r"SDR DIFF|DRIFT SUMMARY|TRENDING |Top Drift|[A-Z]+ CHANGES", line):
            row = f"<b>{row}</b>"
        rows.append(row)
    style = f"""body{{margin:0;padding:18px 24px;background:#0d0d0d;color:#cfcec6;font:{size:.2f}px/{spacing:.3f} {MONO}}}
pre{{margin:0;font:inherit}} .command{{color:#fff;margin-bottom:8px}} i{{font-style:normal}} b{{color:#fff}}
.prompt{{color:{RED}}} .add{{color:#8fd19a}} .remove{{color:#e8877a}} .change{{color:#e5c07b}}"""
    prompt = f'<pre class="command"><i class="prompt">$</i> {_escape(command)}</pre>'
    return f"<style>{style}</style>{prompt}<pre>{chr(10).join(rows)}</pre>"


def section(report: str, name: str, columns: list[str], rows: int = 99) -> str:
    """A section of the HTML report with only the named columns and the first rows."""
    found = re.search(rf"<h2[^>]*>[^<\w]*{name}\b.*?</table>", report, re.DOTALL)
    if found is None:
        raise SystemExit(f"The HTML report has no section {name}.")
    keep: list[int] = []

    def shorten(row: re.Match[str]) -> str:
        nonlocal keep
        cells = re.findall(r"<t[hd]\b[^>]*>.*?</t[hd]>", row[2], re.DOTALL)
        if not keep:
            names = [re.sub(r"<[^>]+>", "", cell).strip() for cell in cells]
            keep = [names.index(column) for column in columns]
        return row[1] + "".join(cells[index] for index in keep) + "</tr>"

    body = re.sub(r"(<tr[^>]*>)(.*?)</tr>", shorten, found[0], flags=re.DOTALL)
    parts = body.split("</tr>")
    return body if len(parts) <= rows + 2 else "</tr>".join(parts[: rows + 1]) + "</tr></tbody></table>"


def report_page(report: str, body: str, zoom: float, extra_style: str = "") -> str:
    """Parts of the HTML report with the style of the report."""
    style = re.search(r"<style>.*?</style>", report, re.DOTALL)
    fit = f"""body{{margin:0;max-width:none;padding:18px 24px;background:#fff;zoom:{zoom}}}
h2{{margin:0 0 10px}} table{{margin-bottom:20px}} td.long{{max-width:none;white-space:normal}}{extra_style}"""
    return f"{style[0] if style else ''}<style>{fit}</style>{body}"


def workbook_page(path: Path, columns: list[str], rows: int = 15) -> str:
    """The first rows of the Dimensions sheet, drawn with the values and colors of the workbook."""
    sheet = openpyxl.load_workbook(path)["Dimensions"]
    chosen = [next(cell.column for cell in sheet[1] if cell.value == column) for column in columns]

    def draw(cell: Any) -> str:
        style = "font-weight:600;" if cell.font.b else ""
        if cell.fill.fill_type == "solid":
            style += f"background:#{cell.fill.fgColor.rgb[-6:]};"
        if cell.font.color is not None and isinstance(cell.font.color.rgb, str):
            style += f"color:#{cell.font.color.rgb[-6:]};"
        return f'<td style="{style}">{_escape(str(cell.value or ""))}</td>'

    head = "".join(f"<th>{openpyxl.utils.get_column_letter(column)}</th>" for column in chosen)
    body = "".join(
        f"<tr><th>{row}</th>{''.join(draw(sheet.cell(row, column)) for column in chosen)}</tr>"
        for row in range(1, rows + 1)
    )
    style = f"""body{{margin:14px;background:#fff;color:#111;font:15px/1 {SANS}}}
table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid #d9d9d9;height:27px;padding:0 9px;text-align:left}}
th{{background:#f3f2f0;color:#55534e;font-weight:400;text-align:center}} tr>th:first-child{{width:34px}}"""
    return f"<style>{style}</style><table><tr><th></th>{head}</tr>{body}</table>"


def json_page(text: str, matches: Callable[[dict[str, Any]], bool]) -> str:
    """The first object in a JSON file that matches."""

    def search(node: Any) -> Iterator[dict[str, Any]]:
        if isinstance(node, dict):
            if matches(node):
                yield node
            node = list(node.values())
        if isinstance(node, list):
            for child in node:
                yield from search(child)

    lines = json.dumps(next(search(json.loads(text))), indent=2, ensure_ascii=False).splitlines()
    size, spacing = (19, 1.95) if len(lines) < 16 else (14.5, 1.5)
    lines = lines[: int((WINDOW_HEIGHT - OUTPUTS_HEIGHT - BAR_HEIGHT - 30) / (size * spacing))]
    colored = [re.sub(r'^(\s*)("[^"]*")(?=:)', r"\1<b>\2</b>", _escape(line)) for line in lines]
    style = f"""body{{margin:0;padding:16px 24px;background:#fff;color:#2b2a28}}
pre{{margin:0;font:{size}px/{spacing} {MONO}}} b{{font-weight:400;color:#b5121b}}"""
    return f"<style>{style}</style><pre>{chr(10).join(colored)}</pre>"


def notion_page(title: str, blocks: list[dict[str, Any]], columns: list[str], facts: int, rows: int) -> str:
    """The content that the tool sends to Notion. The layout is a preview, because no page is made."""

    def plain(parts: list[dict[str, Any]]) -> str:
        return "".join(part["text"]["content"] for part in parts)

    callout = plain(blocks[0]["callout"]["rich_text"]).split("\n")[:facts]
    index = next(
        index
        for index, block in enumerate(blocks)
        if block["type"] == "heading_2" and plain(block["heading_2"]["rich_text"]).endswith("Dimensions")
    )
    table = [[plain(cell) for cell in row["table_row"]["cells"]] for row in blocks[index + 1]["table"]["children"]]
    keep = [table[0].index(column) for column in columns]
    drawn = "".join(f"<tr>{''.join(f'<td>{_escape(row[place])}</td>' for place in keep)}</tr>" for row in table[:rows])
    style = f"""body{{margin:0;padding:20px 24px;background:#fff;color:#2f2e2b;font:15px/1.5 {SANS}}}
h1{{font-size:27px;line-height:1.2;margin:0 0 14px}} h2{{font-size:20px;margin:16px 0 8px}}
div{{background:#f3f2ef;border-radius:5px;padding:11px 16px}} table{{border-collapse:collapse;width:100%;font-size:13.6px}}
td{{border:1px solid #e3e1dc;padding:6px 8px;white-space:nowrap}} tr:first-child td{{background:#f7f6f3;font-weight:600}}"""
    heading = _escape(plain(blocks[index]["heading_2"]["rich_text"]))
    return (
        f"<style>{style}</style><h1>{_escape(title)}</h1><div>{'<br>'.join(map(_escape, callout))}</div>"
        f"<h2>{heading}</h2><table>{drawn}</table>"
    )


def slide_page(slide: Slide, steps: list[str]) -> str:
    """The whole picture: the text on the left, the window on the right, the steps below."""
    top, height, outputs = 82, WINDOW_HEIGHT, ""
    if slide.output:
        outputs = "".join(f'<b class="{"on" if name == slide.output else ""}">{name}</b>' for name in OUTPUTS)
        outputs = f'<div class="outputs">{outputs}</div>'
        top, height = top + OUTPUTS_HEIGHT, height - OUTPUTS_HEIGHT
    names = "".join(f'<b class="{"on" if step == slide.step else ""}">{step}</b>' for step in steps)
    dots = "".join(f'<i style="background:{color}"></i>' for color in ("#c89184", "#cbae79", "#8faa85"))
    bar = "background:#232321;color:#a3a29a" if slide.dark else "background:#efede4;color:#6d6c63"
    style = f"""*{{box-sizing:border-box}} body{{margin:0;background:#15171a;color:#f4f3f0;font-family:{SANS}}}
body>*{{position:absolute}} b{{font-weight:400}}
.brand{{left:36px;top:32px;font-size:18px;font-weight:650;display:flex;gap:11px;align-items:center}}
.brand i{{width:19px;height:19px;border-radius:5px;background:{RED}}}
.product{{right:32px;top:35px;font-size:14.5px;color:#a3a29a}} .story{{left:36px;top:150px;width:254px}}
.count{{color:{RED};font-size:15px;font-weight:650}}
h1{{font:500 39px/1.06 {SERIF};letter-spacing:-.02em;margin:14px 0 18px;white-space:nowrap}}
p{{margin:0;font-size:17.5px;line-height:1.5;color:#c9c8c0}}
.note{{border-top:1px solid #34343a;margin-top:24px;padding-top:16px;font-size:15px;line-height:1.6;color:#a3a29a}}
.outputs{{left:336px;top:82px;width:{WINDOW_WIDTH}px;display:flex;gap:8px}}
.outputs b{{font-size:15px;line-height:1;padding:11px 10.5px;border-radius:7px;border:1px solid #4a4a50;color:#e6e4dd;white-space:nowrap}}
.outputs .on{{background:#c8221d;border-color:#c8221d;color:#fff}}
.window{{left:336px;top:{top}px;width:{WINDOW_WIDTH}px;height:{height}px;border:1px solid #34343a;border-radius:12px;overflow:hidden}}
.bar{{height:{BAR_HEIGHT}px;display:flex;align-items:center;gap:7px;padding:0 16px;font:11.5px {MONO};{bar}}}
.bar i{{width:9px;height:9px;border-radius:50%}} .bar span{{margin-left:10px}}
iframe{{display:block;border:0;width:100%;height:{height - BAR_HEIGHT}px}}
.steps{{left:36px;bottom:24px;display:flex;gap:22px;font-size:15px;color:#a3a29a}}
.steps .on{{color:#fff;font-weight:650;box-shadow:0 5px 0 -2px {RED}}}
.source{{right:32px;bottom:24px;font-size:13.5px;color:#a3a29a}}"""
    return f"""<!doctype html><meta charset="utf-8"><style>{style}</style>
<div class="brand"><i></i>{TOOL}</div><div class="product">{PRODUCT}</div>
<div class="story"><div class="count">{steps.index(slide.step) + 1} of {len(steps)}</div>
<h1>{slide.title.replace("|", "<br>")}</h1><p>{slide.text}</p>
<div class="note">{slide.note.replace("|", "<br>")}</div></div>
{outputs}<div class="window"><div class="bar">{dots}<span>{_escape(slide.window)}</span></div>
<iframe scrolling="no" srcdoc="{html.escape('<!doctype html><meta charset="utf-8">' + slide.page)}"></iframe></div>
<div class="steps">{names}</div><div class="source">Real output, sample data</div>"""


def _dimension(short: str, name: str, description: str, category: str = "Conversion") -> dict[str, Any]:
    row = {"id": f"variables/{short}", "name": name, "description": description, "type": "string"}
    return {**row, "category": category, "parent": "", "pathable": category == "Traffic", "tags": []}


def _metric(short: str, name: str, description: str, category: str = "Commerce") -> dict[str, Any]:
    row = {"id": f"metrics/{short}", "name": name, "description": description, "type": "int"}
    return {**row, "category": category, "precision": 0, "segmentable": True, "tags": [], "dataGroup": None}


def _segment(number: int, name: str, context: str, variable: str, value: str) -> dict[str, Any]:
    test = {"func": "streq", "str": value, "val": {"func": "attr", "name": f"variables/{variable}"}}
    container = {"func": "container", "context": context, "pred": test}
    row = {"id": f"s_{number}", "name": name, "description": name, "rsid": RSID, "owner": {"id": 42}}
    definition = {"func": "segment", "version": [1, 0, 0], "container": container}
    return {**row, "definition": definition, "compatibility": {}, "tags": [], "modified": "2026-10-02T00:00:00Z"}


def _ratio(number: int, name: str, top: str, bottom: str) -> dict[str, Any]:
    columns = {f"col{place}": {"func": "metric", "name": f"metrics/{m}"} for place, m in ((1, top), (2, bottom))}
    definition = {"func": "calc-metric", "version": [1, 0, 0], "formula": {"func": "divide", **columns}}
    row = {"id": f"cm_{number}", "name": name, "description": name, "rsid": RSID, "owner": {"id": 42}}
    return {**row, "polarity": "positive", "precision": 2, "type": "decimal", "definition": definition, "tags": []}


def weekly_suites() -> list[Suite]:
    """The sample report suite in each of four weeks, in the shape of the Adobe API. The last one is the newest."""
    evars = [_dimension(f"evar{n}", *item) for n, item in enumerate(EVARS.items(), start=1)]
    props = [_dimension(f"prop{n}", *item, "Traffic") for n, item in enumerate(PROPS.items(), start=1)]
    events = [_metric(f"event{n}", *item) for n, item in enumerate(EVENTS.items(), start=1)]
    totals = [_metric("pageviews", "Page Views", "Total page views", "Traffic")]
    totals.append(_metric("visits", "Visits", "Number of visits", "Traffic"))
    europe = {"id": "vrs_eu", "name": "EU Visitors", "parentRsid": RSID, "timezone": "Europe/Berlin"}
    europe |= {"description": "Visits from the EU", "segmentList": ["s_100"], "curatedComponents": []}
    newest: Suite = {
        "dimensions": [*evars, *props, _dimension("evar30", "promo_test_2024", "Left over from a test")],
        "metrics": [*events, *totals, _metric("event20", "Checkout v2", "Test of the new checkout")],
        "segments": [
            _segment(100, "Mobile Visits", "visits", "evar15", "mobile"),
            _segment(101, "Members", "visitors", "evar16", "gold"),
            _segment(102, "Campaign Traffic", "visits", "evar3", "paid"),
            _segment(103, "Checkout Errors", "hits", "prop3", "checkout"),
            _segment(104, "New Customers", "visitors", "evar7", "new"),
        ],
        "calculated_metrics": [
            _ratio(200, "Conversion Rate", "event1", "visits"),
            _ratio(201, "Average Order Value", "event2", "event1"),
            _ratio(202, "Cart to Order Rate", "event1", "event4"),
        ],
        "virtual_report_suites": [europe],
        "classification_datasets": [{"id": "ds_5", "name": "Campaign Metadata", "rsid": RSID}],
    }

    def before(suite: Suite, *absent: str) -> Suite:
        return {
            family: [copy.deepcopy(row) for row in rows if row["name"] not in absent] for family, rows in suite.items()
        }

    third = before(newest, "Membership Tier", "Members")
    third["dimensions"][2]["name"] = "Campaign (old)"
    third["virtual_report_suites"][0]["segmentList"] = ["s_102"]
    second = before(third, "Newsletter Sign-ups")
    first = before(second, "App Version", "Mobile Visits")
    return [first, second, third, newest]


def stub_client(suite: Suite) -> AaClient:
    """A client that answers with the sample report suite and has no connection to Adobe."""
    details = {"rsid": RSID, "name": "Demo Production", "timezone": "US/Pacific", "currency": "USD"}
    handle = MagicMock()
    handle.getReportSuites.return_value = pd.DataFrame([{**details, "parentRsid": None}])
    handle.getDimensions.return_value = pd.DataFrame(suite["dimensions"])
    handle.getMetrics.return_value = pd.DataFrame(suite["metrics"])
    handle.getSegments.return_value = pd.DataFrame(suite["segments"])
    handle.getCalculatedMetrics.return_value = pd.DataFrame(suite["calculated_metrics"])
    handle.getVirtualReportSuites.return_value = pd.DataFrame(suite["virtual_report_suites"])
    handle.getClassificationDatasets.return_value = pd.DataFrame(suite["classification_datasets"])
    return AaClient(handle=handle, company_id="sample")


def run(folder: Path, command: str, client: AaClient) -> str:
    """Start the tool in the folder, with the command that a slide shows. Return what it printed."""
    environment = {"HOME": str(folder), "USERPROFILE": str(folder)}
    environment |= {"ORG_ID": "sample@AdobeOrg", "CLIENT_ID": "sample", "SECRET": "sample", "SCOPES": "openid"}
    printed, errors = io.StringIO(), io.StringIO()
    with (
        patch.dict(os.environ, environment),
        patch.object(AaClient, "from_credentials", return_value=client),
        contextlib.chdir(folder),
        contextlib.redirect_stdout(printed),
        contextlib.redirect_stderr(errors),
    ):
        code = run_tool(shlex.split(command.replace("\\\n", " "))[1:])
    for handler in logging.root.handlers[:]:  # Windows cannot delete a log file that is still open.
        logging.root.removeHandler(handler)
        handler.close()
    if code not in (0, 3):  # 3 is the result of a diff that found changes.
        raise SystemExit(f"{command} ended with exit code {code}.\n{errors.getvalue()}")
    return printed.getvalue()


def make_slides(folder: Path) -> list[Slide]:
    """Start the tool on the sample data and put its output on the slides."""
    today = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0)
    documents: list[SdrDocument] = []
    for weeks, suite in zip((3, 2, 1, 0), weekly_suites(), strict=True):
        captured = today - timedelta(days=1, weeks=weeks)
        documents.append(build_sdr(stub_client(suite), RSID, captured_at=captured, tool_version=__version__))
        save_snapshot(documents[-1], snapshot_dir=folder / "snapshots")
    client = stub_client(weekly_suites()[-1])

    generate = f"{TOOL} {RSID} --format all \\\n    --audit-naming --flag-stale --output-dir reports"
    compare = f"{TOOL} --diff {RSID}@previous {RSID}@latest --snapshot-dir snapshots"
    drift = f"{TOOL} {RSID} --trending-window 90d --snapshot-dir snapshots"
    generated = run(folder, generate, client)
    run(folder, f"{TOOL} {RSID} --format ossie --output-dir reports", client)
    # Leave out the frame and the families without a change, so that the text fits.
    unchanged = r"=+$|(Metrics|Calculated metrics|Classifications): \+0"
    compared = "\n".join(line for line in run(folder, compare, client).splitlines() if not re.match(unchanged, line))
    trend = "\n".join(line for line in run(folder, drift, client).splitlines() if not line.startswith("Window:"))

    reports = folder / "reports"
    report = (reports / f"{RSID}.html").read_text(encoding="utf-8")
    header = re.search(r"<header>.*?</header>", report, re.DOTALL)
    components = section(report, "Dimensions", ["id", "name", "type", "category", "description"], rows=10)
    logic = section(report, "Calculated Metrics", ["name", "id", "formula_summary"])
    logic += section(report, "Segments", ["name", "id", "definition_summary"])
    quality = section(report, "Quality", ["Severity", "Rule ID", "Item", "Issue"])
    quality += section(report, "Coverage", ["Family", "State", "Count"])
    formats = (
        "Get the format|you need.",
        "Excel for review, JSON for scripts, Notion for your team and Ossie for AI agents.",
        "One run can write Excel, CSV,|JSON, HTML and Markdown",
    )
    pages = {
        "Excel": (f"{RSID}.xlsx · Dimensions", workbook_page(reports / f"{RSID}.xlsx", ["id", "name", "description"])),
        "JSON": (
            f"{RSID}.json · excerpt",
            json_page(
                (reports / f"{RSID}.json").read_text(encoding="utf-8"), lambda row: row.get("id") == "variables/evar3"
            ),
        ),
        "Notion": (
            "Notion page · excerpt, preview layout",
            notion_page(
                f"Demo Production ({RSID}) — SDR",
                build_blocks_from_document(documents[-1]),
                ["Name", "ID", "Type", "Category"],
                facts=5,
                rows=6,
            ),
        ),
        "Apache Ossie": (
            f"{RSID}.ossie.json · excerpt",
            json_page(
                (reports / f"{RSID}.ossie.json").read_text(encoding="utf-8"),
                lambda row: row.get("name") == "evar3" and "expression" in row,
            ),
        ),
    }
    return [
        Slide(
            "Generate",
            "Document a|report suite.",
            "One command reads the setup and writes the solution design reference (SDR).",
            "Adobe Analytics 2.0 API|Read-only",
            "Terminal",
            terminal(generate, generated),
            dark=True,
        ),
        Slide(
            "Review",
            "See every|component.",
            "Dimensions, metrics, segments and calculated metrics, each with its ID and name.",
            "Also virtual report suites|and classifications",
            f"{RSID}.html · excerpt",
            report_page(report, (header[0] if header else "") + components, 0.97),
        ),
        *(Slide("Extract", *formats, *page, output=name, seconds=2.5) for name, page in pages.items()),
        Slide(
            "Logic",
            "Read the logic|as text.",
            "Formulas and rules are written out, so you do not have to read the JSON definition.",
            "Calculated metrics|and segments",
            f"{RSID}.html · excerpt",
            report_page(report, logic, 1.12),
        ),
        Slide(
            "Quality",
            "Find what|to fix.",
            "Each issue has a severity and a rule ID, so you know what to fix first.",
            "Can fail a CI job at the|severity you choose",
            f"{RSID}.html · excerpt",
            report_page(report, quality, 0.9),
        ),
        Slide(
            "Compare",
            "See what|changed.",
            "Compare two snapshots. Components are matched by ID, so a new name shows as a change.",
            "Reads saved snapshots|No API calls",
            "Terminal · excerpt",
            terminal(compare, compared.strip()),
            dark=True,
        ),
        Slide(
            "Drift",
            "Track changes|over time.",
            "See how many components were added, removed or changed in each snapshot.",
            "One report suite|over time",
            "Terminal · excerpt",
            terminal(drift, trend.strip()),
            dark=True,
        ),
    ]


def find_chrome() -> str:
    """Google Chrome or Chromium on this computer."""
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    names = ("google-chrome", "chromium", "chrome", mac)
    chrome = next((path for name in names if (path := shutil.which(name))), None)
    if chrome is None:
        raise SystemExit("Google Chrome was not found. Install it and run this script again.")
    return chrome


def take_picture(chrome: str, folder: Path, number: int, page: str) -> Path:
    """Open the page in Chrome without a window and save a picture of it."""
    source, picture = folder / f"slide{number}.html", folder / f"slide{number}.png"
    source.write_text(page, encoding="utf-8")
    command = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--hide-scrollbars",
        "--virtual-time-budget=3000",
        f"--user-data-dir={folder / f'profile{number}'}",
        f"--window-size={WIDTH},{HEIGHT}",
        f"--screenshot={picture}",
        source.as_uri(),
    ]
    for _attempt in range(3):  # Chrome sometimes ends without a picture when many start at once.
        subprocess.run(command, capture_output=True, check=False, timeout=60)
        if picture.exists():
            return picture
    raise SystemExit(f"Chrome made no picture of {source}.")


def write_gif(slides: list[Slide], target: Path, folder: Path) -> None:
    """Draw every slide and join the pictures, with a line at the bottom that shows the progress."""
    steps = list(dict.fromkeys(slide.step for slide in slides))
    chrome = find_chrome()
    with ThreadPoolExecutor(4) as pool:
        pages = [slide_page(slide, steps) for slide in slides]
        pictures = list(pool.map(lambda item: take_picture(chrome, folder, *item), enumerate(pages)))
    entries = [f"file '{path}'\nduration {slide.seconds}\n" for path, slide in zip(pictures, slides, strict=True)]
    playlist = folder / "slides.txt"
    playlist.write_text("".join(entries) + f"file '{pictures[-1]}'\n", encoding="utf-8")
    total = sum(slide.seconds for slide in slides)
    filters = (
        f"[0:v]fps=8,format=rgb24[video];color=c=0x{RED[1:]}:s={WIDTH}x3:r=8[line];"
        f"[video][line]overlay=x='-{WIDTH}+{WIDTH}*t/{total}':y={HEIGHT - 3}:shortest=1,split[a][b];"
        "[a]palettegen=stats_mode=full[palette];[b][palette]paletteuse=dither=none:diff_mode=rectangle"
    )
    command = ["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(playlist)]
    subprocess.run([*command, "-filter_complex", filters, "-t", str(total), "-loop", "0", str(target)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the slideshow in the README.")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "showcase.gif", help="the GIF file to write")
    parser.add_argument("--check", action="store_true", help="fill the slides, but draw nothing")
    options = parser.parse_args()
    if not options.check and shutil.which("ffmpeg") is None:
        raise SystemExit("FFmpeg was not found. Install it and run this script again.")
    with tempfile.TemporaryDirectory() as folder:
        slides = make_slides(Path(folder).resolve())
        if not options.check:
            write_gif(slides, options.out.resolve(), Path(folder).resolve())
    print(f"{len(slides)} slides are complete." if options.check else f"wrote: {options.out}")


if __name__ == "__main__":
    main()
