"""Local page ID registry for Notion integration.

Maps each RSID to its current Notion page id and any superseded ids
(pages abandoned by --notion-force-new). Registry file:
``.notion_pages.json`` in the output directory (or CWD if ``--output-dir``
is not set). The per-RSID value is ``{"current": str, "superseded": [str]}``.
The old flat shape ``{rsid: page_id}`` still loads.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import TypedDict

from aa_auto_sdr.core.exceptions import OutputError
from aa_auto_sdr.core.json_io import parse_json, write_json

REGISTRY_FILENAME = ".notion_pages.json"

# Batch workers are threads in one process sharing one registry file
# (pipeline/workers.py uses ThreadPoolExecutor). This lock serializes the
# read-modify-write so concurrent --workers writes cannot lose entries.
_REGISTRY_LOCK = threading.Lock()


class RegistryEntry(TypedDict):
    """The Notion pages of one RSID."""

    current: str  # "" when the RSID has no page
    superseded: list[str]


def get_registry_path(output_dir: str | Path) -> Path:
    return Path(output_dir) / REGISTRY_FILENAME


def _normalize_entry(value: object) -> RegistryEntry:
    """Coerce either shape into ``{"current": str, "superseded": [str]}``."""
    if isinstance(value, str):
        return {"current": value, "superseded": []}
    if isinstance(value, dict):
        current = value.get("current")
        superseded = value.get("superseded")
        return {
            "current": current if isinstance(current, str) else "",
            "superseded": [s for s in superseded if isinstance(s, str)] if isinstance(superseded, list) else [],
        }
    return {"current": "", "superseded": []}


def _unreadable(path: Path, reason: object) -> OutputError:
    return OutputError(
        f"the Notion page registry {path} could not be read: {reason}. It holds the ID of each suite's page. "
        "Repair the file, or move it away to create new pages."
    )


def load_registry(path: Path) -> dict[str, RegistryEntry]:
    """The registry, or an empty one when there is no file or the file is empty.

    A file that cannot be read raises OutputError. It still holds page IDs,
    e.g. after a merge conflict, and reading it as empty would create a second
    page for each suite and then replace the file."""
    if not os.path.exists(path):
        return {}
    try:
        text = path.read_text(encoding="utf-8-sig")
        data = parse_json(text) if text.strip() else {}
        # An escape such as \ud800 is half a character. It could not be written back after the push.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except (OSError, ValueError) as exc:  # ValueError: bad JSON or bad UTF-8
        raise _unreadable(path, exc) from exc
    if not isinstance(data, dict):
        raise _unreadable(path, "it does not hold a JSON object")
    return {rsid: _normalize_entry(val) for rsid, val in data.items()}


def save_registry(path: Path, registry: dict[str, RegistryEntry]) -> None:
    # Sort superseded lists for stable, git-friendly diffs. write_json sorts keys.
    normalized = {
        rsid: {"current": entry.get("current", ""), "superseded": sorted(entry.get("superseded", []))}
        for rsid, entry in registry.items()
    }
    write_json(path, normalized, private=False)


def lookup_page_id(registry_path: Path, rsid: str) -> str | None:
    entry = load_registry(registry_path).get(rsid)
    if not entry:
        return None
    return entry.get("current") or None


def store_page_id(registry_path: Path, rsid: str, page_id: str) -> None:
    with _REGISTRY_LOCK:
        registry = load_registry(registry_path)
        entry = registry.get(rsid) or {"current": "", "superseded": []}
        old = entry.get("current") or ""
        if old and old != page_id and old not in entry["superseded"]:
            entry["superseded"].append(old)
        entry["current"] = page_id
        registry[rsid] = entry
        save_registry(registry_path, registry)


def collect_superseded(registry: dict[str, RegistryEntry]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for rsid, entry in registry.items():
        out.extend((rsid, page_id) for page_id in entry.get("superseded", []))
    return out


def drop_superseded(registry_path: Path, rsid: str, page_id: str) -> None:
    with _REGISTRY_LOCK:
        registry = load_registry(registry_path)
        entry = registry.get(rsid)
        if not entry:
            return
        entry["superseded"] = [s for s in entry.get("superseded", []) if s != page_id]
        registry[rsid] = entry
        save_registry(registry_path, registry)
