"""Apache Ossie model and portability report for one report suite.

Pure: an `SdrDocument` goes in and two plain dicts come out. Nothing is read
from Adobe and nothing is written to disk; `output/writers/ossie.py` does the
writing.

The model is description only. An Adobe Analytics component has no SQL table
behind it here, so no expression has `sql`. Every expression is a
`nonportable_dialects` entry in the `ADOBE_ANALYTICS` dialect, and every
Adobe-only property is under `nonportable_extensions` with the same token.

`cja_auto_sdr` writes the same format. The two tools share no code, but the
naming rule, the key names and the report shape here are kept the same as
there on purpose.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aa_auto_sdr.sdr.document import SdrDocument

# The Ossie specification is still changing, so one commit of apache/ossie is pinned.
OSSIE_SPEC_VERSION = "0.3.0.dev0"
OSSIE_SPEC_COMMIT = "d168c31c3295a4b8d01e6061d6ad8b7ea8a99fcc"

# One token is both the `dialect` and the `vendor_name`.
ADOBE_ANALYTICS = "ADOBE_ANALYTICS"

_MODEL_INSTRUCTIONS = (
    "Description-only model of an Adobe Analytics report suite. "
    "No expression is SQL. Each expression holds an Adobe component ID or an Adobe "
    "definition in the ADOBE_ANALYTICS dialect, and it cannot be run outside Adobe."
)
_NOT_REQUESTED = "not_requested"

MAX_NAME_LENGTH = 128
_FALLBACK = "component"
_NON_LETTER_PREFIX = "c_"
_NOT_ALLOWED = re.compile(r"[^a-z0-9_]+")
_UNDERSCORES = re.compile(r"_+")


def slugify(adobe_id: str) -> str:
    """Return the identifier form of one Adobe ID (`variables/evar1` -> `evar1`).

    The part after the last `/` is lower-cased, every run of other characters
    becomes one `_`, and a name that does not start with a letter gets the
    prefix `c_`. An ID with no usable character gives `component`.
    """
    tail = str(adobe_id).rstrip("/").rsplit("/", 1)[-1].lower()
    slug = _UNDERSCORES.sub("_", _NOT_ALLOWED.sub("_", tail)).strip("_")
    if not slug:
        return _FALLBACK
    if not ("a" <= slug[0] <= "z"):
        slug = _NON_LETTER_PREFIX + slug
    return slug[:MAX_NAME_LENGTH].rstrip("_")


def assign_names(adobe_ids: Iterable[str]) -> dict[str, str]:
    """Give every Adobe ID in one name space a unique name.

    IDs are handled in sorted order, so the result never depends on input
    order. The first ID of a slug keeps the slug. Once every plain slug is
    given out, each remaining ID gets `_2`, `_3` and so on, skipping any name
    already in use, and the slug is cut so the name stays within 128
    characters.
    """
    ordered = sorted({str(adobe_id) for adobe_id in adobe_ids})
    slugs = {adobe_id: slugify(adobe_id) for adobe_id in ordered}

    names: dict[str, str] = {}
    taken: set[str] = set()
    waiting: list[str] = []
    for adobe_id in ordered:
        slug = slugs[adobe_id]
        if slug in taken:
            waiting.append(adobe_id)
        else:
            taken.add(slug)
            names[adobe_id] = slug

    for adobe_id in waiting:
        slug = slugs[adobe_id]
        number = 2
        while True:
            suffix = f"_{number}"
            candidate = slug[: MAX_NAME_LENGTH - len(suffix)].rstrip("_") + suffix
            if candidate not in taken:
                break
            number += 1
        taken.add(candidate)
        names[adobe_id] = candidate
    return names


# --- strict JSON values -----------------------------------------------------


def _strict(value: Any) -> Any:
    """Make a value strict JSON: NaN and Infinity become `None`, and a value
    JSON cannot hold becomes its string form."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(key): _strict(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strict(item) for item in value]
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def canonical_json(value: Any) -> str:
    """Serialize a value as canonical JSON: sorted keys and no spaces."""
    return json.dumps(_strict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and not math.isfinite(value):
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (Mapping, list, tuple)):
        return len(value) == 0
    return False


def _text(value: Any) -> str:
    """Return a trimmed string, or `""` for a missing value."""
    if _is_empty(value) or isinstance(value, (Mapping, list, tuple)):
        return ""
    return str(value).strip()


def _without_empty(data: Mapping[str, Any]) -> dict[str, Any]:
    """Drop the keys with no value and make the rest strict JSON."""
    return {str(key): _strict(value) for key, value in data.items() if not _is_empty(value)}


def _synonyms(*candidates: Any) -> list[str]:
    """Return the non-empty candidates in order, each one once."""
    seen: list[str] = []
    for candidate in candidates:
        text = _text(candidate)
        if text and text not in seen:
            seen.append(text)
    return seen


def _expression(text: str) -> dict[str, Any]:
    return {"nonportable_dialects": [{"dialect": ADOBE_ANALYTICS, "expression": text}]}


def _extension(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"vendor_name": ADOBE_ANALYTICS, "data": dict(data)}]


def _definition(definition: Any) -> str:
    """Canonical JSON of an Adobe definition, or `""` when there is none."""
    return "" if _is_empty(definition) else canonical_json(definition)


# --- model parts ------------------------------------------------------------


def _component(item: Any, *, name: str, data: Mapping[str, Any], is_field: bool) -> dict[str, Any]:
    """Build one field (from a dimension) or one dataset metric (from a metric)."""
    friendly = _text(item.name)
    description = _text(item.description)
    component: dict[str, Any] = {"name": name, "expression": _expression(item.id)}
    if is_field:
        component["dimension"] = {}
        if friendly:
            component["label"] = friendly
    if description:
        component["description"] = description
    component["ai_context"] = {"synonyms": _synonyms(friendly, item.id)}
    component["nonportable_extensions"] = _extension({**_without_empty(data), "id": item.id})
    return component


def _field(dimension: Any, name: str) -> dict[str, Any]:
    data = {
        "type": dimension.type,
        "category": dimension.category,
        "parent": dimension.parent,
        "pathable": dimension.pathable,
        "tags": dimension.tags,
        "extra": dimension.extra,
    }
    return _component(dimension, name=name, data=data, is_field=True)


def _dataset_metric(metric: Any, name: str) -> dict[str, Any]:
    data = {
        "type": metric.type,
        "category": metric.category,
        "precision": metric.precision,
        "segmentable": metric.segmentable,
        "data_group": metric.data_group,
        "tags": metric.tags,
        "extra": metric.extra,
    }
    return _component(metric, name=name, data=data, is_field=False)


def _model_metric(calculated: Any, name: str, summary: str) -> dict[str, Any]:
    description = _text(calculated.description)
    ai_context: dict[str, Any] = {"synonyms": _synonyms(calculated.name, calculated.id)}
    if summary:
        ai_context["instructions"] = f"Calculated metric. Formula: {summary}"
    data = _without_empty(
        {
            "format": calculated.type,
            "polarity": calculated.polarity,
            "precision": calculated.precision,
            "owner_id": calculated.owner_id,
            "rsid": calculated.rsid,
            "tags": calculated.tags,
            "categories": calculated.categories,
            "extra": calculated.extra,
        }
    )
    data["id"] = calculated.id
    metric: dict[str, Any] = {
        "name": name,
        "expression": _expression(_definition(calculated.definition) or calculated.id),
    }
    if description:
        metric["description"] = description
    metric["ai_context"] = ai_context
    metric["nonportable_extensions"] = _extension(data)
    return metric


def _container_context(definition: Any) -> Any:
    container = definition.get("container") if isinstance(definition, Mapping) else None
    return container.get("context") if isinstance(container, Mapping) else None


def _segment(segment: Any, summary: str) -> dict[str, Any]:
    data = _without_empty(
        {
            "name": segment.name,
            "description": segment.description,
            "container_context": _container_context(segment.definition),
            "definition": _definition(segment.definition),
            "definition_summary": summary,
            "owner_id": segment.owner_id,
            "rsid": segment.rsid,
            "tags": segment.tags,
            "compatibility": segment.compatibility,
            "created": segment.created,
            "modified": segment.modified,
            "extra": segment.extra,
        }
    )
    data["id"] = segment.id
    return data


def _plain(item: Any) -> dict[str, Any]:
    """The model fields of a virtual report suite or a classification dataset."""
    return _without_empty(asdict(item))


def _by_id(items: Iterable[Any]) -> list[Any]:
    return sorted(items, key=lambda item: item.id)


def build_ossie(doc: SdrDocument) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the Ossie model and the portability report for one report suite.

    Returns `(model, report)`. Both are strict JSON data, and neither depends
    on the order of the components in `doc`.
    """
    # Lazy: definitions is only needed when an Ossie file is written.
    from aa_auto_sdr.sdr.definitions import summarize_formula, summarize_segment
    from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES

    suite = doc.report_suite
    rsid = _text(suite.rsid)
    suite_name = _text(suite.name)
    model_name = slugify(rsid)

    scope = doc.collected_components

    def collected(family: str) -> bool:
        return scope is None or family in scope

    dimensions = _by_id(doc.dimensions)
    metrics = _by_id(doc.metrics)
    calculated_metrics = _by_id(doc.calculated_metrics)
    segments = _by_id(doc.segments)

    # A dataset's fields and metrics share one name space. Model metrics have their own.
    dataset_names = assign_names([*(d.id for d in dimensions), *(m.id for m in metrics)])
    model_metric_names = assign_names(c.id for c in calculated_metrics)

    dataset: dict[str, Any] = {
        "name": model_name,
        "source": f"adobe-analytics://{rsid}",
        "ai_context": {"synonyms": _synonyms(suite_name, rsid)},
        "fields": [_field(d, dataset_names[d.id]) for d in dimensions],
        "metrics": [_dataset_metric(m, dataset_names[m.id]) for m in metrics],
        "nonportable_extensions": _extension(
            {
                **_without_empty(
                    {"timezone": suite.timezone, "currency": suite.currency, "parent_rsid": suite.parent_rsid}
                ),
                "id": rsid,
            }
        ),
    }

    model_data: dict[str, Any] = {
        "id": rsid,
        "capture": _without_empty({"captured_at": doc.captured_at.isoformat(), "tool_version": doc.tool_version}),
    }
    if collected("segments"):
        model_data["segments"] = [_segment(s, summarize_segment(s.definition)) for s in segments]
    if collected("virtual_report_suites"):
        model_data["virtual_report_suites"] = [_plain(v) for v in _by_id(doc.virtual_report_suites)]
    if collected("classifications"):
        model_data["classification_datasets"] = [_plain(c) for c in _by_id(doc.classifications)]
    not_included = {family: _NOT_REQUESTED for family in COMPONENT_FAMILIES if not collected(family)}
    if not_included:
        model_data["not_included"] = not_included
    fetch_status = {
        family: _without_empty({"status": meta.status, "expansion_level": meta.expansion_level})
        for family, meta in doc.fetch_status.items()
    }
    if fetch_status:
        model_data["fetch_status"] = fetch_status

    model: dict[str, Any] = {"version": OSSIE_SPEC_VERSION, "name": model_name}
    if suite_name:
        model["description"] = suite_name
    model["ai_context"] = {"instructions": _MODEL_INSTRUCTIONS, "synonyms": _synonyms(suite_name, rsid)}
    model["datasets"] = [dataset]
    if collected("calculated_metrics"):
        model["metrics"] = [
            _model_metric(c, model_metric_names[c.id], summarize_formula(c.definition)) for c in calculated_metrics
        ]
    model["nonportable_extensions"] = _extension(model_data)

    report: dict[str, Any] = {}
    return _strict(model), report
